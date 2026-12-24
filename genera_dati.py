#!/usr/bin/env python3
"""
Real Saving - generatore dei dati condivisi.

Scarica UNA volta (per tutti gli utenti dell'app):
  - prezzi e anagrafica dei distributori dal MIMIT (ogni giorno)
  - orari di apertura da OpenStreetMap tramite Overpass (al massimo 1 volta a settimana)
e pubblica un unico file compatto: <uscita>/stazioni.json

L'app scarica solo quel file, invece di interrogare MIMIT e Overpass da ogni telefono.

Usa solo la libreria standard di Python (nessuna dipendenza da installare).

Esempi:
  python genera_dati.py --uscita sito
  python genera_dati.py --uscita prova --anagrafica esempi/anagrafica.csv \
      --prezzi esempi/prezzi.csv --osm esempi/osm.json        (prova offline)
"""

import argparse
import datetime as dt
import json
import math
import os
import re
import sys
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

URL_ANAGRAFICA = "https://www.mimit.gov.it/images/exportCSV/anagrafica_impianti_attivi.csv"
URL_PREZZI = "https://www.mimit.gov.it/images/exportCSV/prezzo_alle_8.csv"
URL_OVERPASS = "https://overpass-api.de/api/interpreter"
USER_AGENT = "RealSaving-dati/1.0 (+https://codicevita.github.io/realsaving-dati)"

ROMA = ZoneInfo("Europe/Rome")
VERSIONE_FORMATO = 1

# Stesse regole dell'app (prezzi_service.dart)
PREZZO_MIN, PREZZO_MAX = 0.3, 5.0
CARBURANTI = ["benzina", "gasolio", "gpl", "metano"]

# Orari OSM: si riscaricano al massimo una volta ogni 7 giorni
GIORNI_VALIDITA_OSM = 7
DISTANZA_ABBINAMENTO_M = 150.0

QUERY_OVERPASS = """
[out:json][timeout:300];
area["ISO3166-1"="IT"][admin_level=2]->.italia;
nwr["amenity"="fuel"]["opening_hours"](area.italia);
out tags center;
"""


# ---------------------------------------------------------------------------
# Utilità
# ---------------------------------------------------------------------------

def log(msg):
    print(msg, flush=True)


