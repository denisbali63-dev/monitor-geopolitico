# Monitor geopolitico

Piattaforma gratuita che legge ogni 15 minuti le notizie GDELT 2.0 e circa 80 mercati, misura la sorpresa geopolitica,
la pressione sugli stretti marittimi e il livello di attenzione per le principali linee assicurative, e manda allerte
quando una notizia è confermata dai mercati.

- Motore: `gdelt_realtime.py`, eseguito da GitHub Actions (`.github/workflows/monitor.yml`); i dati vanno nel ramo `dati`.
- Piattaforma: `piattaforma.py` (Streamlit): Panorama, Mappa, Notizie, Dichiarazioni, Stretti e rotte, Mercati, Assicurazioni, Previsioni e backtest, Portafoglio, Allerte, Qualita' dei dati, Metodo.
- Messa online passo per passo: [PIATTAFORMA_ONLINE.md](PIATTAFORMA_ONLINE.md). Uso in locale: [LEGGIMI.md](LEGGIMI.md).
- Storico, backtest e previsioni: `storico.py`, eseguito ogni mattina da `.github/workflows/storico.yml` (ramo `storico`).
- Dichiarazioni finanziarie in tempo reale (`dichiarazioni.py`): Fed, BCE, BoE, BoJ, discorsi BIS, Tesoro USA e OFAC, Consiglio UE, OPEC, con tono, teatri e mercati collegati.
- Portafoglio (`portafoglio.py`): esposizione geopolitica e comportamento storico dei titoli inseriti; strumento informativo, nessun consiglio di acquisto o vendita.
- Report PDF settimanale, API JSON (`docs/api/v1/segnali.json`) e pagina in inglese (`docs/en/`) su GitHub Pages.
- Idee e prossimi passi: [ROADMAP_PIATTAFORMA.md](ROADMAP_PIATTAFORMA.md).

Fonti: GDELT 2.0 e 1.0, IMF PortWatch, Yahoo Finance (non ufficiale, ritardo ~15 minuti), GPR giornaliero Caldara-Iacoviello, FRED, EIA.
Le soglie sono regole di lavoro, non testate fuori campione in tempo reale. Non è consulenza finanziaria né un modello attuariale.
