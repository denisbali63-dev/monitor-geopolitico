# Altre fonti e miglioramenti dell'indice

Valutazione fatta l'11/12/2026 controllando di persona che ogni fonte gratuita fosse raggiungibile e nel formato atteso.

## 1. Fonti: cosa conviene aggiungere

| Fonte | Gratis | Ritardo | Cosa aggiunge | Stato |
|---|---|---|---|---|
| GDELT 1.0, file eventi giornaliero | sì, senza account | 1 giorno (il file del 10/12 era online l'11/12 mattina) | La base dell'indice: quota conflittuale, tono, paesi, link alle notizie | **Integrata** in `gdelt_live.py`, parsing verificato |
| GPR giornaliero Caldara-Iacoviello (GPRD, ACT, THREAT) | sì | circa 4 giorni (l'11/12 l'ultimo dato era il 7/12) | L'indice di riferimento della letteratura, con la distinzione atti/minacce di H4 | **Integrata** |
| FRED: VIX, OVX (volatilità petrolio), GVZ (volatilità oro), Brent | sì | 1-2 giorni, Brent qualche giorno in più | Conferma di mercato per canale: energia con OVX e Brent, sistemico con VIX e oro | **Integrata** |
| GDELT 2.0, file ogni 15 minuti | sì | 15 minuti | Allerta in giornata invece che il giorno dopo | Consigliata come passo successivo (stesso tracciato, già verificato) |
| GDELT GKG (temi, luoghi, organizzazioni) | sì | 15 minuti | Temi già codificati (petrolio, commercio, sanzioni): classificazione del canale molto migliore delle parole chiave negli URL | Consigliata per il canale |
| ACLED | registrazione gratuita (myACLED), condizioni d'uso da leggere | settimanale | Eventi violenti verificati a mano, con vittime e attori: ottimi per validare e fare backtest, non per l'allerta del giorno | Consigliata per la validazione |
| GPR per paese (mensile) | sì | mensile | Pricing assicurativo per paese | Utile per il modulo assicurativo |
| CDS sovrani, gas TTF, Euro Stoxx 50 | non in modo affidabile e gratuito | — | Misure di mercato europee | Solo con accesso Bloomberg/Refinitiv dell'università |
| Mercati di previsione (es. probabilità di escalation) | sì | tempo reale | Aspettative prospettiche | Sperimentale, poca copertura |

Conclusione: per uno strumento quotidiano conviene **GDELT + GPR + mercati FRED**, che ora sono tutti nel monitor. ACLED serve a validare, non a dare l'allerta.

## 2. Dove e come migliorare l'indice

**Stato all'11/12/2026:** i punti 2, 3, 4, 6 e 7 sono implementati in `gdelt_realtime.py`, il 5 e il 6 in `backtest.py` (e nella scheda Backtest del terminale). Il punto 1 è implementato a metà: la definizione QuadClass o CAMEO si sceglie con `--definizione`, ma per avere la stessa scala della tesi serve il file `04_indice_gdelt.m`.

Cosa è stato verificato sui dati reali. Il filtro geopolitico più il conteggio per notizia tengono circa il 12% delle notizie (29 su 231, 28 su 229, 8 su 184 in tre quarti d'ora dell'11/12). Le notizie che restano sono davvero geopolitiche: esplosione in un impianto nucleare russo, autobomba a Kyiv, chiusura del confine tra Pakistan e Afghanistan, nuovo governo israeliano. I temi GKG si collegano agli eventi tramite l'URL nel 100% dei casi controllati.

Aggiunte dopo la ricerca su GitHub (vedi `PROGETTI_SIMILI.md`): eventi estremi con Goldstein ≤ -7, segnali fisici di Hormuz (petroliere e spread Brent-WTI), allerte come issue GitHub, backtest walk-forward.

Ulteriori modifiche: misura di de-escalation (tregue e negoziati tra attori statali, che attenua l'allerta); "pressione 24 ore" (media dell'indice nell'ultima giornata, accanto alla sorpresa dell'ultima ora); diagnostica per anno contro il calo del volume GDELT tra il 2016 e il 2022, verificato sui file pubblici (-48% di eventi, quota conflittuale stabile).

Elenco originale:

Gli interventi sono in ordine di priorità. Il primo è un prerequisito per tutti gli altri.

1. **Allineare definizione e formula.** Prima di tutto va chiuso il punto aperto della tesi: QuadClass 3/4 oppure CAMEO 13-20. Sul file reale del 10/12 la differenza è grande: 29.817 eventi contro 17.685 su 115.926. Poi la formula di `04_indice_gdelt.m` va portata in `gdelt_live.py`, così l'indice live ha la stessa scala della tesi.
2. **Togliere la cronaca locale.** Nei dati reali molti eventi di "conflitto materiale" sono arresti e reati comuni, con attori come polizia e criminali (es. India, Sudafrica). Un filtro sugli attori statali o militari, sui codici più gravi (18-20) o sugli eventi tra paesi diversi renderebbe l'indice più geopolitico e meno rumoroso.
3. **Contare le notizie, non gli eventi.** Un solo articolo genera spesso più eventi. Deduplicare per URL e pesare per numero di articoli riduce i picchi artificiali (lo stesso problema dell'artefatto di Capodanno).
4. **Classificare il canale con i temi GKG.** Oggi le parole chiave negli URL classificano solo il 19% del peso delle notizie di conflitto (verificato sul 10/12). Per questo il monitor sceglie il canale più sopra la sua norma e non quello più frequente. I temi GKG, o un topic model, darebbero una classificazione più solida e replicabile.
5. **Backtest fuori campione.** Si fa girare la stessa procedura sul 2015-2020 e si verificano le allerte del 2021-2025. Le domande sono due: quante allerte sono seguite da un CAR negativo, e quante perdite di mercato arrivano senza allerta. È il test che trasforma l'indicatore in uno strumento. Per la serie lunga conviene BigQuery: circa 7 MB al giorno via file diventano decine di GB.
6. **Pesi dell'indice composito stimati, non fissati.** Oggi il composito è la media semplice degli z di GDELT, GPR atti e VIX. I pesi andrebbero stimati nel backtest, ad esempio con una regressione dei CAR sugli z.
7. **Indici regionali.** Lo stesso calcolo, filtrato per paese dell'evento (Europa, Medio Oriente, Asia), serve per H1 e per il pricing assicurativo per area.

Ogni segnale del monitor resta una regola di lavoro basata su medie in campione, finché il punto 5 non è fatto.
