"""
ESPOSIZIONE GEOPOLITICA DI UN PORTAFOGLIO (strumento informativo)
=========================================================================
Per ogni titolo (simbolo Yahoo Finance, ISIN o nome) mostra, con dati reali:

1. temi geopolitici a cui e' esposto, dedotti dal nome (descrizione, non stima);
2. come si e' mosso nei giorni di allerta del backtest (indice globale, soglia fissata solo con gli anni precedenti)
   rispetto a un giorno qualsiasi, con la statistica t;
3. come si e' mosso nei giorni in cui un teatro di crisi ha superato z = 2 (indice giornaliero GDELT dal 2022);
4. come si e' mosso negli scenari storici (Hormuz 2026, Ucraina 2022, Mar Rosso 2023, ...).

NON dice cosa comprare o vendere e non e' consulenza finanziaria: mostra solo il comportamento passato, che non
garantisce quello futuro. Con poche allerte (decine) le medie sono incerte: guardare n e t.
"""
from __future__ import annotations

import json
import urllib.parse

import numpy as np
import pandas as pd

from gdelt_realtime import TEATRI, _get
from storico import SCENARI, allerte, rendimenti, welch_t

URL_CERCA = "https://query1.finance.yahoo.com/v1/finance/search?q={q}&quotesCount=6&newsCount=0"
URL_SERIE = "https://query1.finance.yahoo.com/v8/finance/chart/{s}?interval=1d&period1=0&period2=9999999999"

# parole nel nome -> (teatro o "tutti i teatri", motivo). Descrizione qualitativa del canale, non una stima.
TEMI = [
    (("semiconductor", "chip"), "Taiwan e Asia orientale",
     "produzione di chip concentrata a Taiwan e in Corea; controlli USA-Cina sull'export di tecnologia"),
    (("rare earth", "strategic metal", "critical metal", "critical mineral"), "Taiwan e Asia orientale",
     "la Cina raffina gran parte delle terre rare e ne ha limitato l'export"),
    (("energy storage", "battery", "batteries", "lithium"), "Taiwan e Asia orientale",
     "catena di batterie e minerali critici concentrata in Cina"),
    (("uranium", "nuclear"), "Russia-Ucraina", "la Russia e' un grande fornitore di uranio arricchito; prezzi dell'energia"),
    (("oil", "energy", "natural gas", "petroleum"), "Medio Oriente e Golfo", "prezzi di petrolio e gas, rotte di Hormuz e Mar Rosso"),
    (("defence", "defense", "aerospace", "military"), "tutti i teatri", "spesa militare; nel backtest la difesa sale nelle allerte"),
    (("far east", "asia", "pacific", "china", "hong kong", "korea", "taiwan"), "Taiwan e Asia orientale",
     "mercati esposti allo Stretto di Taiwan e alla penisola coreana"),
    (("japan",), "Taiwan e Asia orientale", "vicinanza a Cina e Corea del Nord; lo yen fa spesso da rifugio"),
    (("india",), "India-Pakistan", "tensioni India-Pakistan"),
    (("emerging", " em "), "tutti i teatri", "dollaro e fuga dal rischio: emergenti e loro spread soffrono negli shock"),
    (("high yield",), "tutti i teatri", "credito ad alto rendimento: gli spread si allargano negli shock"),
    (("europe", "eurozone", "emu", "euro stoxx"), "Russia-Ucraina", "dipendenza dal gas e vicinanza al conflitto"),
    (("israel",), "Medio Oriente e Golfo", "esposizione diretta al conflitto in Medio Oriente"),
    (("gold",), "tutti i teatri", "bene rifugio"),
    (("property", "real estate", "reit"), "tutti i teatri", "sensibile soprattutto ai tassi: legame indiretto"),
    (("health",), "tutti i teatri", "settore difensivo, di solito poco legato agli shock geopolitici"),
    (("development bank", "supranational", "treasury", "government bond", "sovereign"), "tutti i teatri",
     "obbligazioni di alta qualita': negli shock spesso fanno da rifugio"),
    (("s&p 500", "russell", "msci world", "developed", "all country", "acwi", "nasdaq"), "tutti i teatri",
     "azionario ampio: reagisce soprattutto al rischio sistemico"),
]


def temi(nome: str) -> list[dict]:
    t = " " + (nome or "").lower() + " "
    out = []
    for parole, teatro, motivo in TEMI:
        trovate = [p for p in parole if p in t]
        if trovate:
            out.append(dict(teatro=teatro, motivo=motivo, parola=trovate[0]))
            for p in trovate:  # "energy storage" non deve contare anche come "energy"
                t = t.replace(p, " ")
    return out


