"""
MONITOR IN TEMPO REALE  -  rischio geopolitico e mercati
=======================================================================
Gira di continuo sul tuo Mac e:
  * ogni 15 minuti legge il nuovo file eventi GDELT 2.0 (gdeltv2/lastupdate.txt);
  * ogni minuto legge le quotazioni dei mercati (Yahoo Finance, ritardo ~15 min);
  * filtra le notizie davvero geopolitiche (attori statali o tra paesi diversi,
    temi GKG di conflitto; esclusa la cronaca locale) e le conta per URL;
  * calcola l'indice di SORPRESA sull'ultima ora rispetto ai giorni precedenti
    (quota di notizie geopolitiche + tono, z-score), il canale economico dai
    temi GKG e le regioni piu' sopra la norma;
  * combina GDELT, GPR atti e VIX in un indice composito (pesi dal backtest);
  * controlla se i mercati si muovono in modo coerente con quel canale;
  * aggiorna un cruscotto HTML che si ricarica da solo, scrive il registro delle
    allerte e manda una notifica sul Mac quando lo stato cambia.

Avvio:
    python3 gdelt_realtime.py              # gira finche' non premi Ctrl+C
    python3 gdelt_realtime.py --verifica   # controllo su dati reali noti
    python3 gdelt_realtime.py --una-volta  # un solo ciclo (prova)
Poi apri gdelt_live_dati/realtime/cruscotto.html nel browser.

Tre tipi di allerta:
  NOTIZIA            l'indice GDELT dell'ultima ora supera la soglia
  CONFERMATA         notizia + movimento anomalo dei mercati coerente con il canale
  MERCATO SENZA NOTIZIA  movimento anomalo dei mercati senza sorpresa GDELT
                      (e' il rischio di base: il mercato si muove per altro)

Limiti onesti: formula semplificata rispetto a 04_indice_gdelt.m; canale da
parole chiave (suggerimento); Yahoo Finance non e' un servizio ufficiale e puo'
cambiare o limitare l'accesso; le soglie e le azioni suggerite derivano da medie
storiche in campione e non sono testate fuori campione. Non e' consulenza finanziaria.
"""

from __future__ import annotations

import argparse
import html
import io
import json
import math
import os
import shutil
import time
import urllib.parse
import urllib.request
import warnings
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from gdelt_live import CANALI, ESITI_TESI, notifica, tokens

warnings.filterwarnings("ignore", category=RuntimeWarning)

DIR = Path(__file__).resolve().parent / "gdelt_live_dati" / "realtime"
SLOT_CSV = DIR / "slot_gdelt.csv"
LOG_CSV = DIR / "registro_allerte.csv"
URL_LAST = "http://data.gdeltproject.org/gdeltv2/lastupdate.txt"
URL_SLOT = "http://data.gdeltproject.org/gdeltv2/{ts}.export.CSV.zip"
URL_YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{s}?interval=5m&range=5d"
# variazione ufficiale del giorno, fino a 20 simboli per richiesta (verificato l'11/12/2026: con 25 risponde 400)
URL_SPARK = "https://query1.finance.yahoo.com/v7/finance/spark?symbols={s}&range=5d&interval=1d"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}

# GDELT 2.0 export: 61 colonne (verificato sul file 20261211110000)
V2_ROOT, V2_QUAD, V2_ART, V2_TONE, V2_GEO, V2_URL = 28, 29, 33, 34, 53, 60
V2_GOLD = 30  # scala Goldstein (-10 .. +10)

URL_GKG = "http://data.gdeltproject.org/gdeltv2/{ts}.gkg.csv.zip"
# Colonne aggiuntive (export): paese e tipo degli attori; GKG: 27 colonne, URL in 4, temi in 7
V2_A1C, V2_A2C, V2_A1T, V2_A2T = 7, 17, [12, 13, 14], [22, 23, 24]
GKG_URL, GKG_TEMI = 4, 7
GKG_EXTRAS = 26           # contiene <PAGE_TITLE> (presente nel 100% delle righe controllate l'11/12/2026)
V2_FULLNAME, V2_LAT, V2_LON, V2_SOURCES = 52, 56, 57, 32
V2_GEOTYPE = 51  # 1 = paese, 2 = stato USA, 3 = citta' USA, 4 = citta' nel mondo, 5 = stato/regione nel mondo
FEED_CSV = DIR / "feed.csv"
STORIA_CSV = DIR / "indice_storia.csv"
MERCATI_CSV = DIR / "mercati_storia.csv"

# Stretti marittimi: coordinate e flussi di petrolio EIA (1° semestre 2025, milioni di barili/giorno e quota del
# commercio marittimo di petrolio; Panama: anno fiscale 2025). Fonte: EIA, World Oil Transit Chokepoints (marzo 2026).
# Lo stretto di Taiwan non e' un passaggio petrolifero ma e' cruciale per commercio e semiconduttori: flusso n.d.
STRETTI = {
    "Hormuz": dict(lat=26.6, lon=56.3, mbd=20.9, quota=26, parole=("hormuz",)),
    "Malacca": dict(lat=2.5, lon=101.3, mbd=23.2, quota=29, parole=("malacca",)),
    "Suez": dict(lat=30.6, lon=32.3, mbd=4.9, quota=6, parole=("suez",)),
    "Bab el-Mandeb": dict(lat=12.6, lon=43.3, mbd=4.2, quota=5, parole=("mandeb", "red sea", "red-sea", "houthi")),
    "Stretti danesi": dict(lat=55.7, lon=11.0, mbd=4.9, quota=6, parole=("danish straits", "baltic")),
    "Stretti turchi": dict(lat=41.1, lon=29.05, mbd=3.7, quota=5, parole=("bosporus", "bosphorus", "dardanelles")),
    "Panama": dict(lat=9.1, lon=-79.7, mbd=2.3, quota=3, parole=("panama canal",)),
    "Taiwan": dict(lat=24.5, lon=119.5, mbd=None, quota=None, parole=("taiwan strait", "taiwan-strait")),
}
RAGGIO_KM = 350

# Transiti giornalieri di navi negli stretti: IMF PortWatch (dati AIS, gratuiti, servizio ArcGIS pubblico; verificato
# l'11/12/2026: dati dal 2019, ultimo giorno con circa 5 giorni di ritardo)
URL_PORTWATCH = ("https://services9.arcgis.com/weJ1QsnbMYJlCHdG/ArcGIS/rest/services/Daily_Chokepoints_Data/FeatureServer/0/"
                 "query?where={w}&outFields=date,portid,n_total,n_tanker,n_container,capacity_container,capacity_tanker"
                 "&orderByFields=date&resultOffset={o}&f=json")
PORTWATCH = {"Hormuz": "chokepoint6", "Malacca": "chokepoint5", "Suez": "chokepoint1", "Bab el-Mandeb": "chokepoint4",
             "Stretti turchi": "chokepoint3", "Stretti danesi": "chokepoint10", "Panama": "chokepoint2",
             "Taiwan": "chokepoint11", "Capo di Buona Speranza": "chokepoint7"}
# Quota del commercio mondiale di GNL: EIA, "About one-fifth of global LNG trade flows through the Strait of Hormuz"
# (24/6/2025, dati 2024). Per gli altri stretti EIA non da' un numero comparabile.
QUOTA_GNL = {"Hormuz": 20}
# Rotte commerciali come catene di stretti (il Capo di Buona Speranza e' l'alternativa a Suez e Mar Rosso)
CORRIDOI = {
    "Golfo -> Asia (petrolio e GNL)": ["Hormuz", "Malacca"],
    "Golfo -> Europa (petrolio e GNL)": ["Hormuz", "Bab el-Mandeb", "Suez"],
    "Asia -> Europa (container)": ["Malacca", "Bab el-Mandeb", "Suez"],
    "Asia orientale (chip e container)": ["Taiwan", "Malacca"],
    "Mar Nero (grano e petrolio)": ["Stretti turchi"],
    "Baltico (petrolio russo)": ["Stretti danesi"],
    "Pacifico <-> Atlantico": ["Panama"],
}
TRANSITI_CSV = DIR / "transiti.csv"


def transiti_portwatch(giorni: int = 1100) -> pd.DataFrame:
    """Scarica (al massimo ogni 6 ore) i transiti giornalieri degli ultimi `giorni` giorni negli stretti monitorati."""
    if TRANSITI_CSV.exists():
        vecchio = pd.read_csv(TRANSITI_CSV)
        meta = DIR / "transiti_meta.json"
        if meta.exists() and datetime.now(timezone.utc) - datetime.fromisoformat(json.loads(meta.read_text())["scaricato"]) \
                < timedelta(hours=6):
            return vecchio
    dal = (datetime.now(timezone.utc) - timedelta(days=giorni)).date().isoformat()
    ids = ",".join(f"'{v}'" for v in PORTWATCH.values())
    w = urllib.parse.quote(f"portid IN ({ids}) AND date >= '{dal}'")
    righe, o = [], 0
    while True:
        j = json.loads(_get(URL_PORTWATCH.format(w=w, o=o), timeout=60))
        righe += [f_["attributes"] for f_ in j.get("features", [])]
        if not j.get("exceededTransferLimit") or not j.get("features"):
            break
        o += len(j["features"])
    df = pd.DataFrame(righe)
    if df.empty:
        raise ValueError("PortWatch: nessun dato")
    nome = {v: k for k, v in PORTWATCH.items()}
    df["stretto"] = df["portid"].map(nome)
    df = df.drop(columns="portid").sort_values(["stretto", "date"])
    df.to_csv(TRANSITI_CSV, index=False)
    (DIR / "transiti_meta.json").write_text(json.dumps({"scaricato": datetime.now(timezone.utc).isoformat()}))
    return df


def corridoi(g: dict) -> dict:
    """Stress sugli stretti da due fonti indipendenti: le notizie (z GDELT) e le navi che passano davvero (PortWatch).
    Esposizione = 0,4 x quota del petrolio via mare (EIA) + 0,2 x quota del GNL (EIA) + 0,4 x quota della capacita'
    container tra gli stretti monitorati (PortWatch, ultimi 365 giorni). Rischio = esposizione/10 x stress, con
    stress = z notizie (se positivo) + calo dei transiti in z (se negativo)."""
    try:
        T = transiti_portwatch()
    except Exception as ex:  # noqa: BLE001
        return dict(errore=str(ex))
    T["date"] = pd.to_datetime(T["date"])
    ultimo = T["date"].max()
    anno = T[T["date"] > ultimo - pd.Timedelta(days=365)]
    cap_c = anno[anno["stretto"] != "Capo di Buona Speranza"].groupby("stretto")["capacity_container"].sum()
    quota_c = (cap_c / cap_c.sum() * 100).to_dict() if cap_c.sum() else {}
    stretti = {}
    for nome in PORTWATCH:
        t = T[T["stretto"] == nome].set_index("date")["n_total"].asfreq("D")
        if t.dropna().empty:
            continue
        m7 = t.rolling(7, min_periods=5).mean()
        # riferimento: i 3 anni precedenti, escluso l'ultimo mese, cosi' una crisi lunga non diventa la nuova normalita'
        base = m7[(m7.index <= ultimo - pd.Timedelta(days=30)) & (m7.index > ultimo - pd.Timedelta(days=1095))].dropna()
        att = float(m7.dropna().iloc[-1])
        z_tr = float((att - base.mean()) / base.std()) if len(base) > 30 and base.std() > 0 else float("nan")
        var = float(att / base.mean() - 1) * 100 if len(base) and base.mean() > 0 else float("nan")
        tk = T[T["stretto"] == nome].set_index("date")["n_tanker"]
        d = STRETTI.get(nome, {})
        z_news = g.get("stretti", {}).get(nome, {}).get("z", float("nan"))
        espo = 0.4 * (d.get("quota") or 0) + 0.2 * QUOTA_GNL.get(nome, 0) + 0.4 * quota_c.get(nome, 0)
        stress = (max(z_news, 0) if not math.isnan(z_news) else 0) + (max(-z_tr, 0) if not math.isnan(z_tr) else 0)
        stretti[nome] = dict(transiti_7g=att, media_3_anni=float(base.mean()) if len(base) else float("nan"), variazione_pct=var,
                             z_transiti=z_tr, petroliere_7g=float(tk.tail(7).mean()), z_notizie=z_news,
                             quota_petrolio=d.get("quota"), quota_gnl=QUOTA_GNL.get(nome), quota_container=quota_c.get(nome),
                             esposizione=espo, rischio=espo / 10 * stress if nome in STRETTI else float("nan"))
    rotte = {}
    for nome, catena in CORRIDOI.items():
        r_ = [stretti[k]["rischio"] for k in catena if k in stretti and not math.isnan(stretti[k]["rischio"])]
        peggiore = max(catena, key=lambda k: stretti.get(k, {}).get("rischio", -1) if not math.isnan(stretti.get(k, {}).get("rischio", float("nan"))) else -1)
        rotte[nome] = dict(stretti=catena, rischio=max(r_) if r_ else float("nan"), punto_critico=peggiore)
    cape = stretti.get("Capo di Buona Speranza", {})
    return dict(ultimo_giorno=ultimo.date().isoformat(), stretti=stretti, rotte=rotte,
                deviazione_capo_pct=cape.get("variazione_pct"),
                fonte="IMF PortWatch (transiti AIS giornalieri), EIA (petrolio 1° sem. 2025; GNL 2024)")


# Preset per teatro di crisi (idea da nabylb/aegis-intelligence, licenza MIT): paesi (codici FIPS di GDELT), parole
# chiave nel titolo o nell'URL, stretti e mercati da guardare, centro della mappa
TEATRI = {
    "Medio Oriente e Golfo": dict(paesi="IS WE GZ LE SY IZ IR SA YM JO KU QA AE BA MU",
                                  parole=("israel", "gaza", "iran", "tehran", "hezbollah", "hamas", "houthi", "hormuz"),
                                  stretti=["Hormuz", "Suez", "Bab el-Mandeb"],
                                  mercati=["BZ=F", "^OVX", "TA35.TA", "KSA", "FRO", "STNG", "DHT", "GC=F"],
                                  centro=(29, 47), scala=4),
    "Russia-Ucraina": dict(paesi="RS UP BO MD",
                           parole=("ukrain", "russia", "kremlin", "kyiv", "moscow", "putin", "zelensky", "crimea", "donbas"),
                           stretti=["Stretti turchi", "Stretti danesi"],
                           mercati=["TTF=F", "ZW=F", "ZC=F", "PA=F", "RHM.DE", "^STOXX50E", "EURCHF=X"],
                           centro=(50, 33), scala=4),
    "Taiwan e Asia orientale": dict(paesi="TW CH RP KN KS JA",
                                    parole=("taiwan", "south china sea", "taipei", "pyongyang", "north korea"),
                                    stretti=["Taiwan", "Malacca"],
                                    mercati=["^TWII", "EWT", "^HSI", "FXI", "^KS11", "^N225", "USDCNY=X", "HG=F"],
                                    centro=(26, 122), scala=3.5),
    "Mar Rosso e Corno d'Africa": dict(paesi="YM ER DJ SO SU EG ET",
                                       parole=("red sea", "houthi", "mandeb", "gulf of aden", "suez", "somali"),
                                       stretti=["Bab el-Mandeb", "Suez"],
                                       mercati=["MAERSK-B.CO", "HLAG.DE", "ZIM", "BDRY", "BZ=F", "FRO"],
                                       centro=(17, 41), scala=4),
    "India-Pakistan": dict(paesi="IN PK AF", parole=("kashmir", "pakistan", "india"),
                           stretti=[], mercati=["^BSESN", "EEM", "GC=F", "USDCNY=X"], centro=(30, 72), scala=4),
    "Penisola coreana": dict(paesi="KN KS", parole=("north korea", "pyongyang", "kim jong", "dprk", "korean peninsula"),
                             stretti=[], mercati=["^KS11", "JPY=X", "^N225", "GC=F"], centro=(38, 127), scala=5),
    "Mar Cinese Meridionale": dict(paesi="RP VM MY BX", parole=("south china sea", "spratly", "scarborough", "paracel",
                                                                "second thomas shoal"),
                                   stretti=["Malacca", "Taiwan"], mercati=["^HSI", "FXI", "USDCNY=X", "HG=F"], centro=(13, 114), scala=4),
    "America Latina": dict(paesi="VE CO MX CU HA EC PE BR AR BL NU GT HO ES",
                           parole=("venezuela", "maduro", "caracas", "colombia", "cartel", "cuba", "havana", "haiti", "ecuador"),
                           stretti=["Panama"], mercati=["CL=F", "BZ=F", "EEM", "EMB"], centro=(0, -70), scala=2.2),
    "Nord Africa e Sahel": dict(paesi="LY ML NG UV CD NI AG CG CT MZ TS MO",
                                parole=("sahel", "bamako", "malian", "niamey", "burkina", "africa corps", "libya", "tripoli", "benghazi",
                                        "congo", "goma", "boko haram", "mozambique"),
                                stretti=[], mercati=["BZ=F", "GC=F", "EMB", "TTF=F"], centro=(15, 12), scala=2.5),
    "Balcani e Caucaso": dict(paesi="RI KV BK MK MJ AM AJ GG TU",
                              parole=("serbia", "kosovo", "bosnia", "armenia", "azerbaijan", "nagorno", "tbilisi", "turkey",
                                      "erdogan", "ankara"),
                              stretti=["Stretti turchi"], mercati=["XU100.IS", "USDTRY=X", "TTF=F", "^STOXX50E"], centro=(42, 32), scala=4),
    # tutto cio' che non rientra nei teatri sopra (conteggio calcolato a parte)
    "Resto del mondo": dict(paesi="", parole=(), stretti=[], mercati=["^GSPC", "^VIX", "GC=F"], centro=(20, 0), scala=1),
}
RESTO = "Resto del mondo"


