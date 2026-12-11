# Piattaforma di rischio geopolitico

## Online, sempre accesa e gratis

Segui [PIATTAFORMA_ONLINE.md](PIATTAFORMA_ONLINE.md): il motore gira su GitHub ogni 15 minuti, la piattaforma (`piattaforma.py`) è su Streamlit Community Cloud, le allerte arrivano via GitHub ed eventualmente Telegram.

Idee raccolte dai progetti simili e prossimi passi: [ROADMAP_PIATTAFORMA.md](ROADMAP_PIATTAFORMA.md).

## In tempo reale sul Mac

1. Una volta: `pip3 install -r requirements.txt`, poi `mkdir -p gdelt_live_dati`.
2. Controllo su dati reali noti: `python3 gdelt_realtime.py --verifica`. Deve stampare VERIFICA SUPERATA.
3. Facoltativo ma consigliato: `python3 backtest.py ~/percorso/dataset_completo.csv`. Fa il test fuori campione 2021-2025 e salva i pesi dell'indice composito; il monitor li usa solo se battono la media storica.
4. Avvio: `python3 gdelt_realtime.py`. La prima volta scarica 2 giorni di storico (circa 700 MB, qualche minuto), poi resta acceso:
   - ogni 15 minuti legge le nuove notizie GDELT e i temi GKG;
   - legge 78 mercati in 11 gruppi: azionario Europa e USA, Asia e Medio Oriente, volatilità, energia, metalli e agricoli, tassi, valute e credito, trasporto marittimo, difesa, assicurazioni e riassicurazione, cyber. I 18 principali ogni minuto, gli altri ogni 5 minuti.
   Apri `gdelt_live_dati/realtime/cruscotto.html` nel browser, oppure `streamlit run piattaforma.py` per la piattaforma completa (mappa, notizie, stretti marittimi, mercati). Le notifiche arrivano sul Mac quando lo stato cambia. Lo storico degli stati è in `registro_allerte.csv`.
5. Per tenerlo sempre acceso, anche dopo un riavvio: modifica `CARTELLA` in `it.tesi.gdeltlive.plist` e caricalo con `launchctl` (le istruzioni sono nel file).

Opzioni: `--soglia 2.5`, `--z-mercato 2`, `--giorni-base 3`, `--senza-gkg` (molto più leggero, canale meno preciso), `--definizione cameo`.

Stati del cruscotto: NORMALE, NOTIZIA (sorpresa geopolitica nell'ultima ora), CONFERMATA (notizia più un movimento di mercato coerente con il canale), MERCATO SENZA NOTIZIA (il mercato si muove per altro).

Le quotazioni vengono da Yahoo Finance, che non è un servizio ufficiale: hanno circa 15 minuti di ritardo e Yahoo può limitare l'accesso.


## Report giornaliero (versione precedente, sempre utilizzabile)

1. Installa una volta: `pip3 install -r requirements.txt`
2. Controlla che il parsing sia corretto: `python3 gdelt_live.py --verifica`. Confronta i conteggi del file GDELT del 10/12/2026 con valori calcolati in modo indipendente e deve stampare VERIFICA SUPERATA.
3. Costruisci la baseline: `python3 gdelt_live.py --inizializza 60`. Scarica 60 giorni, circa 450 MB in tutto, una volta sola.
4. Ogni giorno: `python3 gdelt_live.py`. Produce:
   - `gdelt_live_dati/report/ultimo.html`, il report del giorno con indice, allerta, canale probabile, conferma di mercato (VIX, OVX, GVZ, Brent), GPR atti e minacce, e cosa dice la tesi per portafoglio, IPO e assicurazioni, più le notizie da leggere;
   - una notifica sul Mac se c'è un'allerta.

Opzioni: `--soglia 2.5`, `--finestra 120`, `--definizione cameo` (CAMEO 13-20 invece di QuadClass 3/4), `--giorno 2026-12-10`.

## Il terminale di analisi (strumento della vecchia tesi)

`streamlit run terminale_geopolitico.py` apre il terminale. La scheda Live mostra lo storico del monitor. Le altre schede (Monitor, Event study, IPO, Settori, Relazioni, Assicurazioni) ricalcolano i risultati della tesi sui tuoi file: caricali dalla barra laterale oppure avvia con `TESI_DATA_DIR=~/percorso/dati streamlit run terminale_geopolitico.py`. Nella cartella dati il terminale cerca `*dataset_completo*`, `*ipo_geopolitica*` e, se c'è, `*eventi*.csv` (colonne: data, canale).

## File

- `piattaforma.py`: la piattaforma web (Panorama, Mappa, Notizie, Stretti marittimi, Mercati, Assicurazioni, Allerte, Metodo).
- `.github/workflows/monitor.yml`: il motore automatico su GitHub.
- `gdelt_realtime.py`: monitor in tempo reale (GDELT ogni 15 minuti, mercati ogni minuto).
- `backtest.py`: test fuori campione e pesi dell'indice composito.
- `gdelt_live.py`: report giornaliero (GDELT, GPR, FRED).
- `terminale_geopolitico.py`: terminale Streamlit.
- `FONTI_E_MIGLIORAMENTI.md`: quali fonti aggiungere e come migliorare l'indice.
- `terminale_web.html`: versione da browser.
- `PROGETTI_SIMILI.md`: progetti open source simili trovati su GitHub.

## Limiti

L'indice live segue la logica dell'indice della tesi (sorpresa conflittuale), ma con una formula semplificata. Il canale è un suggerimento da confermare. I segnali derivano da medie in campione e non sono testati fuori campione.
