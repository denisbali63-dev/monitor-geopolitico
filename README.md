# Monitor geopolitico

Piattaforma gratuita che ogni 15 minuti controlla se un evento globale (notizie GDELT 2.0, circa 80 mercati,
dichiarazioni di banche centrali, sanzioni e CEO) potrebbe colpire uno dei titoli del proprio portafoglio, e in quel caso
avvisa su Telegram titolo per titolo: perché, cosa è successo in passato e le azioni decise in anticipo dall'utente
(sue regole). Il portafoglio resta nei segreti (Streamlit e GitHub), mai nel repository o nei dati pubblici.

- Motore: `gdelt_realtime.py`, eseguito da GitHub Actions (`.github/workflows/monitor.yml`); i dati vanno nel ramo `dati`.
- Piattaforma: `piattaforma.py` (Streamlit): pagina principale "I miei titoli adesso" (rischio per titolo), Teatri di crisi, Il mio portafoglio, e negli approfondimenti Panorama, Mappa, Notizie, Dichiarazioni, Stretti e rotte, Mercati, Assicurazioni, Previsioni e backtest, Portafoglio, Allerte, Qualita' dei dati, Metodo.
- Messa online passo per passo: [PIATTAFORMA_ONLINE.md](PIATTAFORMA_ONLINE.md). Uso in locale: [LEGGIMI.md](LEGGIMI.md).
- Storico, backtest e previsioni: `storico.py`, eseguito ogni mattina da `.github/workflows/storico.yml` (ramo `storico`).
- Dichiarazioni finanziarie in tempo reale (`dichiarazioni.py`): Fed, BCE, BoE, BoJ, discorsi BIS, OFAC, Consiglio UE, con tono, teatri e mercati collegati.
- Avvisi per titolo (`avvisi.py`): segnali trasparenti a punti (teatro del titolo, mercato di riferimento, dichiarazioni, notizie sul tema), una pausa di 6 ore per titolo.
- Portafoglio (`portafoglio.py`): esposizione geopolitica e comportamento storico dei titoli inseriti; strumento informativo, nessun consiglio di acquisto o vendita.
- Report PDF settimanale, API JSON (`docs/api/v1/segnali.json`) e pagina in inglese (`docs/en/`) su GitHub Pages.
- Idee e prossimi passi: [ROADMAP_PIATTAFORMA.md](ROADMAP_PIATTAFORMA.md).

Fonti: GDELT 2.0 e 1.0, IMF PortWatch, Yahoo Finance (non ufficiale, ritardo ~15 minuti), GPR giornaliero Caldara-Iacoviello, FRED, EIA.
Le soglie sono regole di lavoro, non testate fuori campione in tempo reale. Non è consulenza finanziaria né un modello attuariale.