def _dist_km(lat, lon, lat0, lon0):
    la, lo, la0, lo0 = map(np.radians, (lat, lon, lat0, lon0))
    a = np.sin((la - la0) / 2) ** 2 + np.cos(la) * np.cos(la0) * np.sin((lo - lo0) / 2) ** 2
    return 6371 * 2 * np.arcsin(np.sqrt(a))


def impatto(articoli: float, fonti: float, goldstein: float) -> float:
    """Punteggio d'impatto 0-10 di una notizia: diffusione e gravita'. `fonti` e' il massimo tra le fonti GDELT dello
    slot e le testate indipendenti (domini diversi) che riportano lo stesso evento nelle 24 ore: le testate pesano piu'
    degli articoli, perche' molti articoli possono essere ripubblicazioni dello stesso lancio d'agenzia.
    Formula trasparente ispirata all'ImpactScore di BasilSuhail/news-intelligence-platform."""
    g = 0 if pd.isna(goldstein) else max(0.0, -goldstein)
    return float(min(10.0, 1.2 * np.log1p(articoli) + 2.0 * np.log1p(fonti) + 0.4 * g))

# Miglioramento 2: filtro geopolitico (verificato su 3 file reali dell'11/12/2026: tiene ~12% delle notizie,
# scarta cronaca locale, arresti, opinioni sulla politica interna)
TIPI_STATO = {"MIL", "GOV", "REB", "INS", "SEP", "UAF", "SPY", "IGO"}
TIPI_LOCALI = {"COP", "CRM", "JUD"}
TEMI_GEO = ("ARMEDCONFLICT", "MILITARY", "WB_2462_POLITICAL_VIOLENCE_AND_WAR", "TERROR", "WMD", "SANCTIONS", "COUP",
            "REBELLION", "INSURGENCY", "BLOCKADE", "MIL_", "SEIGE", "PEACEKEEPING", "CEASEFIRE")

# De-escalation (idea da prisha-x/GeoTrade, legata ad H4): notizie di cooperazione tra attori statali
# che parlano di tregue o negoziati. Una de-escalation sopra la norma attenua l'allerta.
TEMI_DEESC = ("CEASEFIRE", "PEACEKEEPING", "NEGOTIATIONS", "TAX_FNCACT_MEDIATOR", "PEACE")

# Miglioramento 4: canale dai temi GKG (prefissi; nomi dei temi verificati sul file GKG reale)
TEMI_CANALE = {
    "energia": ("ENV_OIL", "ENV_NATURALGAS", "ENV_NUCLEARPOWER", "ECON_OILPRICE", "ECON_GASOLINEPRICE", "ECON_HEATINGOIL",
                "ECON_NATGAS", "WB_507_", "WB_539_", "WB_548_", "FUELPRICES", "PIPELINE"),
    "commercio": ("SANCTIONS", "EPU_CATS_TRADE_POLICY", "WB_775_", "WB_776_", "WB_2575_", "ECON_FREETRADE", "BLOCKADE",
                  "ECON_TRADE", "MARITIME", "SHIPPING"),
    # sistemico: notizie di conflitto che parlano anche di contagio finanziario o armi di distruzione di massa
    # (i temi militari generici sono gia' nel filtro e su dati reali coprivano il 100% delle notizie)
    "sistemico": ("WMD", "NUCLEAR", "ECON_STOCKMARKET", "WB_1104_MACROECONOMIC_VULNERABILITY_AND_DEBT", "ECON_DEBT",
                  "ECON_CENTRALBANK", "ECON_WORLDCURRENCIES", "WB_318_"),
    "politico": ("ELECTION", "PROTEST", "COUP", "IMPEACHMENT", "REBELLION", "UNREST", "DEMOCRACY", "GOV_"),
    "contenuto": ("TERROR", "SUICIDE_ATTACK", "KIDNAP", "CRISISLEX_T03_DEAD"),
}

# Lato assicurativo: temi GKG contati su TUTTI i documenti dello slot (nomi verificati nell'elenco completo dei temi
# GKG, CatoMinor/GDELT-GKG-Themes). "Bellico" = il documento ha anche un tema di conflitto.
TEMI_BELLICI = ("ARMEDCONFLICT", "MILITARY", "TERROR", "BLOCKADE", "MIL_")
TEMI_ASSIC = {
    "marittimo": (("MARITIME_INCIDENT", "MARITIME_PIRACY", "PIRACY"), True),
    "aviazione": (("AVIATION_INCIDENT", "MANMADE_DISASTER_PLANE_CRASH"), True),
    "terrorismo": (("TERROR", "KIDNAP", "SUICIDE_ATTACK"), False),
    "politico": (("SANCTIONS", "ECON_NATIONALIZE", "CONFISCATION"), False),
    "cyber": (("CYBER_ATTACK",), False),
}

# Miglioramento 7: regioni dal paese dell'evento (codici FIPS usati da GDELT)
REGIONI = {
    "Europa": "UK FR GM IT SP PL NL BE SZ AU SW NO DA FI EI PO GR RO HU EZ LO BU HR SI LU EN LG LH UP BO MD SR MK AL BK MJ KV CY MT IC",
    "Russia": "RS",
    "Medio Oriente": "IS WE GZ LE SY IZ IR SA YM JO KU QA AE MU BA TU EG",
    "Asia-Pacifico": "CH JA KS KN TW IN PK AF ID RP VM TH BM MY AS NZ BG CE NP CB LA SN",
    "Americhe": "US CA MX BR AR VE CO CI PE EC BL CU HA",
    "Africa": "NI SF ET SU OD LY SO CG KE ML UV NG CD TS AG MO ZA ZI UG RW CT IV GH SG",
}
FIPS_REG = {c: r for r, cs in REGIONI.items() for c in cs.split()}

# Mercati per gruppo (simboli Yahoo verificati l'11/12/2026 dal browser: tutti rispondono con dati del giorno)
GRUPPI_MERCATI = {
    "Azionario Europa": {"^STOXX50E": "Euro Stoxx 50", "^STOXX": "Stoxx Europe 600", "FTSEMIB.MI": "FTSE MIB",
                         "^GDAXI": "DAX", "^FCHI": "CAC 40", "^FTSE": "FTSE 100"},
    "Azionario USA": {"^GSPC": "S&P 500"},
    "Asia, Medio Oriente ed emergenti": {"EEM": "Mercati emergenti (EEM)", "^N225": "Nikkei 225", "^HSI": "Hang Seng",
                                         "FXI": "Cina large cap (FXI)", "^TWII": "Taiwan (TAIEX)", "^KS11": "Corea (KOSPI)",
                                         "^BSESN": "India (Sensex)", "TA35.TA": "Israele (TA-35)", "XU100.IS": "Turchia (BIST 100)",
                                         "KSA": "Arabia Saudita (KSA)"},
    "Volatilita'": {"^VIX": "VIX", "^VVIX": "VVIX (volatilita' del VIX)", "^OVX": "OVX (volatilita' petrolio)",
                    "^GVZ": "GVZ (volatilita' oro)"},
    "Energia": {"BZ=F": "Brent", "CL=F": "WTI", "TTF=F": "Gas TTF", "NG=F": "Gas Henry Hub", "XLE": "Energetici USA (XLE)",
                "ENI.MI": "Eni", "SHEL.L": "Shell"},
    "Metalli e agricoli": {"GC=F": "Oro", "SI=F": "Argento", "HG=F": "Rame", "PA=F": "Palladio", "ZW=F": "Grano",
                           "ZC=F": "Mais", "ZS=F": "Soia"},
    "Tassi, valute e credito": {"^TNX": "Rendimento Treasury 10a", "EURUSD=X": "EUR/USD", "EURCHF=X": "EUR/CHF",
                                "JPY=X": "USD/JPY", "USDCNY=X": "USD/CNY", "USDTRY=X": "USD/TRY",
                                "HYG": "High yield USA (HYG)", "EMB": "Bond emergenti in USD (EMB)"},
    # segnali "fisici" delle rotte (idea da SecondOrderEdge/Iran_Conflict_Dashboard, licenza MIT)
    "Trasporto marittimo": {"FRO": "Frontline (petroliere)", "STNG": "Scorpio Tankers", "DHT": "DHT (petroliere)",
                            "MAERSK-B.CO": "Maersk", "HLAG.DE": "Hapag-Lloyd", "ZIM": "ZIM", "BDRY": "Noli secchi (BDRY)"},
    "Difesa": {"RHM.DE": "Rheinmetall", "LDO.MI": "Leonardo", "BA.L": "BAE Systems", "HO.PA": "Thales",
               "SAAB-B.ST": "Saab", "KOG.OL": "Kongsberg", "LMT": "Lockheed Martin", "NOC": "Northrop Grumman",
               "GD": "General Dynamics", "RTX": "RTX", "ITA": "Difesa USA (ITA)"},
    "Assicurazioni e riassicurazione": {"MUV2.DE": "Munich Re", "SREN.SW": "Swiss Re", "HNR1.DE": "Hannover Re",
                                        "SCR.PA": "SCOR", "G.MI": "Generali", "ALV.DE": "Allianz", "CS.PA": "AXA",
                                        "ZURN.SW": "Zurich", "UNI.MI": "Unipol", "HSX.L": "Hiscox (Lloyd's)",
                                        "LRE.L": "Lancashire (Lloyd's)", "CB": "Chubb", "AIG": "AIG", "TRV": "Travelers",
                                        "KIE": "Assicurativi USA (KIE)"},
    "Cyber": {"CIBR": "Cybersecurity (CIBR)", "IHAK": "Cybersecurity (IHAK)"},
    # legati alle dichiarazioni dei capi azienda (dichiarazioni.py) e ai temi dei portafogli
    "Chip e materie critiche": {"NVDA": "Nvidia", "TSM": "TSMC (ADR)", "ASML.AS": "ASML", "SMH": "Semiconduttori (SMH)",
                                "REMX": "Terre rare (REMX)", "URA": "Uranio (URA)"},
}
MERCATI = {s_: n_ for gr in GRUPPI_MERCATI.values() for s_, n_ in gr.items()}
GRUPPO_DI = {s_: g_ for g_, gr in GRUPPI_MERCATI.items() for s_ in gr}
# i mercati principali si leggono a ogni ciclo e sono gli unici che possono far scattare MERCATO SENZA NOTIZIA:
# con 80 titoli qualche movimento anomalo c'e' quasi sempre, e lo stato perderebbe significato
PRINCIPALI = ["^STOXX50E", "FTSEMIB.MI", "^GSPC", "EEM", "^VIX", "BZ=F", "CL=F", "TTF=F", "GC=F", "^TNX", "EURUSD=X",
              "FRO", "STNG", "DHT", "MUV2.DE", "SREN.SW", "RHM.DE", "ITA"]
# panieri a pesi uguali usati dalla piattaforma e dal lato assicurativo
PANIERI = {
    "Riassicuratori": ["MUV2.DE", "SREN.SW", "HNR1.DE", "SCR.PA"],
    "Assicuratori Europa": ["G.MI", "ALV.DE", "CS.PA", "ZURN.SW", "UNI.MI"],
    "Specialisti Lloyd's": ["HSX.L", "LRE.L"],
    "Assicuratori USA": ["CB", "AIG", "TRV", "KIE"],
    "Difesa": list(GRUPPI_MERCATI["Difesa"]),
    "Petroliere": ["FRO", "STNG", "DHT"],
    "Container": ["MAERSK-B.CO", "HLAG.DE", "ZIM"],
}
# Movimento atteso per canale: +1 sale, -1 scende (dalla tesi e dalla logica del canale)
ATTESI = {
    "sistemico": {"^VIX": +1, "^STOXX50E": -1, "^GSPC": -1, "GC=F": +1, "HYG": -1, "RHM.DE": +1, "ITA": +1},
    "energia": {"BZ=F": +1, "TTF=F": +1, "^OVX": +1, "^STOXX50E": -1, "FRO": +1, "STNG": +1, "DHT": +1},
    "commercio": {"EEM": -1, "^GSPC": -1, "^STOXX50E": -1, "^HSI": -1, "HG=F": -1},
    "politico": {"^VIX": +1},
    "contenuto": {"^VIX": +1, "RHM.DE": +1, "ITA": +1},
}