def cerca(testo: str) -> list[dict]:
    """Simbolo Yahoo da ISIN, nome o simbolo (motore di ricerca di Yahoo Finance)."""
    j = json.loads(_get(URL_CERCA.format(q=urllib.parse.quote(testo.strip())), timeout=20))
    return [dict(simbolo=q["symbol"], nome=q.get("longname") or q.get("shortname") or q["symbol"],
                 borsa=q.get("exchDisp") or q.get("exchange", ""), tipo=q.get("quoteType", ""))
            for q in j.get("quotes", []) if q.get("symbol")]


# borsa come la scrivono i broker -> suffisso di Yahoo Finance
SUFFISSI = {"LSE": ".L", "LON": ".L", "TDG": ".DE", "XETRA": ".DE", "XETR": ".DE", "GER": ".DE", "FRA": ".F",
            "SWX": ".SW", "SIX": ".SW", "EBS": ".SW", "EPA": ".PA", "PAR": ".PA", "EAM": ".AS", "AMS": ".AS",
            "MIL": ".MI", "BIT": ".MI", "ETF": ".MI"}
EUROPEE = (".DE", ".L", ".AS", ".PA", ".MI", ".SW", ".F")
_ISIN = __import__("re").compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")


def leggi_righe(testo: str) -> list[dict]:
    """Una riga per titolo: 'SIMBOLO' oppure 'TICKER;ISIN;BORSA;VALORE;NOME' (campi dopo il primo facoltativi).
    Il valore (nella stessa valuta per tutti) serve a pesare il portafoglio."""
    out = []
    for r in testo.splitlines():
        r = r.strip()
        if not r or r.startswith("#"):
            continue
        c = [x.strip() for x in r.split(";")]
        d = dict(testo=r, ticker=c[0].upper(), isin="", borsa="", valore=None, nome="")
        if _ISIN.match(d["ticker"]):
            d["isin"], d["ticker"] = d["ticker"], ""
        if len(c) > 1 and _ISIN.match(c[1].upper()):
            d["isin"] = c[1].upper()
        if len(c) > 2:
            d["borsa"] = c[2].upper()
        if len(c) > 3:
            try:
                d["valore"] = float(c[3].replace(",", "."))
            except ValueError:
                pass
        if len(c) > 4:
            d["nome"] = c[4]
        out.append(d)
    return out


def risolvi(v: dict) -> dict | None:
    """Simbolo Yahoo di una riga: prima TICKER+suffisso della borsa, poi la ricerca per ISIN (preferendo la stessa
    borsa, poi una borsa europea), poi la ricerca per nome. Restituisce anche la serie gia' letta."""
    suf = SUFFISSI.get(v.get("borsa", ""), "")
    prove = [v["ticker"] + suf] if v.get("ticker") and suf else []
    if v.get("ticker") and "." in v["ticker"] or (v.get("ticker") and not v.get("isin")):
        prove.append(v["ticker"])
    for s_ in prove:
        try:
            c, meta = serie(s_)
            if len(c) > 20:
                return dict(simbolo=s_, serie=c, meta=meta)
        except Exception:  # noqa: BLE001
            continue
    q = v.get("isin") or v.get("nome") or v.get("ticker")
    if not q:
        return None
    try:
        cand = [x["simbolo"] for x in cerca(q)]
    except Exception:  # noqa: BLE001
        return None
    cand.sort(key=lambda s_: (not (suf and s_.endswith(suf)), not s_.endswith(EUROPEE)))
    for s_ in cand[:4]:
        try:
            c, meta = serie(s_)
            if len(c) > 20:
                return dict(simbolo=s_, serie=c, meta=meta)
        except Exception:  # noqa: BLE001
            continue
    return None


def serie_portafoglio(serie_: dict[str, pd.Series], pesi: dict[str, float]) -> pd.Series:
    """Indice del portafoglio con i pesi attuali tenuti fissi (ribilanciato ogni giorno): rendimento giornaliero =
    media pesata dei rendimenti dei titoli disponibili quel giorno. Ogni titolo nella sua valuta: il cambio non e'
    contato. Prima della quotazione di un titolo i pesi si ridistribuiscono sugli altri."""
    R = pd.DataFrame({k: v.pct_change() for k, v in serie_.items()}).sort_index()
    W = pd.Series({k: pesi.get(k) or 0.0 for k in R.columns}, dtype=float)
    if W.sum() <= 0:
        W[:] = 1.0
    disp = R.notna().mul(W, axis=1)
    r = R.fillna(0).mul(W, axis=1).sum(axis=1) / disp.sum(axis=1).replace(0, np.nan)
    r = r.dropna()
    return 100 * (1 + r).cumprod()


