# Real Saving – dati condivisi

Questo repository scarica **una sola volta al giorno** i prezzi dei carburanti dal MIMIT
e, **una volta a settimana**, gli orari dei distributori da OpenStreetMap. Poi pubblica
un unico file, `stazioni.json`, che l'app Real Saving scarica al posto dei servizi originali.

Così il MIMIT e Overpass ricevono una richiesta al giorno (o a settimana) in tutto,
qualunque sia il numero di persone che usano l'app.

## Come attivarlo (una volta sola)

1. Su GitHub, con l'account **codicevita**, crea un repository pubblico chiamato
   **realsaving-dati** e carica questi file mantenendo le cartelle
   (`genera_dati.py`, `README.md`, `.github/workflows/aggiorna.yml`, `esempi/`).
2. **Settings → Pages → Build and deployment → Source: GitHub Actions**.
3. **Actions → Aggiorna dati Real Saving → Run workflow** per la prima esecuzione.
4. Dopo un paio di minuti apri `https://codicevita.github.io/realsaving-dati/`:
   vedi data, numero di distributori e il link a `stazioni.json`.

Da lì in poi si aggiorna da solo ogni mattina.

Se usi un altro account o un altro nome di repository, aggiorna `urlBase` in
`lib/services/dati_server_service.dart` nell'app.

## Prova sul PC (senza internet)

```
python genera_dati.py --uscita prova --anagrafica esempi/anagrafica.csv --prezzi esempi/prezzi.csv --osm esempi/osm.json
```

## Se qualcosa va storto

- Nella scheda **Actions** l'esecuzione fallita è segnata in rosso: aprila per leggere l'errore.
- Il sito resta con i dati dell'ultima esecuzione riuscita.
- L'app se ne accorge da sola (i prezzi non sono di oggi) e scarica direttamente dal MIMIT,
  come faceva prima: per gli utenti non cambia nulla.

## Licenze

- Prezzi e anagrafica: MIMIT, licenza IODL 2.0.
- Orari di apertura: © OpenStreetMap contributors, licenza ODbL.
  `stazioni.json` contiene dati derivati da OpenStreetMap ed è quindi distribuito con licenza ODbL 1.0.
