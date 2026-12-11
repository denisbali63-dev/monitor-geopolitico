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
}


def _dist_km(lat, lon, lat0, lon0):
    la, lo, la0, lo0 = map(np.radians, (lat, lon, lat0, lon0))
    a = np.sin((la - la0) / 2) ** 2 + np.cos(la) * np.cos(la0) * np.sin((lo - lo0) / 2) ** 2
    return 6371 * 2 * np.arcsin(np.sqrt(a))


def impatto(articoli: float, fonti: float, goldstein: float) -> float:
    """Punteggio d'impatto 0-10 di una notizia: diffusione (articoli e fonti che riportano l'evento in 15 min)
    e gravita' (scala Goldstein). Formula trasparente ispirata all'ImpactScore di BasilSuhail/news-intelligence-platform."""
    g = 0 if pd.isna(goldstein) else max(0.0, -goldstein)
    return float(min(10.0, 1.5 * np.log1p(articoli) + 1.5 * np.log1p(fonti) + 0.4 * g))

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
                                                 V2_LAT, V2_LON, V2_URL, V2_A1C, V2_A2C, *V2_A1T, *V2_A2T])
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
                            V2_LAT: "lat", V2_LON: "lon"})
    for c in ("root", "quad", "tone", "gold", "fonti", "art", "lat", "lon"):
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
                                  internazionale=("internazionale", "max"))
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
    f = f[(chiave == "") | ~chiave.duplicated()]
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
        giorno = (c.index + pd.Timedelta(seconds=int(m.get("gmtoffset", 0)))).date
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


def assicurazioni(g: dict, q: list[dict], comp: dict, pan: dict) -> dict:
    """Per ogni linea un indicatore guida (z rispetto alla norma, regole di lavoro trasparenti) e il livello:
    normale sotto 1, attenzione tra 1 e 2, alto sopra 2. Non e' un modello attuariale."""
    za, zc = g.get("z_assic", {}), g.get("z_canali", {})

    def mx(*vals):
        v = [x for x in vals if x is not None and not (isinstance(x, float) and math.isnan(x))]
        return max(v) if v else float("nan")
    stretto = max(g.get("stretti", {}).items(), key=lambda kv: -np.inf if math.isnan(kv[1]["z"]) else kv[1]["z"],
                  default=("", {"z": float("nan")}))
    reg_alte = [r for r, v in g.get("z_regioni", {}).items() if not math.isnan(v) and v > 2]
    guida = {
        "Marine war (scafi e carichi)": (mx(za.get("marittimo"), stretto[1]["z"]),
                                         f"incidenti marittimi in contesto bellico z {fmt_z(za.get('marittimo'))}; "
                                         f"stretto piu' sotto pressione: {stretto[0]} z {fmt_z(stretto[1]['z'])}"),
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


def cruscotto(g: dict, q: list[dict], stato: str, conf: list[str], anom: list[str], soglia: float, refresh: int,
              comp: dict, ass: dict | None = None, pan: dict | None = None) -> None:
    ass, pan = ass or {"linee": []}, pan or {}
    e = lambda x: html.escape(str(x))  # noqa: E731
    col = {"CONFERMATA": "#990f3d", "NOTIZIA": "#c2410c", "MERCATO SENZA NOTIZIA": "#7c3aed", "NORMALE": "#0d7680"}[stato]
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
    page = f"""<!DOCTYPE html><html lang="it"><head><meta charset="utf-8"><meta http-equiv="refresh" content="{refresh}">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(stato)} · rischio geopolitico live</title>
<style>body{{font:15px/1.45 -apple-system,Helvetica,sans-serif;margin:0;background:#fff8f5;color:#1a1817}}
header{{background:{col};color:#fff;padding:18px 24px}}h1{{margin:0;font-size:28px}}main{{padding:16px 24px;display:grid;
grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr));gap:24px}}table{{border-collapse:collapse;width:100%}}
td,th{{padding:4px 8px;border-bottom:1px solid #e8c4b9;text-align:right;white-space:nowrap}}h3{{margin:6px 0}}
.box{{background:#ffe3dc;padding:10px 14px;border-radius:8px}}small{{color:#5b524e}}a{{color:#0d7680}}</style></head><body>
<header><h1>{e(stato)}</h1>Indice GDELT ultima ora <b>{g['indice']:+.2f}</b> (soglia {soglia:g}) · canale piu' sopra la norma:
<b>{e(g['canale'])}</b> · notizie fino alle {t_slot:%H:%M} · aggiornato {datetime.now():%H:%M:%S}</header><main>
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
</main></body></html>"""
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
    tok, chat = os.environ.get("TELEGRAM_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if tok and chat:
        dati = urllib.parse.urlencode({"chat_id": chat, "text": f"{titolo}\n{testo}"}).encode()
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
            ass = assicurazioni(g, q, comp, pan)
            pres = pressioni(g)
            cruscotto(g, q, stato, conf, anom, a.soglia, refresh=max(30, a.intervallo), comp=comp, ass=ass, pan=pan)
            salva_storia(g, comp, stato, q, pan=pan, pres=pres)
            reg_prec = reg_f.read_text().strip() if reg_f.exists() else None
            reg = regime(reg_prec)
            if reg_prec is not None and reg["regime"] != reg_prec:
                avvisa(f"Cambio di regime: {reg['regime']}",
                       f"pressione 24 ore {fmt_z(g['pressione'])}" + (f", sopra 1 da {reg['ore_sopra']:.0f} ore"
                                                                       if reg["regime"] != "NORMALE" else ", tornata sotto 0,5"))
            reg_f.write_text(reg["regime"])
            rapporto = sitrep(stato, g, q, comp, ass, pan, pres, reg)
            (DIR / "sitrep.txt").write_text(rapporto, encoding="utf-8")
            # rapporto del mattino: al primo ciclo dopo le 6:00 UTC (7:00 in Italia d'inverno, 8:00 d'estate)
            oggi = datetime.now(timezone.utc).date().isoformat()
            if datetime.now(timezone.utc).hour >= 6 and (not sitrep_f.exists() or sitrep_f.read_text().strip() != oggi):
                invia_rapporto(f"Rapporto del mattino, {oggi}", rapporto)
                sitrep_f.write_text(oggi)
            # stato.json completo per la piattaforma (il cruscotto lo scrive gia', qui si aggiungono le parti nuove)
            S = json.loads((DIR / "stato.json").read_text())
            S.update(pressioni=pres, regime=reg, qualita=qualita(g, q, lente, inizio_ciclo, modo))
            (DIR / "stato.json").write_text(json.dumps(S, default=str, indent=1))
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
            if a.cloud:
                docs = Path(__file__).resolve().parent / "docs"
                docs.mkdir(exist_ok=True)
                shutil.copy(DIR / "cruscotto.html", docs / "index.html")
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