def _get(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# --------------------------------------------------------------------------
# GDELT ogni 15 minuti
# --------------------------------------------------------------------------
def _unzip_tsv(url: str, cols: list[int]) -> pd.DataFrame:
    raw = _get(url)
    with zipfile.ZipFile(io.BytesIO(raw)) as z, z.open(z.namelist()[0]) as f:
        return pd.read_csv(f, sep="\t", header=None, dtype=str, quoting=3, on_bad_lines="skip", usecols=cols,
                           encoding_errors="replace")


def _ha(temi: str, prefissi: tuple) -> bool:
    return any(t.startswith(prefissi) for t in str(temi).split(";") if t)


def slot_stats(ts: str, gkg: bool = True, definizione: str = "quadclass") -> dict | None:
    """Statistiche di uno slot di 15 minuti. Unita' di conto: la NOTIZIA (URL unico), non l'evento
    (miglioramento 3): un articolo che genera dieci eventi conta una volta."""
    try:
        ev = _unzip_tsv(URL_SLOT.format(ts=ts), [V2_ROOT, V2_QUAD, V2_GOLD, V2_SOURCES, V2_ART, V2_TONE, V2_FULLNAME, V2_GEO,
                                                 V2_LAT, V2_LON, V2_URL, V2_A1C, V2_A2C, *V2_A1T, *V2_A2T, V2_GEOTYPE])
        titoli = None
        if gkg:
            gk = (_unzip_tsv(URL_GKG.format(ts=ts), [GKG_URL, GKG_TEMI, GKG_EXTRAS])
                  .rename(columns={GKG_URL: "url", GKG_TEMI: "temi", GKG_EXTRAS: "extra"}).drop_duplicates("url").set_index("url"))
            temi = gk["temi"]
            titoli = gk["extra"].fillna("").str.extract(r"<PAGE_TITLE>(.*?)</PAGE_TITLE>", expand=False)
        else:
            temi = None
    except Exception:  # noqa: BLE001  (slot mancante: GDELT ha qualche buco)
        return None
    ev = ev.rename(columns={V2_ROOT: "root", V2_QUAD: "quad", V2_GOLD: "gold", V2_TONE: "tone", V2_GEO: "geo", V2_URL: "url",
                            V2_A1C: "a1c", V2_A2C: "a2c", V2_SOURCES: "fonti", V2_ART: "art", V2_FULLNAME: "luogo",
                            V2_LAT: "lat", V2_LON: "lon", V2_GEOTYPE: "geo_tipo"})
    for c in ("root", "quad", "tone", "gold", "fonti", "art", "lat", "lon", "geo_tipo"):
        ev[c] = pd.to_numeric(ev[c], errors="coerce")
    tipi = ev[[*V2_A1T, *V2_A2T]].apply(lambda r: {x for x in r if isinstance(x, str)}, axis=1)
    stato = tipi.apply(lambda t: bool(t & TIPI_STATO))
    locale = tipi.apply(lambda t: bool(t & TIPI_LOCALI)) & ~stato
    inter = ev["a1c"].notna() & ev["a2c"].notna() & (ev["a1c"] != ev["a2c"])
    conf = ev["root"].between(13, 20) if definizione == "cameo" else ev["quad"].isin([3, 4])
    geo = conf & ~locale & (stato | inter | (ev["root"] >= 18))
    if temi is not None:  # la notizia deve parlare di un tema geopolitico secondo il GKG
        geo &= ev["url"].map(temi).fillna("").apply(lambda t: _ha(t, TEMI_GEO))
    coop = ev["quad"].isin([1, 2]) & (stato | inter)
    if temi is not None:
        coop &= ev["url"].map(temi).fillna("").apply(lambda t: _ha(t, TEMI_DEESC))
    else:
        coop &= ev["url"].apply(lambda u: bool(tokens(u) & {"ceasefire", "truce", "peace", "talks", "negotiations"}))
    url_tot = ev["url"].nunique()
    sel = ev.loc[geo].drop_duplicates("url")
    # notizie con almeno un evento estremo (Goldstein <= -7), idea da inigo-diez/oil-market-stress-gdelt
    estremi = ev.loc[geo & (ev["gold"] <= -7), "url"].nunique()
    out = dict(ts=ts, n=int(url_tot), n_geo=len(sel), n_estremi=int(estremi), n_deesc=int(ev.loc[coop, "url"].nunique()),
               tone_sum=float(sel["tone"].sum()), n_tone=int(sel["tone"].notna().sum()))
    if temi is not None:
        out["n_gkg"] = int(len(temi))
        bellico = temi.fillna("").apply(lambda t: _ha(t, TEMI_BELLICI))
        for k, (pref, serve_bellico) in TEMI_ASSIC.items():
            hit = temi.fillna("").apply(lambda t, p=pref: _ha(t, p))
            out[f"a_{k}"] = int((hit & bellico).sum() if serve_bellico else hit.sum())
    esempi = {}
    for ch in CANALI:
        if temi is not None:
            hit = sel["url"][sel["url"].map(temi).fillna("").apply(lambda t, c=ch: _ha(t, TEMI_CANALE[c]))]
        else:
            hit = sel["url"][sel["url"].apply(lambda u, c=ch: bool(tokens(u).intersection(CANALI[c])))]
        out[f"w_{ch}"] = len(hit)
        esempi[ch] = hit.head(3).tolist()
    reg = sel["geo"].map(FIPS_REG).fillna("Altro").value_counts()
    for r in [*REGIONI, "Altro"]:
        out[f"r_{r}"] = int(reg.get(r, 0))
    out["esempi"] = json.dumps(esempi)
    out["paesi"] = json.dumps(sel["geo"].dropna().value_counts().head(5).to_dict())

    # Feed delle notizie geopolitiche: una riga per URL, con titolo, luogo, coordinate, canali e impatto
    # "internazionale": almeno un evento con attori statali o tra paesi diversi. Gli altri sono entrati nel filtro solo
    # perche' violenti (CAMEO 18-20, es. una sparatoria locale con temi di terrorismo): restano nell'indice, ma nel
    # rapporto e nelle notizie in evidenza vengono dopo
    g_ev = ev.loc[geo].assign(internazionale=(stato | inter)[geo])
    agg = g_ev.groupby("url").agg(art=("art", "max"), fonti=("fonti", "max"), gold=("gold", "min"), tono=("tone", "mean"),
                                  paese=("geo", "first"), luogo=("luogo", "first"), lat=("lat", "first"), lon=("lon", "first"),
                                  internazionale=("internazionale", "max"), root=("root", "max"), geo_tipo=("geo_tipo", "max"))
    agg["titolo"] = agg.index.map(titoli).fillna("") if titoli is not None else ""
    agg["titolo"] = agg["titolo"].map(lambda t: html.unescape(str(t)) if t else "")
    agg["canali"] = [",".join(c for c in CANALI if (_ha(temi.get(u, ""), TEMI_CANALE[c]) if temi is not None
                                                    else bool(tokens(u).intersection(CANALI[c])))) for u in agg.index]
    agg["regione"] = agg["paese"].map(FIPS_REG).fillna("Altro")
    agg["impatto"] = [impatto(a_, f_, g_) for a_, f_, g_ in zip(agg["art"], agg["fonti"], agg["gold"])]
    # stretti marittimi: notizia entro RAGGIO_KM dallo stretto oppure che lo nomina nel titolo, nel luogo o nell'URL
    testo = (agg["titolo"].str.lower() + " " + agg["luogo"].fillna("").str.lower() + " " + agg.index.str.lower())
    agg["stretti"] = ""
    for nome, d in STRETTI.items():
        vicino = _dist_km(agg["lat"].fillna(-99), agg["lon"].fillna(0), d["lat"], d["lon"]) < RAGGIO_KM
        citato = testo.apply(lambda t, p=d["parole"]: any(w in t for w in p))
        hit = vicino | citato
        out[f"s_{nome}"] = int(hit.sum())
        agg.loc[hit, "stretti"] = agg.loc[hit, "stretti"] + nome + ","
    agg["teatri"] = ""
    for nome, d in TEATRI.items():
        hit = agg["paese"].isin(d["paesi"].split()) | testo.apply(lambda t, p=d["parole"]: any(w in t for w in p))
        out[f"t_{nome}"] = int(hit.sum())
        agg.loc[hit, "teatri"] = agg.loc[hit, "teatri"] + nome + ","
    resto = agg["teatri"] == ""
    out[f"t_{RESTO}"] = int(resto.sum())
    agg.loc[resto, "teatri"] = RESTO + ","
    agg["ts"] = ts
    out["_feed"] = agg.reset_index().round({"tono": 2, "impatto": 1, "lat": 3, "lon": 3}).to_dict("records")
    return out


def ultimo_slot() -> str:
    txt = _get(URL_LAST, timeout=30).decode()
    return txt.split()[2].rsplit("/", 1)[1].split(".")[0]  # es. 20261211110000


def slot_precedenti(ts: str, n: int) -> list[str]:
    t = datetime.strptime(ts, "%Y%m%d%H%M%S")
    return [(t - timedelta(minutes=15 * i)).strftime("%Y%m%d%H%M%S") for i in range(n, -1, -1)]


def salva_feed(nuovo: pd.DataFrame, last: str, ore: int = 24, max_righe: int = 4000) -> None:
    """Feed delle ultime 24 ore, senza doppioni: stesso URL, oppure titoli quasi identici di testate diverse
    (deduplicazione approssimata come in nabylb/aegis-intelligence)."""
    vecchio = pd.read_csv(FEED_CSV, dtype={"ts": str}) if FEED_CSV.exists() else pd.DataFrame()
    f = pd.concat([vecchio, nuovo], ignore_index=True)
    lim = (datetime.strptime(last, "%Y%m%d%H%M%S") - timedelta(hours=ore)).strftime("%Y%m%d%H%M%S")
    f = f[f["ts"].astype(str) >= lim].sort_values(["impatto", "ts"], ascending=[False, False])
    f = f.drop_duplicates("url")
    chiave = f["titolo"].fillna("").str.lower().str.replace(r"[^a-z0-9 ]", "", regex=True).str.split().str[:8].str.join(" ")
    f = f[(chiave == "") | ~chiave.duplicated()].copy()
    # Testate indipendenti (miglioramento dell'impatto): notizie di domini diversi sullo stesso evento, cioe' stesso
    # luogo preciso (citta' o regione, non il centro del paese) e stesso tipo di evento CAMEO nelle ultime 24 ore.
    f["dominio"] = f["url"].astype(str).str.extract(r"https?://(?:www\.)?([^/]+)", expand=False).fillna("")
    preciso = f["geo_tipo"].fillna(0).isin([3, 4, 5]) & f["lat"].notna() if "geo_tipo" in f else pd.Series(False, index=f.index)
    radice = f["root"] if "root" in f else pd.Series(np.nan, index=f.index)
    gruppo = np.where(preciso, f["paese"].astype(str) + "|" + f["lat"].round(1).astype(str) + "|" + f["lon"].round(1).astype(str)
                      + "|" + radice.astype(str), "u|" + f["url"].astype(str))
    f["testate"] = f.groupby(gruppo)["dominio"].transform("nunique").clip(lower=1)
    f["impatto"] = [impatto(a_, max(fo, te), g_) for a_, fo, te, g_ in
                    zip(f["art"].fillna(1), f["fonti"].fillna(1), f["testate"], f["gold"])]
    f = f.drop(columns="dominio").sort_values(["impatto", "ts"], ascending=[False, False])
    f.head(max_righe).to_csv(FEED_CSV, index=False)


def aggiorna_gdelt(store: pd.DataFrame, giorni_base: int, gkg: bool = True, definizione: str = "quadclass") -> pd.DataFrame:
    last = ultimo_slot()
    voluti = slot_precedenti(last, giorni_base * 96)
    fatti = set(store["ts"].astype(str)) if not store.empty else set()
    mancanti = [t for t in voluti if t not in fatti]
    if mancanti:
        if len(mancanti) > 8:
            print(f"Scarico {len(mancanti)} file GDELT (prima volta: qualche minuto)...")
        with ThreadPoolExecutor(8) as ex:
            nuovi = [r for r in ex.map(lambda t: slot_stats(t, gkg, definizione), mancanti) if r]
        feed_nuovo = [riga for r in nuovi for riga in r.pop("_feed", [])]
        if feed_nuovo:
            salva_feed(pd.DataFrame(feed_nuovo), last)
        # gli slot che non esistono vengono segnati per non riprovarli all'infinito
        vuoti = [dict(ts=t, n=0) for t in mancanti if t not in {r["ts"] for r in nuovi} and t != last]
        store = pd.concat([store, pd.DataFrame(nuovi + vuoti)], ignore_index=True)
        store["ts"] = store["ts"].astype(str)
        store = store.drop_duplicates("ts", keep="last").sort_values("ts")
        store = store[store["ts"] >= voluti[0]]
        store.to_csv(SLOT_CSV, index=False)
    return store


def indice_ora(store: pd.DataFrame, finestra: int = 4) -> dict:
    """Somma gli ultimi `finestra` slot (1 ora) e li confronta con tutte le ore precedenti della baseline."""
    s = store[store["n"] > 0].sort_values("ts").reset_index(drop=True)
    regs = [*REGIONI, "Altro"]
    for c_ in ("n_estremi", "n_deesc", "n_gkg", *[f"s_{k}" for k in STRETTI], *[f"a_{k}" for k in TEMI_ASSIC],
               *[f"t_{k}" for k in TEATRI]):
        if c_ not in s:
            s[c_] = np.nan
    cols = [f"s_{k}" for k in STRETTI] + [f"t_{k}" for k in TEATRI] + [f"a_{k}" for k in TEMI_ASSIC] + ["n_gkg", "n", "n_geo", "n_estremi", "n_deesc", "tone_sum", "n_tone"] + [f"w_{c}" for c in CANALI] + [f"r_{r}" for r in regs]
    roll = s[cols].rolling(finestra).sum()
    roll["quota"] = roll["n_geo"] / roll["n"]
    roll["tono"] = roll["tone_sum"] / roll["n_tone"]
    roll["estremi"] = roll["n_estremi"] / roll["n"]
    roll["deesc"] = roll["n_deesc"] / roll["n"]
    for c in CANALI:
        roll[f"q_{c}"] = roll[f"w_{c}"] / roll["n_geo"]
    for r in regs:
        roll[f"g_{r}"] = roll[f"r_{r}"] / roll["n"]
    roll["ts"] = s["ts"]
    base, cur = roll.iloc[:-finestra].dropna(subset=["quota"]), roll.iloc[-1]

    def z(col, segno=1):
        sd = base[col].std()
        return float(segno * (cur[col] - base[col].mean()) / sd) if sd and sd > 0 else float("nan")

    zq, zt = z("quota"), z("tono", -1)
    indice = float(np.nanmean([zq, zt]))
    ze, zd = z("estremi"), z("deesc")
    zst = {}
    for k in STRETTI:  # notizie sullo stretto nell'ultima ora, z rispetto alla norma
        roll[f"st_{k}"] = roll[f"s_{k}"] / roll["n"]
        base_k = roll.iloc[:-finestra][f"st_{k}"].dropna()
        sd = base_k.std()
        zst[k] = dict(n=int(cur[f"s_{k}"]) if pd.notna(cur[f"s_{k}"]) else 0,
                      z=float((roll.iloc[-1][f"st_{k}"] - base_k.mean()) / sd) if sd and sd > 0 else float("nan"))
    for k in TEMI_ASSIC:
        roll[f"ass_{k}"] = roll[f"a_{k}"] / roll["n_gkg"]
    base, cur = roll.iloc[:-finestra].dropna(subset=["quota"]), roll.iloc[-1]
    z_ass = {k: z(f"ass_{k}") for k in TEMI_ASSIC}
    n_ass = {k: int(cur[f"a_{k}"]) if pd.notna(cur[f"a_{k}"]) else 0 for k in TEMI_ASSIC}
    zte = {}
    for k in TEATRI:  # notizie sul teatro nell'ultima ora, z rispetto alla norma (come per gli stretti)
        roll[f"te_{k}"] = roll[f"t_{k}"] / roll["n"]
        base_k = roll.iloc[:-finestra][f"te_{k}"].dropna()
        sd = base_k.std()
        zte[k] = dict(n=int(cur[f"t_{k}"]) if pd.notna(cur[f"t_{k}"]) else 0,
                      z=float((roll.iloc[-1][f"te_{k}"] - base_k.mean()) / sd) if sd and sd > 0 else float("nan"))
    zc = {c: z(f"q_{c}") for c in CANALI}
    zr = {r: z(f"g_{r}") for r in regs}
    ch = max(zc, key=lambda k: -np.inf if math.isnan(zc[k]) else zc[k])
    ultimi = s.iloc[-finestra:]
    esempi = {}
    for e in ultimi["esempi"].dropna():
        for k, v in json.loads(e).items():
            esempi.setdefault(k, []).extend(v)
    paesi = {}
    for p in ultimi["paesi"].dropna():
        for k, v in json.loads(p).items():
            paesi[k] = paesi.get(k, 0) + v
    serie = roll.dropna(subset=["quota"]).tail(96)
    zs = ((serie["quota"] - base["quota"].mean()) / base["quota"].std()
          - (serie["tono"] - base["tono"].mean()) / base["tono"].std()) / 2
    pressione = float(zs.tail(96).mean()) if len(zs) else float("nan")  # media dell'indice nelle ultime 24 ore
    return dict(ts=cur["ts"], indice=indice, z_quota=zq, z_tono=zt, z_estremi=ze, z_deesc=zd, pressione=pressione, stretti=zst,
                canale=ch, z_canali=zc, z_regioni=zr, z_assic=z_ass, n_assic=n_ass, teatri=zte,
                slot_presenti=int(len(s)), slot_attesi=int(len(store)),
                notizie_geo=int(cur["n_geo"]), notizie_tot=int(cur["n"]),
                affidabile=bool(cur["n"] >= base["n"].quantile(0.25)), esempi=esempi,
                paesi=dict(sorted(paesi.items(), key=lambda x: -x[1])[:6]),
                storia=list(zip(serie["ts"].tolist(), zs.round(2).tolist())), n_ore_base=len(base))


# --------------------------------------------------------------------------
# Mercati ogni minuto
# --------------------------------------------------------------------------
def quotazione(sym: str) -> dict | None:
    try:
        j = json.loads(_get(URL_YAHOO.format(s=urllib.parse.quote(sym)), timeout=20))
        r = j["chart"]["result"][0]
        m = r["meta"]
        c = pd.Series(r["indicators"]["quote"][0]["close"], index=pd.to_datetime(r["timestamp"], unit="s", utc=True),
                      dtype=float).dropna()
        prezzo = float(m["regularMarketPrice"])
        # chiusura precedente = ultima barra del giorno di borsa prima di quello dell'ultima quotazione (ora locale della
        # borsa). Attenzione: con range=5d "chartPreviousClose" e' la chiusura di 5 giorni fa, non quella di ieri.
        giorno = c.index.tz_convert(m.get("exchangeTimezoneName") or "UTC").date
        prima = c[giorno < giorno[-1]]
        prec = float(prima.iloc[-1]) if len(prima) else float(m.get("chartPreviousClose") or prezzo)
        # rendimento ultimi 15 min (3 barre da 5 min) e suo z rispetto ai 5 giorni
        r15 = np.log(c).diff(3).dropna()
        z15 = float((r15.iloc[-1] - r15.mean()) / r15.std()) if len(r15) > 30 else float("nan")
        t_ult = datetime.fromtimestamp(m["regularMarketTime"], timezone.utc)
        return dict(simbolo=sym, nome=MERCATI[sym], gruppo=GRUPPO_DI[sym], prezzo=prezzo,
                    # mercato aperto = ultima quotazione negli ultimi 40 minuti (Yahoo ha ~15 min di ritardo):
                    # un mercato chiuso non puo' confermare ne' smentire una notizia
                    aperto=bool(datetime.now(timezone.utc) - t_ult < timedelta(minutes=40)),
                    var_giorno=(prezzo / prec - 1) * 100 if sym != "^TNX" else prezzo - prec,
                    var_15m=float(r15.iloc[-1] * 100) if len(r15) else float("nan"), z_15m=z15,
                    ora=t_ult.isoformat(timespec="minutes"))
    except Exception:  # noqa: BLE001
        return None


_CACHE_MERCATI: dict[str, dict] = {}


def mercati(tutti: bool = True) -> list[dict]:
    """Legge le quotazioni. In locale i mercati principali si leggono a ogni ciclo e gli altri ogni 5 minuti
    (tutti=False usa l'ultima lettura in memoria per i secondari), per non sovraccaricare Yahoo."""
    simboli = list(MERCATI) if tutti or not _CACHE_MERCATI else PRINCIPALI
    with ThreadPoolExecutor(4) as ex:
        for q in ex.map(quotazione, simboli):
            if q:
                _CACHE_MERCATI[q["simbolo"]] = q
    # la variazione del giorno ufficiale di Yahoo (sulla chiusura o sul settlement di ieri) sostituisce la stima dalle
    # barre a 5 minuti, che per i future puo' differire di qualche punto
    for i in range(0, len(simboli), 20):
        try:
            j = json.loads(_get(URL_SPARK.format(s=urllib.parse.quote(",".join(simboli[i:i + 20]))), timeout=20))
            for r in j["spark"]["result"]:
                m = r["response"][0]["meta"]
                x = _CACHE_MERCATI.get(r["symbol"])
                pct = m.get("regularMarketChangePercent")
                if x is None or pct is None:
                    continue
                pz = float(m.get("regularMarketPrice", x["prezzo"]))
                x["var_giorno"] = float(pct) if r["symbol"] != "^TNX" else pz - pz / (1 + float(pct) / 100)
        except Exception:  # noqa: BLE001  (resta la stima dalle barre a 5 minuti)
            pass
    return [_CACHE_MERCATI[s_] for s_ in MERCATI if s_ in _CACHE_MERCATI]


def panieri(q: list[dict]) -> dict:
    """Panieri a pesi uguali: variazione del giorno e degli ultimi 15 minuti, e scarto rispetto al mercato di riferimento
    (Euro Stoxx 50 per i titoli europei, S&P 500 per quelli USA)."""
    by = {x["simbolo"]: x for x in q}
    rif = {"Riassicuratori": "^STOXX50E", "Assicuratori Europa": "^STOXX50E", "Specialisti Lloyd's": "^FTSE",
           "Assicuratori USA": "^GSPC", "Difesa": "^STOXX50E", "Petroliere": "^GSPC", "Container": "^STOXX50E"}
    out = {}
    for nome, simboli in PANIERI.items():
        xs = [by[s_] for s_ in simboli if s_ in by]
        if not xs:
            continue
        vg = float(np.nanmean([x["var_giorno"] for x in xs]))
        v15 = float(np.nanmean([x["var_15m"] for x in xs]))
        r = by.get(rif[nome])
        out[nome] = dict(var_giorno=vg, var_15m=v15, n=len(xs), riferimento=MERCATI[rif[nome]],
                         relativo_giorno=vg - r["var_giorno"] if r else float("nan"))
    return out


# --------------------------------------------------------------------------
# Lato assicurativo: livello di attenzione per linea di business
# --------------------------------------------------------------------------
LINEE_ASSIC = {
    "Marine war (scafi e carichi)": "Le coperture war risk marine hanno di solito un preavviso di cancellazione di 7 giorni: "
                                    "controllare le aree elencate dal Joint War Committee di Lloyd's, i premi addizionali "
                                    "per transito e le navi in rotta verso lo stretto.",
    "Aviazione war risk": "Chiusure di spazio aereo e voli dirottati; anche qui le coperture war si possono cancellare con "
                          "breve preavviso. Controllare flotte e aeroporti nelle regioni sopra la norma.",
    "Violenza politica e terrorismo": "Accumulo di somme assicurate nelle citta' colpite, esclusioni guerra nelle polizze "
                                      "property, coperture SRCC (scioperi, sommosse, tumulti).",
    "Rischio politico e credito commerciale": "Sanzioni, confische ed espropri: esposizioni verso i paesi coinvolti, clausole "
                                              "sanzionatorie, limiti per paese nel credito commerciale.",
    "Energia (onshore e offshore)": "Impianti, raffinerie e piattaforme nelle regioni in tensione; interruzione di attivita' "
                                    "per mancanza di forniture.",
    "Cyber": "Attacchi attribuiti a Stati: verificare l'esclusione guerra e cyber statale nelle polizze (ad esempio le "
             "clausole Lloyd's LMA 5564-5567) e il rischio di accumulo su molti assicurati insieme.",
    "Investimenti e solvibilita'": "Lato attivo del bilancio: azioni, spread di credito e cambi. Stress test ORSA con lo "
                                   "scenario geopolitico in corso.",
}


def assicurazioni(g: dict, q: list[dict], comp: dict, pan: dict, cor: dict | None = None) -> dict:
    """Per ogni linea un indicatore guida (z rispetto alla norma, regole di lavoro trasparenti) e il livello:
    normale sotto 1, attenzione tra 1 e 2, alto sopra 2. Non e' un modello attuariale."""
    za, zc = g.get("z_assic", {}), g.get("z_canali", {})

    def mx(*vals):
        v = [x for x in vals if x is not None and not (isinstance(x, float) and math.isnan(x))]
        return max(v) if v else float("nan")
    stretto = max(g.get("stretti", {}).items(), key=lambda kv: -np.inf if math.isnan(kv[1]["z"]) else kv[1]["z"],
                  default=("", {"z": float("nan")}))
    reg_alte = [r for r, v in g.get("z_regioni", {}).items() if not math.isnan(v) and v > 2]
    # navi che non passano piu': -z dei transiti (PortWatch), il piu' forte tra gli stretti
    cali = {k: -v["z_transiti"] for k, v in (cor or {}).get("stretti", {}).items()
            if k in STRETTI and not math.isnan(v["z_transiti"])}
    calo = max(cali.items(), key=lambda kv: kv[1]) if cali else ("", float("nan"))
    guida = {
        "Marine war (scafi e carichi)": (mx(za.get("marittimo"), stretto[1]["z"], calo[1]),
                                         f"incidenti marittimi in contesto bellico z {fmt_z(za.get('marittimo'))}; "
                                         f"stretto piu' sotto pressione nelle notizie: {stretto[0]} z {fmt_z(stretto[1]['z'])}"
                                         + (f"; calo dei transiti piu' forte: {calo[0]} z {fmt_z(-calo[1])}" if calo[0] else "")),
        "Aviazione war risk": (mx(za.get("aviazione"), g.get("z_estremi")),
                               f"incidenti aerei in contesto bellico z {fmt_z(za.get('aviazione'))}; "
                               f"eventi estremi z {fmt_z(g.get('z_estremi'))}"),
        "Violenza politica e terrorismo": (mx(za.get("terrorismo"), zc.get("contenuto")),
                                           f"terrorismo e rapimenti z {fmt_z(za.get('terrorismo'))}; "
                                           f"canale attacchi z {fmt_z(zc.get('contenuto'))}"),
        "Rischio politico e credito commerciale": (mx(za.get("politico"), zc.get("commercio")),
                                                   f"sanzioni, confische, nazionalizzazioni z {fmt_z(za.get('politico'))}; "
                                                   f"canale commercio z {fmt_z(zc.get('commercio'))}"),
        "Energia (onshore e offshore)": (zc.get("energia", float("nan")), f"canale energia z {fmt_z(zc.get('energia'))}"),
        "Cyber": (za.get("cyber", float("nan")), f"attacchi informatici z {fmt_z(za.get('cyber'))}"),
        "Investimenti e solvibilita'": (comp.get("valore", float("nan")),
                                        f"indice composito {fmt_z(comp.get('valore'))}"),
    }
    linee = []
    for nome, (z, perche) in guida.items():
        liv = "n.d." if z is None or math.isnan(z) else ("alto" if z > 2 else "attenzione" if z > 1 else "normale")
        linee.append(dict(linea=nome, z=z, livello=liv, indicatore=perche, cosa_controllare=LINEE_ASSIC[nome]))
    return dict(linee=linee, regioni_sopra_2=reg_alte, accumulo=len(reg_alte) >= 2,
                panieri={k: v for k, v in pan.items() if k in ("Riassicuratori", "Assicuratori Europa",
                                                              "Specialisti Lloyd's", "Assicuratori USA")})


def fmt_z(v) -> str:
    return "n.d." if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:+.1f}"


