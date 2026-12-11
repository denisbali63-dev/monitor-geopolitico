# Idee raccolte e roadmap della piattaforma

Ricerca dell'11/12/2026 sui progetti open source più vicini al nostro: monitor geopolitici con GDELT, cruscotti di rischio sugli stretti marittimi, piattaforme di notizie a costo zero. Per ogni idea indico da dove viene, se è già nella piattaforma e quanto costa farla. Tutto resta a costo zero.

## Già fatto in questa versione

| Funzione | Ispirata da | Dove |
|---|---|---|
| Motore automatico ogni 15 minuti su GitHub Actions, dati pubblicati in un ramo a parte, app su Streamlit Cloud: costo zero | Global-News-Intel (Actions + Streamlit Cloud), Iran_Conflict_Dashboard | `monitor.yml`, `piattaforma.py` |
| Flusso di notizie con titolo, luogo, coordinate, canale, regione e punteggio d'impatto (articoli, fonti, gravità Goldstein) | BasilSuhail (impatto con dimensione del gruppo di articoli), Aegis | `gdelt_realtime.py` → `feed.csv`, scheda Notizie |
| Doppioni eliminati per URL e per titolo quasi uguale | Aegis (deduplica dei titoli) | `salva_feed()` |
| Mappa delle notizie e dei punti caldi | World-Conflict-Map, Aegis (limite di punti sulla mappa) | scheda Mappa |
| Sette stretti marittimi con flussi di petrolio EIA, indice di pressione per stretto e "rischio esposto" = pressione × quota dei flussi mondiali | Forsyt (corridoi pesati per esposizione commerciale), SHIPLANE, hormuz-index | scheda Stretti marittimi |
| Sorpresa (ultima ora) e pressione persistente (24 ore) separate | hormuz-index (finestre 24h/7g/30g) | Panorama |
| Notizie come causa, mercati come conferma; petroliere e spread Brent-WTI come segnali fisici | Iran_Conflict_Dashboard | stati NOTIZIA / CONFERMATA / MERCATO SENZA NOTIZIA |
| Notizie di de-escalation (tregue, negoziati) che bloccano i falsi allarmi | GeoTrade | `indice_ora()` |
| Allerte come issue GitHub, più Telegram facoltativo | Iran_Conflict_Dashboard | `avvisa()` |
| Mercati estesi a 78 titoli in 11 gruppi (assicuratori, riassicuratori, difesa, Asia, materie prime, credito), con panieri e flag "mercato aperto" | Iran_Conflict_Dashboard (17 strumenti), Forsyt (doppio segnale notizie e mercati) | scheda Mercati |
| Lato assicurativo: livello per 7 linee (marine war, aviazione, violenza politica, rischio politico e credito, energia, cyber, investimenti), accumulo tra regioni, panieri assicurativi, prova di trigger parametrico | sviluppo nostro, con temi GKG verificati in CatoMinor/GDELT-GKG-Themes | scheda Assicurazioni |
| Pagina "Qualita' dei dati": ritardo GDELT, storico di confronto, mercati letti e aperti, GPR, VIX, feed, durata del ciclo | Forsyt | scheda Qualita' dei dati |
| Pressione a 24 ore, 7 e 30 giorni e pressione composta 0,5·24h + 0,3·7g + 0,2·30g | hormuz-index | Panorama |
| Allerta di cambio di regime: CRISI PERSISTENTE se la pressione resta sopra 1 per 6 ore, uscita sotto 0,5 | Iran_Conflict_Dashboard | intestazione e allerte |
| Preset per teatro di crisi (5 teatri) con z delle notizie del teatro, mappa centrata, stretti e mercati dedicati | Aegis | barra laterale |
| Rapporto del mattino (SITREP) su GitHub e Telegram, e nel Panorama | Aegis | `sitrep()` |
| Verifica a posteriori delle allerte: mercati attesi nella direzione prevista a 1, 4 e 24 ore | BasilSuhail | scheda Allerte |
| Portafoglio dell'assicuratore: CSV con esposizioni per paese e linea, incrociato con il rischio del giorno | sviluppo nostro | scheda Assicurazioni |
| Backtest walk-forward dal 2022 sull'indice giornaliero GDELT 1.0: soglia fissata solo con gli anni precedenti, mercati dopo le allerte contro un giorno qualsiasi | Iran_Conflict_Dashboard, Gold-Regime-Risk-Engine | `storico.py`, scheda Previsioni e backtest |
| Previsioni: probabilita' di allerta a 1 e 7 giorni (globale e per teatro), banda bootstrap, skill e calibrazione fuori campione; mercati attesi a 5 giorni con banda 10-90% e copertura verificata | sviluppo nostro | `storico.py` |
| Transiti reali delle navi negli stretti (IMF PortWatch) e 7 rotte commerciali pesate per petrolio, GNL (EIA) e capacita' container | Forsyt, SHIPLANE | scheda Stretti e rotte |
| Impatto delle notizie con le testate indipendenti (domini diversi sullo stesso evento nelle 24 ore) | BasilSuhail, Aegis | `salva_feed()` |
| Scenari di stress da 7 episodi veri (Abqaiq 2019, Ucraina 2022, Taiwan 2022, 7 ottobre 2023, Mar Rosso 2023, Israele-Iran 2025, Hormuz 2026) e perdita indicativa sul portafoglio | sviluppo nostro | scheda Assicurazioni |
| Report PDF settimanale, API JSON dei segnali su GitHub Pages, pagina in inglese | Forsyt (API unificata) | `report_pdf.py`, `docs/api`, `docs/en` |
| Indice composito con pesi solo se battono la media fuori campione, test walk-forward | Iran_Conflict_Dashboard, Gold-Regime-Risk-Engine | `backtest.py` |