def scarica(url, dati=None, timeout=120):
    richiesta = urllib.request.Request(url, data=dati, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(richiesta, timeout=timeout) as r:
        return r.read()


def decodifica(byte):
    """I CSV del MIMIT sono in UTF-8 o Latin-1 a seconda del periodo."""
    try:
        return byte.decode("utf-8")
    except UnicodeDecodeError:
        return byte.decode("latin-1")


def leggi_righe(percorso_o_url):
    if percorso_o_url.startswith("http"):
        testo = decodifica(scarica(percorso_o_url))
    else:
        with open(percorso_o_url, "rb") as f:
            testo = decodifica(f.read())
    return testo.splitlines()


def pulisci(riga):
    riga = riga.strip()
    if riga.startswith('"'):
        riga = riga[1:]
    if riga.endswith('"'):
        riga = riga[:-1]
    return riga


def trova_header(righe, chiavi):
    for i, r in enumerate(righe[:5]):
        basso = r.lower()
        if any(k in basso for k in chiavi):
            return i
    return -1


def data_estrazione(righe):
    """Prima riga del CSV: 'Estrazione del AAAA-MM-GG'."""
    for r in righe[:3]:
        m = re.search(r"(\d{4})-(\d{2})-(\d{2})", r)
        if m:
            return dt.date(int(m[1]), int(m[2]), int(m[3]))
    return None


def leggi_data_mimit(testo):
    """'14/12/2026 07:32:10' -> millisecondi epoch (ora italiana)."""
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?", testo.strip())
    if not m:
        return None
    try:
        d = dt.datetime(int(m[3]), int(m[2]), int(m[1]),
                        int(m[4] or 0), int(m[5] or 0), int(m[6] or 0), tzinfo=ROMA)
    except ValueError:
        return None
    return int(d.timestamp() * 1000)


def normalizza_carburante(nome):
    n = nome.lower()
    for c in CARBURANTI:
        if c in n:
            return c
    return None


def distanza_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


# ---------------------------------------------------------------------------
# MIMIT
# ---------------------------------------------------------------------------

def leggi_anagrafica(righe):
    i_header = trova_header(righe, ["idimpianto", "latitudine"])
    if i_header < 0:
        raise ValueError("Intestazione dell'anagrafica non trovata")
    header = [h.strip().lower() for h in righe[i_header].split("|")]

    def idx(nome):
        return next((i for i, h in enumerate(header) if nome in h), -1)

    i_id, i_nome, i_ind = idx("idimpianto"), idx("nome impianto"), idx("indirizzo")
    i_com, i_lat, i_lng, i_band = idx("comune"), idx("latitudine"), idx("longitudine"), idx("bandiera")
    obbligatori = [i_id, i_nome, i_ind, i_com, i_lat, i_lng]
    if min(obbligatori) < 0:
        raise ValueError(f"Colonne mancanti nell'anagrafica: {header}")
    massimo = max(obbligatori)

    stazioni = {}
    for grezza in righe[i_header + 1:]:
        if not grezza.strip():
            continue
        parti = pulisci(grezza).split("|")
        if len(parti) <= massimo:
            continue
        try:
            lat = float(parti[i_lat].replace(",", ".").strip())
            lng = float(parti[i_lng].replace(",", ".").strip())
        except ValueError:
            continue
        sid = parti[i_id].strip()
        if not sid or (lat == 0 and lng == 0):
            continue
        indirizzo = parti[i_ind].replace("\t", " ").strip()
        comune = parti[i_com].strip()
        bandiera = parti[i_band].strip() if 0 <= i_band < len(parti) else ""
        nome = parti[i_nome].replace("\t", " ").strip()
        stazioni[sid] = {
            "i": sid,
            "n": nome or "Distributore",
            "la": round(lat, 6),
            "lo": round(lng, 6),
            "a": f"{indirizzo}, {comune}" if indirizzo else comune,
            "b": bandiera or None,
        }
    return stazioni


def leggi_prezzi(righe):
    i_header = trova_header(righe, ["idimpianto", "desccarburante"])
    if i_header < 0:
        raise ValueError("Intestazione dei prezzi non trovata")
    header = [h.strip().lower() for h in righe[i_header].split("|")]

    def idx(nome):
        return next((i for i, h in enumerate(header) if nome in h), -1)

    i_id, i_tipo, i_prezzo = idx("idimpianto"), idx("desccarburante"), idx("prezzo")
    i_self, i_data = idx("isself"), idx("dtcomu")
    if min(i_id, i_tipo, i_prezzo) < 0:
        raise ValueError(f"Colonne mancanti nei prezzi: {header}")
    massimo = max(i_id, i_tipo, i_prezzo)

    prezzi, date = {}, {}
    for grezza in righe[i_header + 1:]:
        if not grezza.strip():
            continue
        parti = pulisci(grezza).split("|")
        if len(parti) <= massimo:
            continue
        try:
            prezzo = float(parti[i_prezzo].replace(",", ".").strip())
        except ValueError:
            continue
        sid = parti[i_id].strip()
        if not sid or not (PREZZO_MIN <= prezzo <= PREZZO_MAX):
            continue
        base = normalizza_carburante(parti[i_tipo])
        if base is None:
            continue
        self_ = 0 <= i_self < len(parti) and parti[i_self].strip() == "1"
        chiave = f"{base}_self" if self_ else f"{base}_servito"
        data = leggi_data_mimit(parti[i_data]) if 0 <= i_data < len(parti) else None

        p = prezzi.setdefault(sid, {})
        d = date.setdefault(sid, {})
        # Varianti dello stesso carburante: si tiene la più economica
        if chiave not in p or prezzo < p[chiave]:
            p[chiave] = round(prezzo, 3)
            if data is not None:
                d[chiave] = data
            else:
                d.pop(chiave, None)

    # Chiave base = prezzo usato nei calcoli (self, oppure servito se manca)
    for sid, p in prezzi.items():
        d = date[sid]
        for base in CARBURANTI:
            scelta = f"{base}_self" if f"{base}_self" in p else (
                f"{base}_servito" if f"{base}_servito" in p else None)
            if scelta:
                p[base] = p[scelta]
                if scelta in d:
                    d[base] = d[scelta]
    return prezzi, date


# ---------------------------------------------------------------------------
# OpenStreetMap
# ---------------------------------------------------------------------------

def orari_osm(percorso_osm, url_precedente):
    """
    Restituisce (elementi, data_scaricamento_iso).
    Riusa gli orari già pubblicati se hanno meno di GIORNI_VALIDITA_OSM giorni:
    così Overpass riceve al massimo una richiesta a settimana.
    """
    if percorso_osm:
        with open(percorso_osm, encoding="utf-8") as f:
            return _elementi_da_overpass(json.load(f)), dt.datetime.now(dt.timezone.utc).isoformat()

    if url_precedente:
        try:
            vecchio = json.loads(scarica(f"{url_precedente}/orari_osm.json", timeout=60))
            quando = dt.datetime.fromisoformat(vecchio["scaricato"])
            eta = dt.datetime.now(dt.timezone.utc) - quando
            if eta.days < GIORNI_VALIDITA_OSM:
                log(f"Orari OSM riusati (scaricati {eta.days} giorni fa)")
                return vecchio["elementi"], vecchio["scaricato"]
        except Exception as e:  # primo avvio o file non disponibile
            log(f"Orari precedenti non disponibili: {e}")

    log("Scarico gli orari da Overpass...")
    corpo = urllib.parse.urlencode({"data": QUERY_OVERPASS}).encode()
    risposta = json.loads(scarica(URL_OVERPASS, dati=corpo, timeout=400))
    return _elementi_da_overpass(risposta), dt.datetime.now(dt.timezone.utc).isoformat()


def _elementi_da_overpass(risposta):
    elementi = []
    for e in risposta.get("elements", []):
        tags = e.get("tags", {})
        orari = tags.get("opening_hours")
        lat = e.get("lat", e.get("center", {}).get("lat"))
        lng = e.get("lon", e.get("center", {}).get("lon"))
        if not orari or lat is None or lng is None:
            continue
        elementi.append({
            "la": round(lat, 6),
            "lo": round(lng, 6),
            "o": orari,
            "ref": (tags.get("ref:mise") or "").strip(),
        })
    return elementi


def abbina_orari(stazioni, elementi):
    """
    1) abbinamento esatto con il codice MIMIT (tag ref:mise di OSM)
    2) altrimenti il distributore OSM più vicino entro 150 m
    Restituisce quanti distributori hanno ricevuto un orario.
    """
    per_ref = {e["ref"]: e["o"] for e in elementi if e["ref"]}

    # Griglia di ~1 km per cercare i vicini senza confrontare tutto con tutto
    griglia = {}
    for e in elementi:
        griglia.setdefault((int(e["la"] * 100), int(e["lo"] * 100)), []).append(e)

    abbinati = 0
    for s in stazioni.values():
        orari = per_ref.get(s["i"])
        if orari is None:
            cx, cy = int(s["la"] * 100), int(s["lo"] * 100)
            migliore = DISTANZA_ABBINAMENTO_M
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for e in griglia.get((cx + dx, cy + dy), ()):
                        d = distanza_m(s["la"], s["lo"], e["la"], e["lo"])
                        if d <= migliore:
                            migliore, orari = d, e["o"]
        if orari:
            s["o"] = orari
            abbinati += 1
    return abbinati


# ---------------------------------------------------------------------------
# Principale
# ---------------------------------------------------------------------------

PAGINA_INDICE = """<!DOCTYPE html>
<html lang="it"><head><meta charset="utf-8"><title>Real Saving - dati</title></head>
<body style="font-family:sans-serif;max-width:640px;margin:40px auto;line-height:1.5">
<h1>Real Saving &ndash; dati condivisi</h1>
<p>File usato dall'app Real Saving: <a href="stazioni.json">stazioni.json</a>
(aggiornato il {generato}, prezzi del {estrazione}, {n} distributori, {o} con orari).</p>
<h2>Fonti e licenze</h2>
<ul>
<li>Prezzi e anagrafica: Ministero delle Imprese e del Made in Italy (MIMIT),
licenza <a href="https://www.dati.gov.it/iodl/2.0/">IODL 2.0</a>.</li>
<li>Orari di apertura: &copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>,
licenza ODbL. Il file stazioni.json, in quanto database derivato, &egrave; distribuito
anch'esso con licenza <a href="https://opendatacommons.org/licenses/odbl/">ODbL</a>.</li>
</ul>
</body></html>
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--uscita", required=True, help="cartella in cui scrivere i file")
    ap.add_argument("--anagrafica", default=URL_ANAGRAFICA)
    ap.add_argument("--prezzi", default=URL_PREZZI)
    ap.add_argument("--osm", help="file JSON Overpass locale (per le prove)")
    ap.add_argument("--url-sito", default=os.environ.get("URL_SITO", ""),
                    help="indirizzo del sito già pubblicato (per riusare gli orari)")
    a = ap.parse_args()

    log("Scarico l'anagrafica...")
    righe_anag = leggi_righe(a.anagrafica)
    stazioni = leggi_anagrafica(righe_anag)
    log(f"  {len(stazioni)} impianti")

    log("Scarico i prezzi...")
    righe_prezzi = leggi_righe(a.prezzi)
    prezzi, date = leggi_prezzi(righe_prezzi)
    estrazione = data_estrazione(righe_prezzi) or data_estrazione(righe_anag) \
        or dt.datetime.now(ROMA).date()

    for sid, s in stazioni.items():
        if sid in prezzi:
            s["p"] = prezzi[sid]
            if date[sid]:
                s["d"] = date[sid]
    con_prezzi = {sid: s for sid, s in stazioni.items() if s.get("p")}
    log(f"  {len(con_prezzi)} impianti con prezzi, estrazione del {estrazione}")
    if len(con_prezzi) < 100 and not a.osm:
        raise SystemExit("Troppi pochi prezzi: il formato del MIMIT potrebbe essere cambiato")

    try:
        elementi, scaricato_osm = orari_osm(a.osm, a.url_sito.rstrip("/"))
        n_orari = abbina_orari(con_prezzi, elementi)
        log(f"  orari abbinati a {n_orari} impianti")
    except Exception as e:
        # Gli orari sono un extra: senza, i prezzi vengono pubblicati lo stesso
        log(f"ATTENZIONE: orari non disponibili ({e})")
        elementi, scaricato_osm, n_orari = [], None, 0

    os.makedirs(a.uscita, exist_ok=True)
    generato = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    uscita = {
        "versione": VERSIONE_FORMATO,
        "generato": generato.isoformat(),
        "estrazione": estrazione.isoformat(),
        "orari": n_orari > 0,
        "fonti": "Prezzi: MIMIT (IODL 2.0). Orari: (c) OpenStreetMap contributors (ODbL).",
        "licenza": "ODbL 1.0",
        "stazioni": list(con_prezzi.values()),
    }
    with open(os.path.join(a.uscita, "stazioni.json"), "w", encoding="utf-8") as f:
        json.dump(uscita, f, ensure_ascii=False, separators=(",", ":"))

    if scaricato_osm:
        with open(os.path.join(a.uscita, "orari_osm.json"), "w", encoding="utf-8") as f:
            json.dump({"scaricato": scaricato_osm, "elementi": elementi}, f,
                      ensure_ascii=False, separators=(",", ":"))

    with open(os.path.join(a.uscita, "index.html"), "w", encoding="utf-8") as f:
        f.write(PAGINA_INDICE.format(
            generato=generato.astimezone(ROMA).strftime("%d/%m/%Y %H:%M"),
            estrazione=estrazione.strftime("%d/%m/%Y"),
            n=len(con_prezzi), o=n_orari))

    dimensione = os.path.getsize(os.path.join(a.uscita, "stazioni.json")) / 1e6
    log(f"Fatto: stazioni.json ({dimensione:.1f} MB)")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:
        log(f"ERRORE: {e}")
        sys.exit(1)