def conferma(canale: str, q: list[dict], z_soglia: float) -> list[str]:
    by = {x["simbolo"]: x for x in q}
    ok = []
    for sym, segno in ATTESI[canale].items():
        x = by.get(sym)
        if x and x.get("aperto", True) and not math.isnan(x["z_15m"]) and segno * x["z_15m"] > z_soglia:
            ok.append(f"{x['nome']} {x['var_15m']:+.2f}% in 15 min (z {x['z_15m']:+.1f})")
    return ok


def anomalie(q: list[dict], z_soglia: float) -> list[str]:
    return [f"{x['nome']} {x['var_15m']:+.2f}% in 15 min (z {x['z_15m']:+.1f})"
            for x in q if x["simbolo"] in PRINCIPALI and x.get("aperto", True)
            and not math.isnan(x["z_15m"]) and abs(x["z_15m"]) > z_soglia]


# --------------------------------------------------------------------------
# Indice composito (miglioramento 6): pesi dal backtest, se battono la media fuori campione
# --------------------------------------------------------------------------
PESI_JSON = Path(__file__).resolve().parent / "gdelt_live_dati" / "pesi_composito.json"


def fonti_lente() -> dict:
    """GPR atti (Caldara-Iacoviello) e volatilita' storica delle variazioni del VIX: si aggiornano ogni 6 ore."""
    out = {}
    try:
        from gdelt_live import fonti_esterne
        fx = fonti_esterne()
        if "GPRD_ACT" in fx:
            out["gpr_act"] = fx["GPRD_ACT"]
    except Exception as ex:  # noqa: BLE001
        out["errore_gpr"] = str(ex)
    try:
        j = json.loads(_get("https://query1.finance.yahoo.com/v8/finance/chart/%5EVIX?interval=1d&range=1y", 20))
        c = pd.Series(j["chart"]["result"][0]["indicators"]["quote"][0]["close"], dtype=float).dropna()
        out["sd_vix_giorno"] = float(c.pct_change().std() * 100)
    except Exception as ex:  # noqa: BLE001
        out["errore_vix"] = str(ex)
    return out


def composito(g: dict, q: list[dict], lente: dict) -> dict:
    z = {"gdelt": g["indice"]}
    if "gpr_act" in lente:
        z["gpr_act"] = lente["gpr_act"]["z"]
    vix = next((x for x in q if x["simbolo"] == "^VIX"), None)
    if vix and lente.get("sd_vix_giorno"):
        z["vix"] = vix["var_giorno"] / lente["sd_vix_giorno"]
    fonte, pesi = "pesi uguali", {k: 1.0 for k in z}
    if PESI_JSON.exists():
        pj = json.loads(PESI_JSON.read_text())
        if pj.get("R2_fuori_campione", -1) > 0:
            pesi, fonte = {k: pj["pesi"].get(k, 0.0) for k in z}, "pesi stimati nel backtest"
        else:
            fonte = "pesi uguali (il backtest non batte la media fuori campione)"
    tot = sum(abs(v) for v in pesi.values()) or 1
    valore = sum(pesi[k] * z[k] for k in z) / tot
    return dict(valore=float(valore), z=z, pesi=pesi, fonte=fonte)


# --------------------------------------------------------------------------
# Stato, cruscotto, registro
# --------------------------------------------------------------------------
def classifica(g: dict, q: list[dict], soglia: float, z_mkt: float) -> tuple[str, list[str], list[str]]:
    # una de-escalation molto sopra la norma (z > soglia) segnala che la notizia e' una tregua, non uno shock
    notizia = g["indice"] > soglia and g["affidabile"] and not (g.get("z_deesc", float("nan")) > soglia)
    conf = conferma(g["canale"], q, z_mkt)
    anom = anomalie(q, z_mkt + 1)
    if notizia and conf:
        return "CONFERMATA", conf, anom
    if notizia:
        return "NOTIZIA", conf, anom
    if anom:
        return "MERCATO SENZA NOTIZIA", conf, anom
    return "NORMALE", conf, anom


# --------------------------------------------------------------------------
# Lettura semplice: semaforo e frasi in italiano corrente (piattaforma e cruscotto)
# --------------------------------------------------------------------------
VERDE, GIALLO, ROSSO, GRIGIO = "#0d7680", "#c98a00", "#990f3d", "#8a8580"
SEMAFORO_STATO = {"NORMALE": VERDE, "NOTIZIA": GIALLO, "MERCATO SENZA NOTIZIA": GIALLO, "CONFERMATA": ROSSO}
SPIEGA_STATO = {
    "NORMALE": "Nessuna tensione geopolitica fuori dall'ordinario nell'ultima ora.",
    "NOTIZIA": "Le notizie geopolitiche sono molto sopra la norma, ma i mercati non lo confermano ancora.",
    "CONFERMATA": "Le notizie geopolitiche sono molto sopra la norma e i mercati si muovono nella direzione attesa.",
    "MERCATO SENZA NOTIZIA": "Un mercato importante si muove in modo anomalo senza notizie geopolitiche che lo spieghino.",
}


def livello(z) -> tuple[str, str, str]:
    """z rispetto alla norma -> (parole, colore, pallino). Soglie: 1 e 2 deviazioni standard."""
    try:
        z = float(z)
    except (TypeError, ValueError):
        return "dato mancante", GRIGIO, "⚪"
    if math.isnan(z):
        return "dato mancante", GRIGIO, "⚪"
    if z < 1:
        return "nella norma", VERDE, "🟢"
    if z < 2:
        return "sopra la norma", GIALLO, "🟡"
    return "molto sopra la norma", ROSSO, "🔴"


def _pct(v: float, punti: bool = False) -> str:
    return (f"{v:+.2f} punti" if punti else f"{v:+.1f}%").replace(".", ",")