## Prossimi passi, in ordine di valore

### Facili (fatti l'11/12/2026, vedi la tabella sopra)

1. **Pagina "qualità dei dati"** (Forsyt). Mostra a che ora è arrivato l'ultimo file GDELT, quanti mercati sono stati letti, se GPR e FRED sono aggiornati, e mette in evidenza quando un dato è vecchio. Oggi l'informazione c'è nei file ma non ha una scheda sua.
2. **Allerte di cambio di regime** (Iran_Conflict_Dashboard). Oltre al superamento della soglia, avvisare quando la pressione a 24 ore resta sopra 1 per più di 6 ore: è il segnale che una crisi non è un picco isolato.
3. **Finestre 7 e 30 giorni** (hormuz-index). Lo storico ne ha già 30: basta aggiungere le medie, ad esempio pressione = 0,5·24h + 0,3·7g + 0,2·30g.
4. **Preset per teatro di crisi** (Aegis). Un menu "Medio Oriente", "Russia-Ucraina", "Taiwan", "Mar Rosso" che filtra mappa, notizie e stretti in un colpo.
5. **Rapporto sintetico (SITREP)** (Aegis). Un riassunto automatico dello stato, delle 5 notizie più importanti e degli stretti sotto pressione, inviato su Telegram ogni mattina.

### Medi (qualche giorno)

6. **Affidabilità delle fonti** (Aegis, scala Admiralty). Un punteggio per testata: le notizie da fonti note per qualità pesano di più nell'impatto. Va costruito un elenco di domini con il voto.
7. **Ritmo della minaccia** (Aegis, "threat tempo"). Velocità con cui crescono le notizie su un paese: utile per vedere un'escalation prima che arrivi al picco.
8. **Indice 0-100 con intervallo di confidenza** (Iran_Conflict_Dashboard, ICEI). Trasformare la sorpresa in una scala 0-100 più leggibile, con un intervallo bootstrap per dire quanto è incerta.
9. **Fonte di riserva RSS** (Iran_Conflict_Dashboard). Se GDELT salta un giro, leggere i feed RSS di agenzie (Reuters, AP, ANSA) per non restare al buio.
10. **Verifica a posteriori** (prima versione fatta: ora serve tempo per accumulare allerte) (BasilSuhail, "hindsight validator"). Per ogni allerta passata, controllare cosa hanno fatto i mercati nei 5 giorni dopo e mostrare la percentuale di allerte "giuste". È il modo onesto di dire quanto vale il segnale.
11. **Costo di deviazione delle rotte** (SHIPLANE). Per ogni stretto, i giorni di navigazione in più e il costo stimato se chiude, ad esempio Suez contro Capo di Buona Speranza.

