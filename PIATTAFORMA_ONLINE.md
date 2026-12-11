# Mettere online la piattaforma, gratis

La piattaforma ha tre pezzi, tutti gratuiti e senza carta di credito:

1. **Il motore** (`gdelt_realtime.py`) gira su GitHub Actions ogni 15 minuti, anche con il Mac spento. Legge GDELT, i mercati e le fonti lente, poi salva i risultati nel ramo `dati` del repository. Il ramo viene riscritto a ogni giro, quindi il repository non cresce.
2. **La piattaforma** (`piattaforma.py`) gira su Streamlit Community Cloud e legge i dati dal ramo `dati`. Ha le schede Panorama, Mappa, Notizie, Stretti marittimi, Mercati (circa 80 titoli in 11 gruppi), Assicurazioni, Allerte e Metodo, e si aggiorna da sola ogni 5 minuti.
3. **Le allerte** arrivano come commento nell'issue "Allerte monitor geopolitico", che GitHub notifica per email e nell'app, e, se vuoi, su Telegram.

C'è anche un cruscotto leggero in HTML su GitHub Pages, utile dal telefono.

## 1. Il repository (10 minuti)

1. Apri [github.com/new](https://github.com/new?name=monitor-geopolitico&visibility=public): nome `monitor-geopolitico`, **Public**, crealo vuoto (senza README). Deve essere pubblico perché Actions e Pages restino gratuiti senza limiti stretti.
   Se poi aggiungi il repository al progetto Claude, i passi 2-4 li faccio io: carico i file, avvio il motore e attivo Pages.
2. **Add file → Upload files** e trascina tutto il contenuto della cartella `terminale`, compresa la cartella `.github`. Su Mac i file che iniziano con il punto sono nascosti nel Finder: si mostrano con Cmd+Maiusc+punto. Poi **Commit changes**.
   Non caricare file di dati personali: il `.gitignore` esclude i vecchi dataset, ma conviene non trascinarli affatto.

## 2. Facoltativo: Telegram (5 minuti)

1. Su Telegram cerca **@BotFather**, scrivi `/newbot` e scegli un nome. Ti risponde con un **token**, da tenere privato.
2. Scrivi un messaggio qualsiasi al tuo bot.
3. Nel browser apri `https://api.telegram.org/bot<TOKEN>/getUpdates` e copia il numero dopo `"chat":{"id":`. È il **chat id**.
4. Nel repository: **Settings → Secrets and variables → Actions → New repository secret**, crea `TELEGRAM_TOKEN` e `TELEGRAM_CHAT_ID`.

## 3. Primo avvio del motore

1. Scheda **Actions**: conferma che vuoi attivare i workflow.
2. Seleziona **monitor-geopolitico → Run workflow**. La prima volta scarica 2 giorni di storico GDELT e dura 5-10 minuti.
3. Alla fine nel repository compare il ramo **`dati`**. Da qui in poi il motore riparte da solo ogni 15 minuti.

## 4. Cruscotto leggero su GitHub Pages

**Settings → Pages**: Source *Deploy from a branch*, branch **`dati`**, cartella **`/docs`**. Salva. Dopo un paio di minuti il cruscotto è su `https://<tuo-utente>.github.io/monitor-geopolitico/`.

## 5. La piattaforma su Streamlit Community Cloud (5 minuti)

1. Vai su **share.streamlit.io** e accedi con il tuo account GitHub.
2. **Create app → Deploy a public app from GitHub**. Scegli il repository `monitor-geopolitico`, branch `main`, file principale **`piattaforma.py`**.
3. In **Advanced settings → Secrets** incolla questa riga, sostituendo il tuo nome utente:
   ```
   DATI_URL = "https://raw.githubusercontent.com/<tuo-utente>/monitor-geopolitico/dati/gdelt_live_dati/realtime/"
   ```
4. **Deploy**. Ottieni un indirizzo del tipo `https://<nome>.streamlit.app` da aprire anche dal telefono.

Streamlit installa da solo le librerie di `requirements.txt`. La piattaforma non fa calcoli pesanti: legge solo i file che il motore prepara.

## Da sapere

- **Ritardi.** Nelle ore di punta GitHub può far partire le esecuzioni con qualche minuto di ritardo. Il ritmo di 15 minuti coincide comunque con quello di GDELT.
- **Dati di raw.githubusercontent.** GitHub li tiene in cache per circa 5 minuti, quindi la piattaforma può mostrare il giro precedente per qualche minuto.
- **Mercati.** I prezzi arrivano da un'interfaccia non ufficiale di Yahoo Finance, con circa 15 minuti di ritardo, e possono essere limitati dai server di GitHub. In quel caso la piattaforma mostra "mercati letti 0/78" e le allerte si basano solo sulle notizie.
- **Sospensione della piattaforma.** Streamlit Cloud mette in pausa le app senza visite per qualche ora. Alla prima visita basta premere il pulsante per risvegliarla (circa 30 secondi). Il motore su GitHub non si ferma mai per questo, quindi non si perde nessun dato.
- **Inattività del motore.** GitHub sospende i workflow programmati dopo 60 giorni senza attività nel repository. Se arriva un'email di GitHub, basta riattivarlo dalla scheda Actions.
- **Repository privato.** Possibile, ma con 2.000 minuti al mese gratis: in `.github/workflows/monitor.yml` va messo `cron: "*/30 * * * *"`, Pages non è gratuito e la piattaforma Streamlit dovrebbe leggere i dati con un token. Per ora il pubblico è la scelta semplice.
- **Dal Mac**, per l'aggiornamento minuto per minuto: `caffeinate -i python3 gdelt_realtime.py` e, in un'altra finestra, `streamlit run piattaforma.py`.