def in_breve(S: dict) -> dict:
    """Riassunto in parole semplici dello stato attuale: titolo, colore, frase e punti elenco."""
    g, stato = S.get("gdelt", {}), S.get("stato", "NORMALE")
    punti = []
    reg = S.get("regime", {}) or {}
    if reg.get("regime") == "CRISI PERSISTENTE":
        punti.append(f"🔴 Tensione persistente: la pressione delle notizie e' alta da {reg.get('ore_sopra', 0):.0f} ore, "
                     "non e' un picco isolato.")
    te = sorted(((k, v.get("z")) for k, v in g.get("teatri", {}).items()),
                key=lambda kv: -(kv[1] if isinstance(kv[1], (int, float)) and not math.isnan(kv[1]) else -99))
    if te:
        sopra = [(k, z) for k, z in te if livello(z)[0] != "nella norma" and livello(z)[0] != "dato mancante"]
        if sopra:
            punti.append("Teatri di crisi: " + "; ".join(f"{livello(z)[2]} {k} {livello(z)[0]}" for k, z in sopra[:3]) + ".")
        else:
            punti.append("🟢 Teatri di crisi: tutti nella norma nell'ultima ora.")
    cor = (S.get("corridoi") or {}).get("stretti", {})
    cali = sorted(((k, v) for k, v in cor.items() if isinstance(v.get("variazione_pct"), (int, float))
                   and not math.isnan(v["variazione_pct"]) and v["variazione_pct"] <= -30), key=lambda kv: kv[1]["variazione_pct"])
    for k, v in cali[:2]:
        punti.append(f"🔴 {k}: passano {v.get('transiti_7g', 0):.0f} navi al giorno contro {v.get('media_3_anni', 0):.0f} di media "
                     f"({_pct(v['variazione_pct'])}).")
    by = {x["simbolo"]: x for x in S.get("mercati", [])}
    nomi = {"^STOXX50E": "Euro Stoxx 50", "^GSPC": "S&P 500", "BZ=F": "petrolio Brent", "TTF=F": "gas europeo", "GC=F": "oro",
            "^VIX": "volatilita' (VIX)"}
    mk = [f"{n} {_pct(by[s_]['var_giorno'])}" for s_, n in nomi.items() if s_ in by
          and isinstance(by[s_].get("var_giorno"), (int, float)) and not math.isnan(by[s_]["var_giorno"])]
    if mk:
        punti.append("Mercati, ultima seduta: " + ", ".join(mk) + ".")
    dich = (S.get("dichiarazioni") or {}).get("rilevanti_24h") or []
    for d in [d for d in dich if d.get("rilevanza") == "alta"][:2]:
        punti.append(f"📢 {d['ente']}: {str(d['titolo'])[:110]} (tono {d['tono']}).")
    alte = [r["linea"] for r in (S.get("assicurazioni") or {}).get("linee", []) if r.get("livello") == "alto"]
    att = [r["linea"] for r in (S.get("assicurazioni") or {}).get("linee", []) if r.get("livello") == "attenzione"]
    punti.append(("🔴 Assicurazioni, livello alto: " + ", ".join(alte) + ".") if alte else
                 ("🟡 Assicurazioni da tenere d'occhio: " + ", ".join(att) + ".") if att else
                 "🟢 Assicurazioni: tutte le linee nella norma.")
    return dict(titolo={"NORMALE": "Situazione normale", "NOTIZIA": "Notizie in aumento", "CONFERMATA": "Allerta confermata",
                        "MERCATO SENZA NOTIZIA": "Mercato in movimento"}.get(stato, stato),
                colore=SEMAFORO_STATO.get(stato, GRIGIO), frase=SPIEGA_STATO.get(stato, ""), punti=punti)


def html_in_breve(B: dict, ora: str = "") -> str:
    e = lambda x: html.escape(str(x))  # noqa: E731
    return (f"<div style='border-left:8px solid {B['colore']};background:#fff;padding:14px 18px;border-radius:10px;"
            f"box-shadow:0 1px 4px #0001;margin:0 0 12px 0'><div style='font-size:13px;color:#5b524e'>Oggi in breve{e(ora)}</div>"
            f"<div style='font-size:26px;font-weight:800;color:{B['colore']}'>{e(B['titolo'])}</div>"
            f"<div style='font-size:16px;margin:4px 0 8px 0'>{e(B['frase'])}</div><ul style='margin:0;padding-left:20px;"
            f"font-size:15px;line-height:1.5'>" + "".join(f"<li>{e(p)}</li>" for p in B["punti"]) + "</ul></div>")


def cruscotto(g: dict, q: list[dict], stato: str, conf: list[str], anom: list[str], soglia: float, refresh: int,
              comp: dict, ass: dict | None = None, pan: dict | None = None) -> None:
    ass, pan = ass or {"linee": []}, pan or {}
    e = lambda x: html.escape(str(x))  # noqa: E731
    col = SEMAFORO_STATO.get(stato, GRIGIO)
    es = ESITI_TESI[g["canale"]]
    righe_m = "".join(
        f"<tr><td style='text-align:left'>{e(x['nome'])}</td><td>{x['prezzo']:,.2f}</td>"
        f"<td style='color:{'#990f3d' if x['var_giorno'] < 0 else '#0d7680'}'>{x['var_giorno']:+.2f}{'' if x['simbolo'] == '^TNX' else '%'}</td>"
        f"<td>{x['var_15m']:+.2f}%</td><td><b>{x['z_15m']:+.1f}</b></td><td>{e(x['ora'][11:16])}</td></tr>"
        for x in q if x["simbolo"] in PRINCIPALI)
    col_liv = {"alto": "#990f3d", "attenzione": "#c2410c", "normale": "#0d7680"}
    righe_a = "".join(f"<tr><td style='text-align:left'>{e(r['linea'])}</td><td style='color:{col_liv.get(r['livello'], '#555')}'>"
                      f"<b>{e(r['livello'])}</b></td><td style='text-align:left;white-space:normal'><small>{e(r['indicatore'])}"
                      f"</small></td></tr>" for r in ass["linee"])
    righe_p = "".join(f"<tr><td style='text-align:left'>{e(k)}</td><td>{v['var_giorno']:+.2f}%</td>"
                      f"<td>{v['relativo_giorno']:+.2f}</td></tr>" for k, v in pan.items())
    zc = "".join(f"<tr><td style='text-align:left'>{e(k)}</td><td>{'n.d.' if math.isnan(v) else f'{v:+.2f}'}</td></tr>"
                 for k, v in sorted(g["z_canali"].items(), key=lambda t: -(t[1] if not math.isnan(t[1]) else -99)))
    fz = lambda v: "n.d." if math.isnan(v) else f"{v:+.2f}"  # noqa: E731
    zr = "".join(f"<tr><td style='text-align:left'>{e(k)}</td><td>{fz(v)}</td></tr>"
                 for k, v in sorted(g["z_regioni"].items(), key=lambda t: -(t[1] if not math.isnan(t[1]) else -99)))
    by = {x["simbolo"]: x for x in q}
    spread = (f"{by['BZ=F']['prezzo'] - by['CL=F']['prezzo']:.2f} USD" if "BZ=F" in by and "CL=F" in by else "n.d.")
    zcomp = ", ".join(f"{e(k)} z {v:+.2f} (peso {comp['pesi'][k]:+.2f})" for k, v in comp["z"].items())
    news = "".join(f"<li><b>{e(k)}</b>: " + ", ".join(f'<a href="{e(u)}" target="_blank">{e(u[:80])}</a>' for u in v[:2]) + "</li>"
                   for k, v in g["esempi"].items() if v)
    pts = g["storia"]
    W, H = 640, 160
    if len(pts) > 1:
        ys = [p[1] for p in pts]
        lo, hi = min(min(ys), -1), max(max(ys), soglia + 0.5)
        sx = lambda i: 10 + i * (W - 20) / (len(pts) - 1)  # noqa: E731
        sy = lambda v: H - 10 - (v - lo) * (H - 20) / (hi - lo)  # noqa: E731
        poly = " ".join(f"{sx(i):.1f},{sy(v):.1f}" for i, v in enumerate(ys))
        svg = (f"<svg viewBox='0 0 {W} {H}' width='100%'><line x1='0' x2='{W}' y1='{sy(soglia):.1f}' y2='{sy(soglia):.1f}' "
               f"stroke='#990f3d' stroke-dasharray='4 4'/><polyline fill='none' stroke='#0d7680' stroke-width='2' points='{poly}'/></svg>")
    else:
        svg = ""
    t_slot = datetime.strptime(g["ts"], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).astimezone()
    try:
        prec = json.loads((DIR / "stato.json").read_text()) if (DIR / "stato.json").exists() else {}
    except ValueError:
        prec = {}
    breve = html_in_breve(in_breve(dict(stato=stato, gdelt=g, mercati=q, assicurazioni=ass, regime=prec.get("regime"),
                                         corridoi=prec.get("corridoi"), dichiarazioni=prec.get("dichiarazioni"))))
    page = f"""<!DOCTYPE html><html lang="it"><head><meta charset="utf-8"><meta http-equiv="refresh" content="{refresh}">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(stato)} · rischio geopolitico live</title>
<style>body{{font:15px/1.45 -apple-system,Helvetica,sans-serif;margin:0;background:#fff8f5;color:#1a1817}}
header{{background:{col};color:#fff;padding:18px 24px}}h1{{margin:0;font-size:28px}}main{{padding:16px 24px;display:grid;
grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr));gap:24px}}table{{border-collapse:collapse;width:100%}}
td,th{{padding:4px 8px;border-bottom:1px solid #e8c4b9;text-align:right;white-space:nowrap}}h3{{margin:6px 0}}
.box{{background:#ffe3dc;padding:10px 14px;border-radius:8px}}small{{color:#5b524e}}a{{color:#0d7680}}</style></head><body>
<header><h1>{e(stato)}</h1>Notizie fino alle {t_slot:%H:%M} · aggiornato {datetime.now():%H:%M:%S}</header>
<div style="padding:16px 24px 0 24px;max-width:900px">{breve}</div>
<details style="padding:0 24px"><summary style="cursor:pointer;font-weight:600">Dettagli tecnici (indici, z, tabelle)</summary>
<p><small>Indice GDELT ultima ora <b>{g['indice']:+.2f}</b> (soglia {soglia:g}) · canale piu' sopra la norma: <b>{e(g['canale'])}</b>.
z = di quante deviazioni standard il dato e' sopra la sua norma: sotto 1 normale, 1-2 sopra la norma, oltre 2 molto sopra.</small></p><main>
<section><h3>Mercati (Yahoo, ritardo ~15 min)</h3><table><tr><th style='text-align:left'>mercato</th><th>prezzo</th>
<th>oggi</th><th>15 min</th><th>z 15 min</th><th>ora UTC</th></tr>{righe_m}</table>
<p><small>z 15 min: movimento degli ultimi 15 minuti rispetto ai 5 giorni precedenti. Oltre ±3 e' anomalo.</small></p>
<p><small>Spread Brent-WTI: {spread}. Se si allarga mentre salgono le petroliere, e' un segnale di stress sulle rotte (Hormuz, Mar Rosso).</small></p>
<h3>Lato assicurativo</h3><table><tr><th style='text-align:left'>linea</th><th>livello</th>
<th style='text-align:left'>indicatore</th></tr>{righe_a}</table>
<p><small>{'<b>Accumulo: piu&#39; regioni sopra la norma insieme (' + e(', '.join(ass.get('regioni_sopra_2', []))) + ').</b> ' if ass.get('accumulo') else ''}
Regole di lavoro trasparenti, non un modello attuariale.</small></p>
<h3>Panieri</h3><table><tr><th style='text-align:left'>paniere</th><th>oggi</th><th>vs mercato (punti)</th></tr>{righe_p}</table>
<h3>Conferma del canale</h3><p>{e('; '.join(conf)) if conf else 'Nessun movimento coerente con il canale.'}</p>
<h3>Movimenti anomali</h3><p>{e('; '.join(anom)) if anom else 'Nessuno.'}</p></section>
<section><h3>Indice di sorpresa, ultime 24 ore</h3>{svg}
<p>Notizie geopolitiche nell'ultima ora: {g['notizie_geo']} su {g['notizie_tot']} (z {g['z_quota']:+.2f}), tono z {g['z_tono']:+.2f}.
Eventi estremi (Goldstein &le; -7) z {fz(g['z_estremi'])}. De-escalation (tregue, negoziati) z {fz(g['z_deesc'])}.
<b>Pressione 24 ore</b> (media dell'indice): {fz(g['pressione'])}. Baseline: {g['n_ore_base']} ore precedenti.
{'' if g['affidabile'] else '<b>Volume basso: ora poco affidabile.</b>'}</p>
<div class="box"><b>Se l'allerta si conferma, la tesi dice ({e(g['canale'])}):</b> {e(es['evidenza'])}<br>
<b>Portafoglio:</b> {e(es['portafoglio'])}<br><b>IPO:</b> {e(es['ipo'])}<br><b>Assicurazioni:</b> {e(es['assicurazioni'])}</div>
<h3>Indice composito: {comp['valore']:+.2f}</h3><p><small>{zcomp}. {e(comp['fonte'])}.</small></p>
<h3>Canali (z rispetto alla norma, temi GKG)</h3><table>{zc}</table>
<h3>Regioni (z rispetto alla norma)</h3><table>{zr}</table>
<h3>Notizie dell'ultima ora per canale</h3><ul>{news}</ul><p>Paesi (FIPS): {e(', '.join(f'{k} {v}' for k, v in g['paesi'].items()))}</p>
<p><small>Regole di lavoro da medie in campione, non testate fuori campione. Non e' consulenza finanziaria.</small></p></section>
</main></details></body></html>"""
    (DIR / "cruscotto.html").write_text(page, encoding="utf-8")
    (DIR / "stato.json").write_text(json.dumps(dict(stato=stato, gdelt={k: v for k, v in g.items() if k != "storia"},
                                                    mercati=q, conferma=conf, anomalie=anom, composito=comp,
                                                    assicurazioni=ass, panieri=pan),
                                               default=str, indent=1))


def salva_storia(g: dict, comp: dict, stato: str, q: list[dict], giorni: int = 30, giorni_mercati: int = 14,
                 pan: dict | None = None, pres: dict | None = None) -> None:
    """Storico per la piattaforma: una riga per ciclo con indice e componenti; le quotazioni al massimo ogni
    14 minuti (in locale il ciclo e' di un minuto e il file diventerebbe enorme)."""
    ora = datetime.now(timezone.utc).isoformat(timespec="minutes")
    riga = dict(ora=ora, slot=g["ts"], stato=stato, indice=g["indice"], pressione=g["pressione"], composito=comp["valore"],
                z_quota=g["z_quota"], z_tono=g["z_tono"], z_estremi=g["z_estremi"], z_deesc=g["z_deesc"],
                canale=g["canale"], notizie_geo=g["notizie_geo"], notizie_tot=g["notizie_tot"],
                **{f"canale_{k}": v for k, v in g["z_canali"].items()},
                **{f"regione_{k}": v for k, v in g["z_regioni"].items()},
                **{f"stretto_{k}": v["z"] for k, v in g["stretti"].items()},
                **{f"assic_{k}": v for k, v in g.get("z_assic", {}).items()},
                **{f"teatro_{k}": v["z"] for k, v in g.get("teatri", {}).items()},
                **{f"pressione_{k}": v for k, v in (pres or {}).items() if k in ("p7", "p30", "composta")},
                **{f"paniere_{k}": v["var_giorno"] for k, v in (pan or {}).items()})
    adesso = datetime.now(timezone.utc)
    lim = (adesso - timedelta(days=giorni)).isoformat(timespec="minutes")
    lim_m = (adesso - timedelta(days=giorni_mercati)).isoformat(timespec="minutes")
    lavori = [(STORIA_CSV, [riga], lim)]
    vecchio_m = pd.read_csv(MERCATI_CSV) if MERCATI_CSV.exists() else pd.DataFrame()
    ultima_m = vecchio_m["ora"].max() if not vecchio_m.empty else ""
    if not ultima_m or ultima_m <= (adesso - timedelta(minutes=14)).isoformat(timespec="minutes"):
        lavori.append((MERCATI_CSV, [dict(ora=ora, **{k: x[k] for k in ("simbolo", "prezzo", "var_giorno", "var_15m", "z_15m")})
                                     for x in q], lim_m))
    for path, nuove, limite in lavori:
        df = pd.concat([pd.read_csv(path) if path.exists() else pd.DataFrame(), pd.DataFrame(nuove)], ignore_index=True)
        df[df["ora"] >= limite].round(4).to_csv(path, index=False)