### Lato assicurativo, prossimi passi

- **Premi war risk reali.** Oggi la piattaforma misura le notizie e i titoli assicurativi, non i premi. Se si trova una fonte pubblica dei premi addizionali war risk marine per area, si può confrontare con l'indice degli stretti.
- **Portafoglio dell'assicuratore.** Fatto in una prima versione (indicatore di priorita'); il passo dopo e' usare frequenze e severita' storiche per stimare una perdita attesa.
- **Taratura dei trigger parametrici** su anni di storia GDELT (punto 14), per stimare frequenza di attivazione e rischio di base.

### Più ambiziosi (richiedono più lavoro o un servizio esterno gratuito)

12. **Sentiment finanziario con FinBERT** (BasilSuhail). Più preciso del tono GDELT sulle notizie economiche, ma pesante da far girare su GitHub Actions ogni 15 minuti.
13. **Filoni narrativi e cronologie per entità** (BasilSuhail). Raggruppare le notizie della stessa storia e mostrare la cronologia di un paese o di un leader.
14. **Database storico in cloud gratuito** (Global-News-Intel usa MotherDuck). Oggi teniamo 30 giorni nel ramo `dati`; per uno storico di anni servirebbe un database gratuito come MotherDuck o un file Parquet su Hugging Face.
15. **Chat sulle notizie con un modello linguistico** (Global-News-Intel, RAG). Domande come "cosa sta succedendo a Hormuz?" con risposte basate sul flusso. Ha un costo per le chiamate al modello, quindi va dopo.
16. **API unificata** (Forsyt). Un indirizzo con i dati in JSON per collegare altri strumenti. In parte esiste già: i file CSV del ramo `dati` sono leggibili da chiunque.

## Librerie che possono servire

- [alex9smith/gdelt-doc-api](https://github.com/alex9smith/gdelt-doc-api) (MIT): ricerche per parola chiave, utile per i preset per teatro (punto 4).
- [RBozydar/py-gdelt](https://github.com/RBozydar/py-gdelt) (MIT): client completo con BigQuery, utile per lo storico lungo (punto 14).
- [CatoMinor/GDELT-GKG-Themes](https://github.com/CatoMinor/GDELT-GKG-Themes) (MIT): elenco completo dei temi GKG, per raffinare canali e de-escalation.

## Fonti dei progetti

- Aegis, Forsyt, BasilSuhail, Iran_Conflict_Dashboard, py-gdelt, gdelt-doc-api, GDELT-GKG-Themes: licenza MIT, il codice si può riusare citandoli.
- Global-News-Intel, SHIPLANE, World-Conflict-Map: senza licenza dichiarata. Abbiamo preso solo idee, nessuna riga di codice, ed è giusto continuare così.
- Flussi degli stretti: U.S. Energy Information Administration, dati del primo semestre 2025 (Panama: anno fiscale 2025).

## Limiti da tenere a mente

- Il segnale non è ancora stato verificato fuori campione sul periodo in cui gira la piattaforma: il punto 10 serve proprio a questo.
- Un progetto simile (oil-market-stress-gdelt) ottiene fuori campione un'AUC di 0,615 sullo stress del petrolio: un segnale debole ma reale. È un riferimento realistico per le aspettative.
- Il volume di GDELT è calato di circa la metà dal 2016 al 2022: per questo la piattaforma usa quote e z-score, non conteggi assoluti.