def serie(sym: str) -> tuple[pd.Series, dict]:
    r = json.loads(_get(URL_SERIE.format(s=urllib.parse.quote(sym)), timeout=30))["chart"]["result"][0]
    m = r["meta"]
    if m.get("dataGranularity", "1d") != "1d":  # con range=max Yahoo passa a barre trimestrali
        raise ValueError(f"serie non giornaliera ({m.get('dataGranularity')})")
    tz = m.get("exchangeTimezoneName") or "UTC"  # giorno di borsa nel fuso della borsa (vedi storico.chiusure)
    idx = pd.to_datetime(np.array(r["timestamp"]), unit="s", utc=True).tz_convert(tz).tz_localize(None).normalize()
    c = pd.Series(r["indicators"]["quote"][0]["close"], index=idx, dtype=float).dropna()
    c = c[~c.index.duplicated(keep="last")]
    return c, dict(nome=m.get("longName") or m.get("shortName") or sym, valuta=m.get("currency"),
                   borsa=m.get("exchangeName"), primo_giorno=c.index.min().date().isoformat() if len(c) else None)


def _confronto(r: pd.Series, date: pd.DatetimeIndex, h: int = 1) -> dict:
    ra = r.reindex(date).dropna().values
    anni = sorted({d.year for d in date})
    rb = r[r.index.year.isin(anni)].dropna().values if anni else np.array([])
    return dict(n=int(len(ra)), media_allerte=float(np.mean(ra)) if len(ra) else None,
                media_normale=float(np.mean(rb)) if len(rb) else None,
                quota_negativa=float(np.mean(ra < 0)) if len(ra) else None, t=welch_t(ra, rb, h) if len(ra) else None)


def analisi(sym: str, ind: pd.DataFrame, A: pd.DataFrame, c: pd.Series | None = None, meta: dict | None = None,
            soglia_teatro: float = 2.0) -> dict:
    """ind = storico_indice.csv (data, indice_live, affidabile, z_<teatro>); A = backtest_allerte_storiche.csv."""
    if c is None:
        c, meta = serie(sym)
    meta = meta or {}
    x = ind.copy()
    x["data"] = pd.to_datetime(x["data"])
    giorni = pd.DatetimeIndex(x["data"])
    R = {h: rendimenti(c, giorni, h) for h in (1, 5)}
    out = dict(simbolo=sym, **meta, temi=temi(meta.get("nome", "")))
    # 1. allerte globali del backtest (fuori campione)
    al = pd.DatetimeIndex(pd.to_datetime(A["data"])) if A is not None and not A.empty else pd.DatetimeIndex([])
    out["allerte_globali"] = {f"{k}_{h}": _confronto(R[h][k], al, h) for h in (1, 5) for k in ("reazione", "operativa")}
    # 2. giorni di allerta per teatro (z del teatro > 2, a distanza di almeno 5 giorni)
    tea = {}
    for k in TEATRI:
        col = f"z_{k}"
        if col not in x:
            continue
        z = x.set_index("data")[col].dropna()
        d = allerte(z, soglia_teatro)
        tea[k] = {f"reazione_{h}": _confronto(R[h]["reazione"], d, h) for h in (1, 5)}
    out["teatri"] = tea
    # 3. scenari storici: 10 sedute dalla chiusura prima dell'evento
    sc = {}
    for nome, s in SCENARI.items():
        d = pd.Timestamp(s["data"])
        p = c.index.searchsorted(d, side="left")
        if p == 0 or p + 10 > len(c):
            continue
        cum = (c.iloc[p: p + 10] / c.iloc[p - 1] - 1) * 100
        sc[nome] = dict(giorno_1=float(cum.iloc[0]), sedute_10=float(cum.iloc[-1]), minimo=float(cum.min()),
                        teatro=s.get("teatro", ""), data=s["data"])
    out["scenari"] = sc
    return out


# Titoli tematici di riferimento (ETF quotati negli USA con storia lunga), calcolati ogni giorno da storico.py
RIFERIMENTO = {"SPY": "S&P 500", "IWF": "Russell 1000 Growth", "VGK": "Azioni Europa", "EWJ": "Giappone",
               "AAXJ": "Asia esclusa Giappone", "EEM": "Emergenti", "SMH": "Semiconduttori", "REMX": "Terre rare",
               "LIT": "Batterie e litio", "URA": "Uranio e nucleare", "ITA": "Difesa USA", "XLE": "Energia",
               "XLV": "Salute", "VNQ": "Immobiliare USA", "HYG": "High yield USA", "EMB": "Bond emergenti in USD",
               "GLD": "Oro", "IEF": "Treasury 7-10 anni"}


def riferimento(ind: pd.DataFrame, A: pd.DataFrame) -> list[dict]:
    out = []
    for s_, n_ in RIFERIMENTO.items():
        try:
            c, meta = serie(s_)
            r = analisi(s_, ind, A, c, dict(meta, nome=meta.get("nome") or n_))
            r["etichetta"] = n_
            out.append(r)
        except Exception as ex:  # noqa: BLE001
            print(f"{s_}: non letto ({ex})")
    return out