# --------------------------------------------------------------------------
# Pressione su piu' orizzonti e cambio di regime
# --------------------------------------------------------------------------
def pressioni(g: dict) -> dict:
    """Pressione a 24 ore, 7 e 30 giorni e pressione composta 0,5*24h + 0,3*7g + 0,2*30g (formula di
    ipalumbo73/hormuz-index). 7 e 30 giorni sono medie dell'indice salvato a ogni ciclo: finche' lo storico e' piu'
    corto si usa quello che c'e' (da 1 giorno per i 7 giorni, da 7 per i 30) e lo si dichiara."""
    out = dict(p24=g["pressione"], p7=float("nan"), p30=float("nan"), giorni_storia=0.0)
    if STORIA_CSV.exists():
        h = pd.read_csv(STORIA_CSV, usecols=["ora", "indice"])
        h["ora"] = pd.to_datetime(h["ora"], utc=True)
        h = h.dropna()
        if len(h):
            ora = h["ora"].max()
            out["giorni_storia"] = float((ora - h["ora"].min()).total_seconds() / 86400)
            # una media a 7 giorni su poche ore direbbe solo cosa e' successo oggi: si calcola da 1 giorno di storico
            # (7 giorni da 1, 30 giorni da 7)
            if out["giorni_storia"] >= 1:
                out["p7"] = float(h.loc[h["ora"] > ora - pd.Timedelta(days=7), "indice"].mean())
            if out["giorni_storia"] >= 7:
                out["p30"] = float(h.loc[h["ora"] > ora - pd.Timedelta(days=30), "indice"].mean())
    pesi = {"p24": 0.5, "p7": 0.3, "p30": 0.2}
    val = {k: out[k] for k in pesi if not math.isnan(out[k])}
    out["composta"] = sum(pesi[k] * v for k, v in val.items()) / sum(pesi[k] for k in val) if val else float("nan")
    return out


def regime(prec: str | None, ore: float = 6, entra: float = 1.0, esce: float = 0.5) -> dict:
    """CRISI PERSISTENTE quando la pressione a 24 ore resta sopra `entra` per almeno `ore` ore; si esce quando scende
    sotto `esce` (isteresi, per non oscillare). Idea delle allerte di cambio di regime di
    SecondOrderEdge/Iran_Conflict_Dashboard."""
    out = dict(regime=prec or "NORMALE", ore_sopra=0.0)
    if not STORIA_CSV.exists():
        return out
    h = pd.read_csv(STORIA_CSV, usecols=["ora", "pressione"]).dropna()
    if h.empty:
        return out
    h["ora"] = pd.to_datetime(h["ora"], utc=True)
    h = h.sort_values("ora")
    sotto = h[h["pressione"] <= entra]
    inizio = sotto["ora"].max() if len(sotto) else h["ora"].min()
    out["ore_sopra"] = float((h["ora"].max() - inizio).total_seconds() / 3600) if h["pressione"].iloc[-1] > entra else 0.0
    ultima = float(h["pressione"].iloc[-1])
    if out["ore_sopra"] >= ore:
        out["regime"] = "CRISI PERSISTENTE"
    elif out["regime"] == "CRISI PERSISTENTE" and ultima >= esce:
        out["regime"] = "CRISI PERSISTENTE"
    else:
        out["regime"] = "NORMALE"
    return out


