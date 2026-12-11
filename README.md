# Monitor geopolitico

Piattaforma gratuita che legge ogni 15 minuti le notizie GDELT 2.0 e circa 80 mercati, misura la sorpresa geopolitica,
la pressione sugli stretti marittimi e il livello di attenzione per le principali linee assicurative, e manda allerte
quando una notizia è confermata dai mercati.

- Motore: `gdelt_realtime.py`, eseguito da GitHub Actions (`.github/workflows/monitor.yml`); i dati vanno nel ramo `dati`.
- Piattaforma: `piattaforma.py` (Streamlit): Panorama, Mappa, Notizie, Stretti marittimi, Mercati, Assicurazioni, Allerte, Metodo.
- Messa online passo per passo: [PIATTAFORMA_ONLINE.md](PIATTAFORMA_ONLINE.md). Uso in locale: [LEGGIMI.md](LEGGIMI.md).
- Idee e prossimi passi: [ROADMAP_PIATTAFORMA.md](ROADMAP_PIATTAFORMA.md).

Fonti: GDELT 2.0, Yahoo Finance (non ufficiale, ritardo ~15 minuti), GPR giornaliero Caldara-Iacoviello, FRED, EIA.
Le soglie sono regole di lavoro, non testate fuori campione in tempo reale. Non è consulenza finanziaria né un modello attuariale.
