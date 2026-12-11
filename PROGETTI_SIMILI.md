# Progetti simili su GitHub e cosa ne abbiamo preso

Ricerca dell'11/12/2026: circa 40 repository trovati con le ricerche "geopolitical risk index", "gdelt geopolitical", "gdelt stock market", "gdelt event study", "caldara iacoviello gpr" e simili; letti i README dei 12 più pertinenti. Nessuno fa esattamente ciò che fa la tesi: indice di sorpresa GDELT, canale economico, Europa contro USA, IPO e assicurazioni. Diversi progetti però risolvono pezzi dello stesso problema.

## I più utili

| Progetto | Cosa fa | Cosa abbiamo preso |
|---|---|---|
| [SecondOrderEdge/Iran_Conflict_Dashboard](https://github.com/SecondOrderEdge/Iran_Conflict_Dashboard) (MIT, aggiornato oggi) | Dashboard di escalation Iran-Israele: 17 strumenti di mercato, GDELT, ACLED, GitHub Actions | Allerte come issue GitHub; segnali "fisici" di Hormuz (petroliere FRO, STNG, DHT e spread Brent-WTI); distinzione tra segnali di causa (notizie) e di conferma (mercato), che il monitor già usava; backtest walk-forward |
| [inigo-diez/oil-market-stress-gdelt](https://github.com/inigo-diez/oil-market-stress-gdelt) | Verifica se le notizie GDELT nelle zone petrolifere anticipano i giorni di stress sul WTI | Eventi estremi con Goldstein ≤ -7; un riferimento onesto: fuori campione 2021-2026 ottiene solo un'AUC di 0,615, cioè un segnale debole ma esistente |
| [JeelPatel128/Gold-Regime-Risk-Engine](https://github.com/JeelPatel128/Gold-Regime-Risk-Engine) | Regimi macro e indice di frizione in Medio Oriente da eventi strutturati, per l'oro | Validazione walk-forward; idea, non ancora fatta: le relazioni cambiano per regime, quindi i CAR per canale andrebbero calcolati anche per regime di volatilità |
| [Manik-pajni/news-sentiment-analytics](https://github.com/Manik-pajni/news-sentiment-analytics) | Volume e tono GDELT estremi e rendimenti anomali del giorno dopo | Conferma l'impostazione di `backtest.py`: soglia sul periodo di stima, risultati solo sul periodo di verifica |
| [ipalumbo73/hormuz-index](https://github.com/ipalumbo73/hormuz-index) (italiano) | Sette indici 0-100 sulla crisi del Golfo con finestre 24h/7g/30g | Idea, non ancora fatta: affiancare alla "sorpresa" una "pressione" persistente, ad esempio 0,5·24h + 0,3·7g + 0,2·30g |
| [prisha-x/GeoTrade](https://github.com/prisha-x/GeoTrade) | Event study GDELT su ETF settoriali, escalation contro de-escalation | Idea vicina ad H4: misurare anche le notizie di de-escalation (tregue, negoziati) |

## Librerie riusabili

- [alex9smith/gdelt-doc-api](https://github.com/alex9smith/gdelt-doc-api) (MIT, 234 stelle): ricerche per parola chiave su GDELT, ad esempio "Hormuz" o "Taiwan Strait", con serie di volume e tono. Utile per indici tematici; non serve al nucleo del monitor.
- [RBozydar/py-gdelt](https://github.com/RBozydar/py-gdelt) (MIT): client completo per eventi, GKG e API, con ripiego su BigQuery. Il nostro lettore è più semplice e già verificato; questa libreria conviene se servirà BigQuery per il backtest lungo.
- [CatoMinor/GDELT-GKG-Themes](https://github.com/CatoMinor/GDELT-GKG-Themes) (MIT): elenco di tutti i temi GKG, utile per raffinare i temi dei canali.

## Una scoperta verificata che riguarda la tesi

Il README di oil-market-stress-gdelt parla di un calo di circa il 70% del volume GDELT dopo il 2019. L'ho verificato di persona sui file pubblici e il calo c'è, anche se è un po' minore:

- dimensione media del file giornaliero: 13,4 MB nel 2016, 6,4 MB nel 2022, 7,4 MB nel 2025;
- eventi in un giorno campione: 240.023 il 15/6/2016, 191.480 il 12/6/2019, 126.009 il 15/6/2022 (cioè -48% rispetto al 2016), 148.335 l'11/6/2025;
- quota conflittuale (QuadClass 3/4) negli stessi giorni: 28,9%, 25,9%, 25,4%, 29,5%. Resta stabile.

Conseguenza: un indice o un filtro basati sui conteggi assoluti, come il filtro al 25° percentile se applicato al numero di eventi, penalizzano gli anni recenti. Un indice basato sulle quote no.

Il terminale ora mostra una diagnostica per anno, nella scheda Monitor e all'inizio di `backtest.py`: eventi medi, indice medio e percentuale di giorni non affidabili. Se queste colonne hanno un trend, l'indice della tesi va corretto con le quote.