# --------------------------------------------------------------------------
# Qualita' dei dati (idea della pagina "data quality" di VanshGupta18/Forsyt, licenza MIT)
# --------------------------------------------------------------------------
def qualita(g: dict, q: list[dict], lente: dict, inizio_ciclo: datetime, modo: str) -> dict:
    adesso = datetime.now(timezone.utc)
    t_slot = datetime.strptime(str(g["ts"]), "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
    letti = {x["simbolo"] for x in q}
    gpr = lente.get("gpr_act", {})
    try:
        n_feed = len(pd.read_csv(FEED_CSV, usecols=["url"])) if FEED_CSV.exists() else 0
    except Exception:  # noqa: BLE001
        n_feed = 0
    return dict(
        ora_ciclo=adesso.isoformat(timespec="minutes"), durata_ciclo_s=round((datetime.now() - inizio_ciclo).total_seconds(), 1),
        versione=modo, gdelt_ultimo_slot=t_slot.isoformat(timespec="minutes"),
        gdelt_ritardo_min=round((adesso - t_slot).total_seconds() / 60, 1),
        slot_presenti=g.get("slot_presenti"), slot_attesi=g.get("slot_attesi"), ore_baseline=g.get("n_ore_base"),
        notizie_ultima_ora=g.get("notizie_tot"), volume_affidabile=g.get("affidabile"),
        mercati_letti=len(q), mercati_totali=len(MERCATI), mercati_aperti=sum(bool(x.get("aperto")) for x in q),
        mercati_mancanti=[MERCATI[s_] for s_ in MERCATI if s_ not in letti],
        gpr_ultimo_dato=gpr.get("data"), gpr_errore=lente.get("errore_gpr"),
        vix_storico=bool(lente.get("sd_vix_giorno")), vix_errore=lente.get("errore_vix"), notizie_nel_feed=n_feed)


# --------------------------------------------------------------------------
# Rapporto sintetico (SITREP, idea di nabylb/aegis-intelligence): ogni mattina su GitHub e Telegram
# --------------------------------------------------------------------------
def sitrep(stato: str, g: dict, q: list[dict], comp: dict, ass: dict, pan: dict, pres: dict, reg: dict) -> str:
    by = {x["simbolo"]: x for x in q}
    f = fmt_z
    righe = [f"Stato: {stato}. Regime: {reg['regime']}.",
             f"Sorpresa ultima ora {f(g['indice'])}; pressione 24h {f(pres['p24'])}, 7g {f(pres['p7'])}, 30g {f(pres['p30'])}, "
             f"composta {f(pres['composta'])}. Indice composito {f(comp.get('valore'))}."]
    zc = sorted(((k, v) for k, v in g["z_canali"].items() if not math.isnan(v)), key=lambda kv: -kv[1])[:3]
    righe.append("Canali piu' sopra la norma: " + ", ".join(f"{k} {f(v)}" for k, v in zc) + ".")
    te = sorted(((k, v["z"]) for k, v in g.get("teatri", {}).items() if not math.isnan(v["z"])), key=lambda kv: -kv[1])
    if te:
        righe.append("Teatri: " + ", ".join(f"{k} {f(v)}" for k, v in te) + ".")
    st_ = sorted(((k, v["z"]) for k, v in g["stretti"].items() if not math.isnan(v["z"])), key=lambda kv: -kv[1])[:3]
    if st_:
        righe.append("Stretti piu' sotto pressione: " + ", ".join(f"{k} {f(v)}" for k, v in st_) + ".")
    att = [f"{r['linea']} ({r['livello']})" for r in ass["linee"] if r["livello"] in ("alto", "attenzione")]
    righe.append("Assicurazioni: " + (", ".join(att) if att else "tutte le linee nella norma") + ".")
    mk = [f"{by[s_]['nome']} {by[s_]['var_giorno']:+.2f}{'' if s_ == '^TNX' else '%'}"
          for s_ in ("^STOXX50E", "^GSPC", "^VIX", "BZ=F", "TTF=F", "GC=F") if s_ in by]
    righe.append("Mercati (ultima seduta): " + ", ".join(mk) + ".")
    if pan:
        righe.append("Panieri vs mercato: " + ", ".join(f"{k} {v['relativo_giorno']:+.2f}" for k, v in pan.items()
                                                        if not math.isnan(v["relativo_giorno"])) + " punti.")
    if FEED_CSV.exists():
        fd = pd.read_csv(FEED_CSV)
        if "internazionale" in fd and fd["internazionale"].fillna(False).astype(bool).sum() >= 5:
            fd = fd[fd["internazionale"].fillna(False).astype(bool)]
        fd = fd.sort_values(["impatto", "fonti"], ascending=False).head(5)
        righe.append("Notizie piu' rilevanti nelle ultime 24 ore:")
        righe += [f"- {(r['titolo'] if isinstance(r['titolo'], str) and r['titolo'] else r['url'][:90])} "
                  f"(impatto {r['impatto']}) {r['url']}" for _, r in fd.iterrows()]
    return "\n".join(righe)


def invia_rapporto(titolo: str, testo: str) -> None:
    """Come avvisa(), ma senza notifica sul Mac (il rapporto e' lungo)."""
    avvisa_github(titolo, testo)
    tok, chat = os.environ.get("TELEGRAM_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if tok and chat:
        dati = urllib.parse.urlencode({"chat_id": chat, "text": f"{titolo}\n{testo}"[:4000],
                                       "disable_web_page_preview": "true"}).encode()
        try:
            urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/sendMessage", dati, timeout=20).read()
        except Exception as ex:  # noqa: BLE001
            print("Telegram non raggiungibile:", ex)


# --------------------------------------------------------------------------
# Risultati del ramo `storico` (previsioni, backtest, scenari), API dei segnali e pagina in inglese
# --------------------------------------------------------------------------
def leggi_storico(nome: str) -> dict | None:
    """In locale dal file; su GitHub Actions dal ramo `storico` dello stesso repository."""
    f = DIR / nome
    repo = os.environ.get("GITHUB_REPOSITORY")
    try:
        if repo:
            return json.loads(_get(f"https://raw.githubusercontent.com/{repo}/storico/gdelt_live_dati/realtime/{nome}", 30))
        return json.loads(f.read_text()) if f.exists() else None
    except Exception:  # noqa: BLE001
        return None


def _pulito(x):
    """NaN e infiniti diventano null: il JSON dell'API deve essere valido anche per i browser."""
    if isinstance(x, float):
        return None if math.isnan(x) or math.isinf(x) else round(x, 4)
    if isinstance(x, dict):
        return {str(k): _pulito(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_pulito(v) for v in x]
    if isinstance(x, (np.floating, np.integer)):
        return _pulito(float(x))
    if isinstance(x, np.bool_):
        return bool(x)
    return x


def scrivi_api(S: dict, prev: dict | None, docs: Path) -> None:
    """API statica e gratuita su GitHub Pages: docs/api/v1/segnali.json (stato attuale) e storia.json (7 giorni).
    GitHub Pages risponde con Access-Control-Allow-Origin: *, quindi si legge anche da altre pagine web."""
    g = S["gdelt"]
    pmap = {x["serie"]: x for x in (prev or {}).get("serie", [])}

    def p_(serie, oriz):
        v = pmap.get(serie, {}).get("orizzonti", {}).get(oriz, {})
        return dict(probabilita=v.get("probabilita"), banda_90=v.get("banda_90")) if "probabilita" in v else None
    feed = pd.read_csv(FEED_CSV) if FEED_CSV.exists() else pd.DataFrame()
    notizie = []
    if not feed.empty:
        f = feed[feed["internazionale"].fillna(True).astype(bool)] if "internazionale" in feed else feed
        f = f.assign(_t=f["testate"].fillna(1).clip(upper=3) if "testate" in f else 1)
        for _, r in f.sort_values(["_t", "impatto"], ascending=False).head(15).iterrows():
            notizie.append(dict(titolo=r.get("titolo"), url=r["url"], impatto=r["impatto"], testate=r.get("testate"),
                                luogo=r.get("luogo"), paese_fips=r.get("paese"),
                                canali="" if pd.isna(r.get("canali")) else str(r.get("canali")).strip(","),
                                teatri="" if pd.isna(r.get("teatri")) else str(r.get("teatri")).strip(",")))
    cor = S.get("corridoi", {})
    segnali = dict(
        versione="v1", generato=datetime.now(timezone.utc).isoformat(timespec="minutes"), slot_gdelt=g["ts"],
        stato=S["stato"], regime=S.get("regime", {}).get("regime"),
        indice=dict(sorpresa_1h=g["indice"], pressione_24h=S.get("pressioni", {}).get("p24"),
                    pressione_7g=S.get("pressioni", {}).get("p7"), pressione_30g=S.get("pressioni", {}).get("p30"),
                    composito=S.get("composito", {}).get("valore")),
        canale=g["canale"], canali_z=g["z_canali"], regioni_z=g["z_regioni"],
        teatri={k: dict(z=v["z"], notizie_ultima_ora=v["n"], prob_allerta_1g=p_(k, "1 giorno"), prob_allerta_7g=p_(k, "7 giorni"))
                for k, v in g.get("teatri", {}).items()},
        previsione_globale=dict(prob_allerta_1g=p_("Indice globale", "1 giorno"), prob_allerta_7g=p_("Indice globale", "7 giorni")),
        stretti={k: dict(z_notizie=v.get("z_notizie"), transiti_7g=v.get("transiti_7g"), variazione_transiti_pct=v.get("variazione_pct"),
                         z_transiti=v.get("z_transiti"), rischio=v.get("rischio")) for k, v in cor.get("stretti", {}).items()},
        rotte=cor.get("rotte"), transiti_ultimo_giorno=cor.get("ultimo_giorno"),
        assicurazioni=[dict(linea=r["linea"], livello=r["livello"], z=r["z"]) for r in S.get("assicurazioni", {}).get("linee", [])],
        mercati={x["simbolo"]: dict(nome=x["nome"], prezzo=x["prezzo"], var_giorno=x["var_giorno"], z_15m=x["z_15m"], aperto=x.get("aperto"))
                 for x in S.get("mercati", []) if x["simbolo"] in PRINCIPALI},
        panieri={k: dict(var_giorno=v["var_giorno"], vs_mercato=v["relativo_giorno"]) for k, v in S.get("panieri", {}).items()},
        notizie=notizie,
        dichiarazioni=S.get("dichiarazioni", {}).get("rilevanti_24h", []),
        avvertenze="Regole di lavoro trasparenti, non consulenza finanziaria. Probabilita' dall'indice giornaliero "
                   "GDELT 1.0, verificate fuori campione: vedi previsioni.json nel ramo storico.")
    api = docs / "api" / "v1"
    api.mkdir(parents=True, exist_ok=True)
    (api / "segnali.json").write_text(json.dumps(_pulito(segnali), ensure_ascii=False, indent=1))
    if STORIA_CSV.exists():
        h = pd.read_csv(STORIA_CSV)
        h = h[pd.to_datetime(h["ora"], utc=True) > datetime.now(timezone.utc) - timedelta(days=7)]
        cols = [c_ for c_ in ("ora", "stato", "indice", "pressione", "composito") if c_ in h]
        (api / "storia.json").write_text(json.dumps(_pulito(h[cols].to_dict("records"))))
    (docs / "api" / "index.html").write_text(API_HTML, encoding="utf-8")
    (docs / "en").mkdir(exist_ok=True)
    (docs / "en" / "index.html").write_text(EN_HTML, encoding="utf-8")


API_HTML = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Geopolitical risk signals API</title>
<meta name="viewport" content="width=device-width,initial-scale=1"><style>body{font:15px/1.5 -apple-system,Helvetica,sans-serif;
max-width:760px;margin:30px auto;padding:0 16px;color:#1a1817}code,pre{background:#f3ece8;padding:2px 5px;border-radius:4px}
pre{padding:10px;overflow:auto}</style></head><body>
<h1>Geopolitical risk signals API</h1>
<p>Free, static JSON updated about every 15 minutes by GitHub Actions. No key needed, CORS open.
Italian field names; values are z-scores unless stated.</p>
<ul><li><a href="v1/segnali.json"><code>v1/segnali.json</code></a>: current state, surprise and pressure indices, channels,
theaters with alert probabilities (1 and 7 days, 90% band), straits with news z and real ship transits (IMF PortWatch),
trade routes, insurance lines, main markets, baskets, top news.</li>
<li><a href="v1/storia.json"><code>v1/storia.json</code></a>: last 7 days of the index (one row per cycle).</li></ul>
<pre>fetch("v1/segnali.json").then(r =&gt; r.json()).then(s =&gt; console.log(s.stato, s.indice.pressione_24h))</pre>
<p>Glossary: <b>stato</b> state (NORMALE, NOTIZIA, CONFERMATA, MERCATO SENZA NOTIZIA); <b>sorpresa_1h</b> last-hour surprise;
<b>pressione</b> pressure (mean index over 24h / 7d / 30d); <b>teatri</b> crisis theaters; <b>stretti</b> straits;
<b>rotte</b> trade routes; <b>assicurazioni</b> insurance lines (livello: normale, attenzione, alto); <b>mercati</b> markets;
<b>panieri</b> equal-weight baskets vs reference index.</p>
<p>Limits: working rules, not financial advice or an actuarial model. Market prices from Yahoo Finance (unofficial, ~15 min
delay). Forecasts come from the daily GDELT 1.0 index and are validated out of sample (see the <code>storico</code> branch).
English dashboard: <a href="../en/">../en/</a>.</p></body></html>"""

EN_HTML = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Geopolitical risk monitor</title>
<meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="300">
<style>body{font:15px/1.45 -apple-system,Helvetica,sans-serif;margin:0;background:#fff8f5;color:#1a1817}
header{padding:16px 22px;color:#fff;background:#0d7680}h1{margin:0;font-size:26px}main{padding:14px 22px;display:grid;
grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr));gap:22px}table{border-collapse:collapse;width:100%}
td,th{padding:4px 8px;border-bottom:1px solid #e8c4b9;text-align:right}td:first-child,th:first-child{text-align:left}
small{color:#5b524e}a{color:#0d7680}</style></head><body><header id="h"><h1>Loading...</h1></header><main id="m"></main>
<script>
const COL={"NORMALE":"#0d7680","NOTIZIA":"#c2410c","CONFERMATA":"#990f3d","MERCATO SENZA NOTIZIA":"#7c3aed"};
const ST={"NORMALE":"NORMAL","NOTIZIA":"NEWS SHOCK","CONFERMATA":"CONFIRMED BY MARKETS","MERCATO SENZA NOTIZIA":"MARKET MOVE WITHOUT NEWS"};
const LV={"normale":"normal","attenzione":"watch","alto":"high","n.d.":"n/a"};
const EN={"Medio Oriente e Golfo":"Middle East and Gulf","Penisola coreana":"Korean Peninsula","Mar Cinese Meridionale":"South China Sea","America Latina":"Latin America","Nord Africa e Sahel":"North Africa and Sahel","Balcani e Caucaso":"Balkans, Turkey and Caucasus","Resto del mondo":"Rest of the world","Russia-Ucraina":"Russia-Ukraine","Taiwan e Asia orientale":"Taiwan and East Asia",
"Mar Rosso e Corno d'Africa":"Red Sea and Horn of Africa","Stretti turchi":"Turkish Straits","Stretti danesi":"Danish Straits",
"Capo di Buona Speranza":"Cape of Good Hope","Marine war (scafi e carichi)":"Marine war (hull and cargo)","Aviazione war risk":"Aviation war risk",
"Violenza politica e terrorismo":"Political violence and terrorism","Rischio politico e credito commerciale":"Political risk and trade credit",
"Energia (onshore e offshore)":"Energy (onshore and offshore)","Investimenti e solvibilita'":"Investments and solvency",
"Mercati emergenti (EEM)":"Emerging markets (EEM)","Oro":"Gold","Rendimento Treasury 10a":"US 10y Treasury yield","Gas TTF":"TTF gas",
"Frontline (petroliere)":"Frontline (tankers)","DHT (petroliere)":"DHT (tankers)","Difesa USA (ITA)":"US defense (ITA)",
"energia":"energy","commercio":"trade","sistemico":"systemic","politico":"political","contenuto":"attacks"};
const t=x=>EN[x]||x;
const f=(v,d=2)=>v==null?"n/a":(v>0?"+":"")+v.toFixed(d), p=v=>v==null?"n/a":Math.round(v*100)+"%";
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
fetch("../api/v1/segnali.json").then(r=>r.json()).then(s=>{
 const h=document.getElementById("h"); h.style.background=COL[s.stato]||"#333";
 h.innerHTML=`<h1>${ST[s.stato]||s.stato}</h1>Last-hour surprise <b>${f(s.indice.sorpresa_1h)}</b> · 24h pressure <b>${f(s.indice.pressione_24h)}</b>
 · regime ${s.regime==="CRISI PERSISTENTE"?"<b>PERSISTENT CRISIS</b>":"normal"} · channel ${esc(t(s.canale))} · updated ${esc(s.generato)} UTC
 · <a style="color:#fff" href="../">Italian version</a> · <a style="color:#fff" href="../api/">API</a>`;
 const th=Object.entries(s.teatri).map(([k,v])=>`<tr><td>${esc(t(k))}</td><td>${f(v.z,1)}</td><td>${p(v.prob_allerta_1g?.probabilita)}</td><td>${p(v.prob_allerta_7g?.probabilita)}${v.prob_allerta_7g?.banda_90?` <small>(${p(v.prob_allerta_7g.banda_90[0])}-${p(v.prob_allerta_7g.banda_90[1])})</small>`:""}</td></tr>`).join("");
 const sr=Object.entries(s.stretti).map(([k,v])=>`<tr><td>${esc(t(k))}</td><td>${v.transiti_7g==null?"n/a":v.transiti_7g.toFixed(0)}</td><td>${v.variazione_transiti_pct==null?"n/a":f(v.variazione_transiti_pct,0)+"%"}</td><td>${f(v.z_notizie,1)}</td><td>${v.rischio==null?"n/a":v.rischio.toFixed(1)}</td></tr>`).join("");
 const ins=s.assicurazioni.map(r=>`<tr><td>${esc(t(r.linea))}</td><td>${LV[r.livello]||r.livello}</td><td>${f(r.z,1)}</td></tr>`).join("");
 const mk=Object.values(s.mercati).map(x=>`<tr><td>${esc(t(x.nome))}</td><td>${x.prezzo?.toFixed(2)}</td><td>${f(x.var_giorno)}</td><td>${f(x.z_15m,1)}</td></tr>`).join("");
 const nw=s.notizie.slice(0,10).map(n=>`<li><a href="${esc(n.url)}" target="_blank" rel="noopener">${esc(n.titolo||n.url)}</a> <small>impact ${n.impatto?.toFixed(1)}, ${n.testate??1} outlet(s)</small></li>`).join("");
 document.getElementById("m").innerHTML=`
 <section><h3>Crisis theaters</h3><table><tr><th>theater</th><th>news z</th><th>alert 1 day</th><th>alert 7 days</th></tr>${th}</table>
 <small>Alert probabilities from the daily GDELT index, validated out of sample; band = 90% bootstrap range.</small></section>
 <section><h3>Straits: news and real ship transits</h3><table><tr><th>strait</th><th>ships/day (7d)</th><th>vs 3 years</th><th>news z</th><th>risk</th></tr>${sr}</table>
 <small>Transits: IMF PortWatch up to ${esc(s.transiti_ultimo_giorno)}. Oil/LNG shares: EIA.</small></section>
 <section><h3>Insurance lines</h3><table><tr><th>line</th><th>level</th><th>z</th></tr>${ins}</table>
 <small>Transparent working rules, not an actuarial model.</small></section>
 <section><h3>Main markets (Yahoo, ~15 min delay)</h3><table><tr><th>market</th><th>price</th><th>day %</th><th>15-min z</th></tr>${mk}</table></section>
 <section><h3>Top international news, last 24 hours</h3><ul>${nw}</ul></section>`;
}).catch(e=>{document.getElementById("h").innerHTML="<h1>Data not available yet</h1>"});
</script></body></html>"""


DICH_CSV = DIR / "dichiarazioni.csv"


def aggiorna_dichiarazioni() -> dict:
    """Dichiarazioni di banche centrali, Tesoro/OFAC, Consiglio UE e OPEC (dichiarazioni.py): aggiorna il file,
    calcola il movimento dei mercati collegati, avvisa per le decisioni (tassi, riunioni OPEC) e restituisce il
    riassunto per stato.json, l'API e il rapporto."""
    import dichiarazioni as DC
    try:
        tutte, nuove, fonti = DC.aggiorna(DICH_CSV, TEATRI)
    except Exception as ex:  # noqa: BLE001
        print("Dichiarazioni non lette:", ex)
        return dict(errore=str(ex)[:200])
    if not tutte.empty and MERCATI_CSV.exists():
        try:
            tutte = DC.reazioni(tutte, pd.read_csv(MERCATI_CSV), MERCATI)
            tutte.to_csv(DICH_CSV, index=False)
        except Exception as ex:  # noqa: BLE001
            print("Reazioni alle dichiarazioni non calcolate:", ex)
    (DIR / "dichiarazioni_fonti.json").write_text(json.dumps(fonti, indent=1))
    # decisioni (tassi, riunioni OPEC): avviso completo (issue GitHub e Telegram); le altre rilevanti solo su Telegram
    for r in [r for r in nuove if r["decisione"]][:3]:
        avvisa(f"Dichiarazione: {r['ente']}", DC.testo_avviso(r, MERCATI))
    altre = [r for r in nuove if not r["decisione"] and r["ambito"] != "aziende"][:5]  # i CEO solo nella piattaforma
    if altre:
        telegram("Dichiarazioni rilevanti\n" + "\n\n".join(DC.testo_avviso(r, MERCATI) for r in altre))
    lim = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="minutes")
    d24 = tutte[tutte["pubblicato"] >= lim] if not tutte.empty else tutte
    ril = d24[d24["rilevanza"].isin(["alta", "media"])].sort_values(["rilevanza", "pubblicato"], ascending=[True, False]) \
        if not d24.empty else d24
    campi = [c_ for c_ in ("pubblicato", "ente", "ambito", "titolo", "link", "tono", "rilevanza", "teatri", "mercati",
                           "dopo_1_ora") if c_ in ril]
    return dict(fonti_lette=sum(v["errore"] is None for v in fonti.values()), fonti_totali=len(fonti),
                fonti_non_lette=[v["ente"] + " (" + k + ")" for k, v in fonti.items() if v["errore"]],
                ultime_24h=int(len(d24)), rilevanti_24h=ril.head(10)[campi].fillna("").to_dict("records"))


ALLERTE_TEATRI_CSV = DIR / "allerte_teatri.csv"


def leggi_storico_csv(nome: str) -> pd.DataFrame:
    """CSV del ramo `storico` (su GitHub Actions) o file locale."""
    repo = os.environ.get("GITHUB_REPOSITORY")
    try:
        if repo:
            return pd.read_csv(io.BytesIO(_get(f"https://raw.githubusercontent.com/{repo}/storico/gdelt_live_dati/realtime/{nome}", 30)))
        f = DIR / nome
        return pd.read_csv(f) if f.exists() else pd.DataFrame()
    except Exception:  # noqa: BLE001
        return pd.DataFrame()


def allerte_teatri(g: dict) -> list[str]:
    """Allerte per singolo teatro (avvisi.py): parte pubblica nell'issue GitHub e su Telegram, parte personale
    (portafoglio e regole dai segreti PORTAFOGLIO e REGOLE) solo su Telegram."""
    import avvisi as AV
    teatri = AV.teatri_in_allerta(g, DIR / "avvisi_teatri.json", RESTO)
    if not teatri:
        return []
    import portafoglio as P
    feed = pd.read_csv(FEED_CSV) if FEED_CSV.exists() else pd.DataFrame()
    ind, A = leggi_storico_csv("storico_indice.csv"), leggi_storico_csv("backtest_allerte_storiche.csv")
    cop, pf = {}, []
    if not ind.empty:
        for s_ in AV.COPERTURE:
            try:
                cop[s_] = P.analisi(s_, ind, A)
            except Exception as ex:  # noqa: BLE001
                print(f"Copertura {s_} non letta: {ex}")
        for v in P.leggi_righe(os.environ.get("PORTAFOGLIO", "")):
            try:
                r = P.risolvi(v)
                if r:
                    x = P.analisi(r["simbolo"], ind, A, r["serie"], dict(r["meta"], nome=v["nome"] or r["meta"].get("nome")))
                    x["temi"] = P.temi(f"{v['nome']} {r['meta'].get('nome', '')}")
                    pf.append(x)
            except Exception:  # noqa: BLE001  (niente nomi nei log: il repository e i suoi log sono pubblici)
                print("Un titolo del portafoglio non e' stato analizzato")
    regole = AV.leggi_regole(os.environ.get("REGOLE", ""))
    righe = []
    for k in teatri:
        info = g["teatri"][k]
        notizie = AV.notizie_teatro(feed, k)
        pub = AV.testo_pubblico(k, info, notizie, cop)
        avvisa_github(f"Allerta {k}", pub)
        priv = AV.testo_personale(k, pf, regole)
        telegram(pub + ("\n\n" + priv if priv else ""))
        righe.append(dict(ora=datetime.now(timezone.utc).isoformat(timespec="minutes"), teatro=k, z=round(info["z"], 2),
                          notizie=info["n"], principali=" | ".join(n_["titolo"][:120] for n_ in notizie),
                          link=" ".join(n_["url"] for n_ in notizie)))
        registra(f"ALLERTA {k}", g, [], [])
    vecchie = pd.read_csv(ALLERTE_TEATRI_CSV) if ALLERTE_TEATRI_CSV.exists() else pd.DataFrame()
    pd.concat([vecchie, pd.DataFrame(righe)], ignore_index=True).tail(500).to_csv(ALLERTE_TEATRI_CSV, index=False)
    return teatri


MISURE_ENC = DIR / "misure_portafoglio.enc"


def misure_portafoglio(voci: list[dict]) -> dict:
    """Esposizioni misurate sui dati e volatilita' dei mercati di riferimento, ricalcolate una volta al giorno.
    Si salvano CIFRATE (il ramo dei dati e' pubblico): la chiave deriva dal segreto PORTAFOGLIO, quindi se il
    portafoglio cambia la copia vecchia non si legge piu' e si ricalcola."""
    import base64
    import hashlib
    from cryptography.fernet import Fernet, InvalidToken
    import portafoglio as P
    norm = "\n".join(sorted(v["testo"] for v in voci))
    f = Fernet(base64.urlsafe_b64encode(hashlib.sha256(("monitor-misure:" + norm).encode()).digest()))
    oggi = datetime.now(timezone.utc).date().isoformat()
    if MISURE_ENC.exists():
        try:
            M = json.loads(f.decrypt(MISURE_ENC.read_bytes()))
            if M.get("creato") == oggi:
                return M
        except (InvalidToken, ValueError):
            pass
    M = P.misure(voci)
    M["creato"] = oggi
    MISURE_ENC.write_bytes(f.encrypt(json.dumps(M, default=float).encode()))
    print(f"Misure del portafoglio ricalcolate: {len(M['esposizioni'])} titoli, {len(M['vol'])} mercati")
    return M


def _misure_o_niente(voci: list[dict]) -> dict | None:
    try:
        return misure_portafoglio(voci)
    except Exception:  # noqa: BLE001  (il messaggio d'errore potrebbe contenere nomi di titoli)
        print("Misure del portafoglio non calcolate: si usano le soglie fisse")
        return None


def allerte_titoli(g: dict, stato: str, q: list[dict]) -> int:
    """Allerte per singolo titolo del portafoglio personale (segreto PORTAFOGLIO): solo su Telegram, mai nei file o nei
    log pubblici. Restituisce quante ne ha mandate."""
    testo_pf = os.environ.get("PORTAFOGLIO", "")
    if not testo_pf.strip():
        return 0
    import avvisi as AV
    import portafoglio as P
    voci = P.leggi_righe(testo_pf)
    feed = pd.read_csv(FEED_CSV) if FEED_CSV.exists() else pd.DataFrame()
    dich = pd.read_csv(DICH_CSV) if DICH_CSV.exists() else pd.DataFrame()
    val = AV.valuta_titoli(voci, dict(g, _stato=stato), q, feed, dich, _misure_o_niente(voci))
    da_avvisare = AV.titoli_da_avvisare(val, DIR / "avvisi_titoli.json")
    if not da_avvisare:
        return 0
    regole = AV.leggi_regole(os.environ.get("REGOLE", ""))
    ind, A = leggi_storico_csv("storico_indice.csv"), leggi_storico_csv("backtest_allerte_storiche.csv")
    storie, simili = {}, {}
    for t in da_avvisare[:8]:
        a = None
        try:
            v = next(x for x in voci if (x.get("nome") or x.get("ticker")) == t["nome"])
            r = P.risolvi(v)
            if r and not ind.empty:
                a = P.analisi(r["simbolo"], ind, A, r["serie"], r["meta"])
                storie[t["nome"]] = (AV.frase_storia(a, t["teatri"][0]) if t["teatri"] else None) or AV.frase_globale(a)
        except Exception:  # noqa: BLE001  (niente nomi nei log pubblici)
            print("Storia di un titolo non calcolata")
        simili[t["nome"]] = AV.frase_simile(t, a)
    if len(da_avvisare) <= 2:
        for t in da_avvisare:
            telegram(AV.testo_titolo(t, storie.get(t["nome"]), AV.regole_titolo(t, regole), simili.get(t["nome"])))
    else:  # piu' titoli insieme: un solo messaggio
        telegram(AV.testo_piu_titoli(da_avvisare[:8], storie, regole, simili))
    print(f"Allerte per titolo inviate su Telegram: {len(da_avvisare[:8])}")
    return len(da_avvisare[:8])


def controllo_mattino(g: dict, stato: str, q: list[dict]) -> str | None:
    """Messaggio personale del mattino, solo su Telegram: come stanno i suoi titoli e se il portafoglio scritto nei
    segreti e' aggiornato. Serve anche da segnale di vita: se un mattino non arriva, il monitor e' fermo.
    (Idea del messaggio di controllo ripresa da Zekevz/portfolio-tracker, solo come idea: quel progetto non ha licenza.)"""
    testo_pf = os.environ.get("PORTAFOGLIO", "")
    if not testo_pf.strip():
        return None
    import re as _re
    import avvisi as AV
    import portafoglio as P
    voci = P.leggi_righe(testo_pf)
    feed = pd.read_csv(FEED_CSV) if FEED_CSV.exists() else pd.DataFrame()
    dich = pd.read_csv(DICH_CSV) if DICH_CSV.exists() else pd.DataFrame()
    val = AV.valuta_titoli(voci, dict(g, _stato=stato), q, feed, dich, _misure_o_niente(voci))
    rossi = [t for t in val if t["livello"] == "alto"]
    gialli = [t for t in val if t["livello"] == "attenzione"]
    righe = [f"CONTROLLO DEL MATTINO, {datetime.now(timezone.utc):%d/%m/%Y}",
             f"I suoi {len(val)} titoli: {len(rossi)} a rischio alto, {len(gialli)} da tenere d'occhio, "
             f"{len(val) - len(rossi) - len(gialli)} senza segnali."]
    for t in rossi + gialli:
        righe.append(f"{'🔴' if t['livello'] == 'alto' else '🟡'} {t['nome']}: {t['motivi'][0] if t['motivi'] else ''}")
    if not rossi and not gialli:
        righe.append("Nessun evento di adesso sembra toccare i suoi titoli.")
    m = _re.search(r"aggiornato\s*:?\s*(\d{4}-\d{2}-\d{2})", testo_pf, _re.I)
    if not m:
        righe.append("Promemoria: aggiunga al segreto PORTAFOGLIO una riga '# aggiornato: AAAA-MM-GG', cosi' le ricordo "
                     "quando i valori diventano vecchi.")
    else:
        giorni = (datetime.now(timezone.utc).date() - datetime.strptime(m.group(1), "%Y-%m-%d").date()).days
        if giorni > 30:
            righe.append(f"Il portafoglio nei segreti e' aggiornato a {giorni} giorni fa: se ha comprato o venduto, "
                         "aggiorni il segreto PORTAFOGLIO (GitHub e Streamlit), altrimenti pesi e avvisi sono sbagliati.")
    righe.append("Questo messaggio arriva ogni mattina: se un giorno manca, il monitor si e' fermato.")
    return "\n".join(righe)


def sezione_dichiarazioni(dich: dict) -> str:
    r = dich.get("rilevanti_24h") or []
    if not r:
        return ""
    return "\nDichiarazioni rilevanti nelle ultime 24 ore:\n" + "\n".join(
        f"- {x['ente']}: {x['titolo'][:140]} (tono {x['tono']}" + (f"; dopo 1 ora: {x['dopo_1_ora']}" if x.get("dopo_1_ora") else "")
        + f") {x['link']}" for x in r[:6])


def registra(stato: str, g: dict, conf: list[str], anom: list[str]) -> None:
    riga = pd.DataFrame([dict(ora=datetime.now(timezone.utc).isoformat(timespec="seconds"), stato=stato, slot=g["ts"],
                              indice=round(g["indice"], 2), canale=g["canale"], conferma="; ".join(conf),
                              anomalie="; ".join(anom))])
    riga.to_csv(LOG_CSV, mode="a", header=not LOG_CSV.exists(), index=False)


# --------------------------------------------------------------------------
# Notifiche: Mac e/o Telegram (gratis: bot creato con @BotFather)
# --------------------------------------------------------------------------
def avvisa(titolo: str, testo: str) -> None:
    notifica(titolo, testo)  # notifica macOS (ignorata su altri sistemi)
    avvisa_github(titolo, testo)
    telegram(f"{titolo}\n{testo}")


def telegram(testo: str) -> None:
    tok, chat = os.environ.get("TELEGRAM_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if tok and chat:
        dati = urllib.parse.urlencode({"chat_id": chat, "text": testo[:4000], "disable_web_page_preview": "true"}).encode()
        try:
            urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/sendMessage", dati, timeout=20).read()
        except Exception as ex:  # noqa: BLE001
            print("Telegram non raggiungibile:", ex)


def avvisa_github(titolo: str, testo: str) -> None:
    """Su GitHub Actions: commenta l'issue "Allerte monitor geopolitico" (la crea se manca).
    GitHub manda l'avviso per email e nell'app, senza configurare nulla.
    Idea ripresa da SecondOrderEdge/Iran_Conflict_Dashboard (licenza MIT)."""
    tok, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not (tok and repo):
        return
    api = f"https://api.github.com/repos/{repo}"
    h = {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json", "User-Agent": "monitor-geopolitico"}

    def call(url, dati=None):
        req = urllib.request.Request(url, data=json.dumps(dati).encode() if dati else None, headers=h,
                                     method="POST" if dati else "GET")
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())
    try:
        nome = "Allerte monitor geopolitico"
        aperte = call(f"{api}/issues?state=open&per_page=100")
        num = next((i["number"] for i in aperte if i.get("title") == nome and "pull_request" not in i), None)
        if num is None:
            num = call(f"{api}/issues", {"title": nome, "body": "Ogni cambio di stato del monitor viene registrato qui."})["number"]
        call(f"{api}/issues/{num}/comments", {"body": f"**{titolo}**\n\n{testo}"})
    except Exception as ex:  # noqa: BLE001
        print("Issue GitHub non aggiornata:", ex)


# Valori di controllo calcolati in modo indipendente (JavaScript nel browser) sui file reali dell'11/12/2026
VERIFICA = {"20261211104500": (231, 29), "20261211110000": (229, 28), "20261211111500": (184, 8)}


def verifica() -> bool:
    ok = True
    for ts, (n, ng) in VERIFICA.items():
        r = slot_stats(ts)
        if r is None:
            print(ts, "non scaricabile")
            ok = False
            continue
        esito = r["n"] == n and abs(r["n_geo"] - ng) <= 1
        ok &= esito
        print(f"{ts}: notizie {r['n']} (attese {n}), geopolitiche {r['n_geo']} (attese {ng})  {'OK' if esito else 'DIVERSO'}")
    for sym in ("^STOXX50E", "^VIX"):
        q = quotazione(sym)
        print(f"{sym}: {'OK ' + str(round(q['prezzo'], 2)) if q else 'Yahoo non risponde'}")
        ok &= q is not None
    print("VERIFICA SUPERATA" if ok else "VERIFICA FALLITA")
    return ok


def main() -> None:
    ap = argparse.ArgumentParser(description="Monitor geopolitico in tempo reale")
    ap.add_argument("--soglia", type=float, default=2.0, help="soglia sull'indice GDELT dell'ultima ora")
    ap.add_argument("--z-mercato", type=float, default=2.0, help="soglia z del movimento a 15 minuti")
    ap.add_argument("--giorni-base", type=int, default=2,
                    help="giorni di baseline (2 = 192 slot; con GKG circa 700 MB la prima volta, poi ~14 MB l'ora)")
    ap.add_argument("--senza-gkg", action="store_true", help="modalita' leggera: niente temi GKG (canale da URL)")
    ap.add_argument("--definizione", choices=["quadclass", "cameo"], default="quadclass")
    ap.add_argument("--intervallo", type=int, default=60, help="secondi tra un ciclo e l'altro")
    ap.add_argument("--una-volta", action="store_true")
    ap.add_argument("--verifica", action="store_true", help="controlla lettura GDELT e Yahoo su dati reali noti")
    ap.add_argument("--cloud", action="store_true",
                    help="un ciclo e basta (per GitHub Actions): stato salvato su file, cruscotto copiato in docs/")
    a = ap.parse_args()
    if a.verifica:
        raise SystemExit(0 if verifica() else 1)
    if a.cloud:
        a.una_volta = True

    DIR.mkdir(parents=True, exist_ok=True)
    store = pd.read_csv(SLOT_CSV, dtype={"ts": str}) if SLOT_CSV.exists() else pd.DataFrame()
    stato_f = DIR / "ultimo_stato.txt"
    stato_prec = stato_f.read_text().strip() if stato_f.exists() else None
    ultima_notifica = datetime.min
    lente, t_lente = {}, datetime.min
    t_tutti = datetime.min
    t_dich, dich = datetime.min, {}
    modo = "v6_" + ("leggero" if a.senza_gkg else "gkg") + "_" + a.definizione  # v3: nuove colonne (estremi, de-escalation)
    modo_f = DIR / "modo.txt"
    if modo_f.exists() and modo_f.read_text() != modo:  # cambiate le opzioni: la baseline va ricostruita
        store = pd.DataFrame()
    modo_f.write_text(modo)
    print("Monitor avviato. Cruscotto:", DIR / "cruscotto.html", "(Ctrl+C per fermare)")
    reg_f = DIR / "ultimo_regime.txt"
    sitrep_f = DIR / "ultimo_sitrep.txt"
    while True:
        try:
            inizio_ciclo = datetime.now()
            store = aggiorna_gdelt(store, a.giorni_base, not a.senza_gkg, a.definizione)
            g = indice_ora(store)
            # in cloud un ciclo ogni 15 minuti: tutti i mercati; in locale i secondari ogni 5 minuti
            q = mercati(tutti=a.cloud or datetime.now() - t_tutti > timedelta(minutes=5))
            if a.cloud or datetime.now() - t_tutti > timedelta(minutes=5):
                t_tutti = datetime.now()
            pan = panieri(q)
            if datetime.now() - t_lente > timedelta(hours=6):
                lente, t_lente = fonti_lente(), datetime.now()
            comp = composito(g, q, lente)
            stato, conf, anom = classifica(g, q, a.soglia, a.z_mercato)
            cor = corridoi(g)
            ass = assicurazioni(g, q, comp, pan, cor)
            pres = pressioni(g)
            cruscotto(g, q, stato, conf, anom, a.soglia, refresh=max(30, a.intervallo), comp=comp, ass=ass, pan=pan)
            salva_storia(g, comp, stato, q, pan=pan, pres=pres)
            if a.cloud or datetime.now() - t_dich > timedelta(minutes=10):  # in locale ogni 10 minuti
                dich, t_dich = aggiorna_dichiarazioni(), datetime.now()
            reg_prec = reg_f.read_text().strip() if reg_f.exists() else None
            reg = regime(reg_prec)
            if reg_prec is not None and reg["regime"] != reg_prec:
                avvisa(f"Cambio di regime: {reg['regime']}",
                       f"pressione 24 ore {fmt_z(g['pressione'])}" + (f", sopra 1 da {reg['ore_sopra']:.0f} ore"
                                                                       if reg["regime"] != "NORMALE" else ", tornata sotto 0,5"))
            reg_f.write_text(reg["regime"])
            rapporto = sitrep(stato, g, q, comp, ass, pan, pres, reg) + sezione_dichiarazioni(dich)
            (DIR / "sitrep.txt").write_text(rapporto, encoding="utf-8")
            # rapporto del mattino: al primo ciclo dopo le 6:00 UTC (7:00 in Italia d'inverno, 8:00 d'estate)
            oggi = datetime.now(timezone.utc).date().isoformat()
            if datetime.now(timezone.utc).hour >= 6 and (not sitrep_f.exists() or sitrep_f.read_text().strip() != oggi):
                invia_rapporto(f"Rapporto del mattino, {oggi}", rapporto)
                sitrep_f.write_text(oggi)
                try:
                    personale = controllo_mattino(g, stato, q)
                    if personale:
                        telegram(personale)
                except Exception:  # noqa: BLE001  (il messaggio d'errore potrebbe contenere nomi di titoli)
                    print("Controllo del mattino non inviato")
            # stato.json completo per la piattaforma (il cruscotto lo scrive gia', qui si aggiungono le parti nuove)
            S = json.loads((DIR / "stato.json").read_text())
            S.update(pressioni=pres, regime=reg, qualita=qualita(g, q, lente, inizio_ciclo, modo), corridoi=cor,
                     dichiarazioni=dich)
            (DIR / "stato.json").write_text(json.dumps(S, default=str, indent=1))
            try:
                nuove_allerte = allerte_teatri(g)
                if nuove_allerte:
                    print("Allerte per teatro:", ", ".join(nuove_allerte))
            except Exception as ex:  # noqa: BLE001
                print("Allerte per teatro non inviate:", ex)
            try:
                allerte_titoli(g, stato, q)
            except Exception:  # noqa: BLE001  (il messaggio d'errore potrebbe contenere nomi di titoli)
                print("Allerte per titolo non inviate")
            print(f"{datetime.now():%H:%M:%S}  {stato:22s} indice {g['indice']:+.2f}  composito {comp['valore']:+.2f}  canale {g['canale']:10s} "
                  f"mercati letti {len(q)}/{len(MERCATI)}")
            if stato != stato_prec:
                registra(stato, g, conf, anom)
                if stato != "NORMALE" and datetime.now() - ultima_notifica > timedelta(minutes=30):
                    avvisa(f"Rischio geopolitico: {stato}",
                             f"indice {g['indice']:+.1f}, canale {g['canale']}" + (f", {conf[0]}" if conf else "")
                             + "".join(f"\nAssicurazioni, livello alto: {r['linea']} ({r['indicatore']})"
                                       for r in ass["linee"] if r["livello"] == "alto"))
                    ultima_notifica = datetime.now()
                stato_prec = stato
                stato_f.write_text(stato)
            prev = leggi_storico("previsioni.json")
            docs = Path(__file__).resolve().parent / "docs"
            if a.cloud:
                docs.mkdir(exist_ok=True)
                shutil.copy(DIR / "cruscotto.html", docs / "index.html")
                scrivi_api(S, prev, docs)
            # report PDF settimanale: il lunedi' al primo ciclo dopo le 6:00 UTC (o se manca del tutto)
            pdf_f, sett = DIR / "report_settimanale.pdf", datetime.now(timezone.utc).strftime("%G-W%V")
            pdf_meta = DIR / "ultimo_pdf.txt"
            fatto = pdf_meta.read_text().strip() if pdf_meta.exists() else ""
            if (not pdf_f.exists()) or (datetime.now(timezone.utc).weekday() == 0 and datetime.now(timezone.utc).hour >= 6
                                         and fatto != sett):
                try:
                    from report_pdf import crea_pdf
                    crea_pdf(S, pd.read_csv(STORIA_CSV) if STORIA_CSV.exists() else pd.DataFrame(),
                             pd.read_csv(FEED_CSV) if FEED_CSV.exists() else pd.DataFrame(), prev,
                             leggi_storico("backtest_storico.json"), pdf_f)
                    if fatto != sett and pdf_meta.exists():
                        repo = os.environ.get("GITHUB_REPOSITORY", "")
                        link = (f"https://{repo.split('/')[0]}.github.io/{repo.split('/')[1]}/report_settimanale.pdf"
                                if "/" in repo else str(pdf_f))
                        invia_rapporto(f"Report settimanale {sett}", f"Il report PDF della settimana e' pronto: {link}")
                    pdf_meta.write_text(sett)
                except Exception as ex:  # noqa: BLE001
                    print("Report PDF non creato:", ex)
            if a.cloud and pdf_f.exists():
                shutil.copy(pdf_f, docs / "report_settimanale.pdf")
        except KeyboardInterrupt:
            break
        except Exception as ex:  # noqa: BLE001  (rete assente ecc.: riprova al ciclo dopo)
            print(f"{datetime.now():%H:%M:%S}  errore temporaneo: {ex}")
        if a.una_volta:
            break
        try:
            time.sleep(a.intervallo)
        except KeyboardInterrupt:
            break
    print("Monitor fermato.")


if __name__ == "__main__":
    main()
