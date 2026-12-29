"""
STORICO, BACKTEST WALK-FORWARD E PREVISIONI
=========================================================================
Costruisce l'indice geopolitico GIORNALIERO dal 2022 con i file GDELT 1.0 (uno al giorno, lo stesso parsing di
gdelt_live.py, verificato), lo confronta con i mercati e stima le previsioni.

1. Storico: per ogni giorno quota di notizie conflittuali, tono, canali e notizie per teatro di crisi.
2. Backtest walk-forward: per ogni anno la soglia di allerta si fissa SOLO con gli anni precedenti; poi si misura
   cosa fanno i mercati dopo le allerte di quell'anno, rispetto a un giorno qualsiasi dello stesso anno.
3. Previsioni: probabilita' che l'indice (globale e per teatro) superi la soglia domani ed entro 7 giorni
   (regressione logistica stimata anno per anno e verificata fuori campione), e movimenti attesi dei mercati nei
   5 giorni dati il livello attuale dell'indice, con bande 10-90% e verifica della loro copertura.

Limiti dichiarati: e' l'indice giornaliero (GDELT 1.0), non quello a 15 minuti; pochi anni di dati; le bande non
contano tutta l'incertezza del modello. Non e' consulenza finanziaria.

Uso:  python storico.py [--max-giorni 600] [--dal 2022-01-01]
GitHub Actions: .github/workflows/storico.yml (ogni giorno, risultati nel ramo `storico`).
"""
from __future__ import annotations

import argparse
import json
import math
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd

import gdelt_live as L
from gdelt_realtime import DIR, RESTO, TEATRI, _get

STORICO_CSV = DIR / "storico_giornaliero.csv"
INDICE_CSV = DIR / "storico_indice.csv"
BACKTEST_JSON = DIR / "backtest_storico.json"
ALLERTE_CSV = DIR / "backtest_allerte_storiche.csv"
PREVISIONI_JSON = DIR / "previsioni.json"
ARCHIVIO_PREV_CSV = DIR / "previsioni_archivio.csv"  # tutte le previsioni fatte, per verificarle dopo
FINESTRA = 90          # giorni di baseline per gli z, come gdelt_live.py
SOGLIA = 2.0           # soglia di "allerta" per le previsioni (z dell'indice giornaliero)
QUANTILE_SOGLIA = 0.95 # nel backtest la soglia e' il 95esimo percentile degli anni precedenti
DISTANZA = 5           # due allerte a meno di 5 giorni contano come una sola

# mercati giornalieri e segno atteso dopo uno shock geopolitico (None = nessuna attesa, si riporta il movimento)
MERCATI_BT = {"^STOXX50E": -1, "^GSPC": -1, "^VIX": +1, "BZ=F": +1, "GC=F": +1, "TTF=F": +1, "ITA": +1,
              "FRO": +1, "MUV2.DE": None, "SREN.SW": None, "EURUSD=X": None}
NOMI_BT = {"^STOXX50E": "Euro Stoxx 50", "^GSPC": "S&P 500", "^VIX": "VIX", "BZ=F": "Brent", "GC=F": "Oro",
           "TTF=F": "Gas TTF", "ITA": "Difesa USA (ITA)", "FRO": "Frontline (petroliere)", "MUV2.DE": "Munich Re",
           "SREN.SW": "Swiss Re", "EURUSD=X": "EUR/USD"}


# --------------------------------------------------------------------------
# 1. Storico giornaliero
# --------------------------------------------------------------------------
def un_giorno(d: date) -> dict | None:
    try:
        df = L.scarica(d)
    except Exception:  # noqa: BLE001  (file mancante o non ancora pubblicato)
        return None
    st, _ = L.statistiche(df, d)
    conf = df["quad"].isin([3, 4])
    tutti = set()
    for nome, t in TEATRI.items():
        tutti |= set(t["paesi"].split())
        st[f"t_{nome}"] = int((conf & df["geo"].isin(t["paesi"].split())).sum())
    st[f"t_{RESTO}"] = int((conf & ~df["geo"].isin(tutti)).sum())  # notizie conflittuali fuori dai teatri
    return st


def aggiorna_storico(dal: date, max_giorni: int) -> pd.DataFrame:
    s = pd.read_csv(STORICO_CSV) if STORICO_CSV.exists() else pd.DataFrame(columns=["data"])
    fatti = set(s["data"].astype(str))
    ieri = datetime.now(timezone.utc).date() - timedelta(days=1)
    mancanti = [dal + timedelta(days=i) for i in range((ieri - dal).days + 1)]
    # giorni gia' scaricati ma senza i conteggi di un teatro aggiunto dopo: si riscaricano (prima i piu' recenti)
    col_t = [f"t_{k}" for k in TEATRI]
    if len(s) and any(c_ not in s for c_ in col_t):
        incompleti = set(s["data"].astype(str))
    elif len(s):
        incompleti = set(s.loc[s[col_t].isna().any(axis=1), "data"].astype(str))
    else:
        incompleti = set()
    mancanti = [d for d in mancanti if d.isoformat() not in fatti or d.isoformat() in incompleti][-max_giorni:]
    if mancanti:
        print(f"Scarico {len(mancanti)} giorni GDELT 1.0 ({mancanti[0]} - {mancanti[-1]})...", flush=True)
        with ThreadPoolExecutor(6) as ex:
            nuovi = [r for r in ex.map(un_giorno, mancanti) if r]
        print(f"  letti {len(nuovi)} giorni", flush=True)
        s = pd.concat([s, pd.DataFrame(nuovi)], ignore_index=True).drop_duplicates("data", keep="last").sort_values("data")
        DIR.mkdir(parents=True, exist_ok=True)
        s.to_csv(STORICO_CSV, index=False)
    return s


def costruisci_indice(s: pd.DataFrame) -> pd.DataFrame:
    """Indice globale (stessa formula di gdelt_live.py) e z per teatro: quota delle notizie conflittuali nei paesi
    del teatro rispetto ai 90 giorni precedenti."""
    s = s.copy()
    s["data"] = s["data"].astype(str)
    for c_ in [f"t_{k}" for k in TEATRI]:
        if c_ not in s:
            s[c_] = np.nan
    ind = L.indice(s, FINESTRA, "quadclass")
    for k in TEATRI:
        q = ind[f"t_{k}"] / ind["n_totali"]
        mu = q.shift(1).rolling(FINESTRA, min_periods=20).mean()
        sd = q.shift(1).rolling(FINESTRA, min_periods=20).std()
        ind[f"z_{k}"] = (q - mu) / sd
    ind["data"] = pd.to_datetime(ind["data"])
    return ind


# --------------------------------------------------------------------------
# Mercati giornalieri
# --------------------------------------------------------------------------
def chiusure(sym: str) -> pd.Series:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?interval=1d&period1=0&period2=9999999999"
    r = json.loads(_get(url, timeout=30))["chart"]["result"][0]
    # con range=max Yahoo passa a barre trimestrali: si chiede l'intervallo per date e si controlla che sia giornaliero
    if r["meta"].get("dataGranularity", "1d") != "1d":
        raise ValueError(f"serie non giornaliera ({r['meta'].get('dataGranularity')})")
    # giorno di borsa nel fuso della borsa, con l'ora legale di quel giorno: gmtoffset e' quello di OGGI e spostava di un
    # giorno le barre dei future (timestamp alle 4:00 UTC = mezzanotte di New York in ora legale)
    tz = r["meta"].get("exchangeTimezoneName") or "UTC"
    idx = pd.to_datetime(np.array(r["timestamp"]), unit="s", utc=True).tz_convert(tz).tz_localize(None).normalize()
    c = pd.Series(r["indicators"]["quote"][0]["close"], index=idx, dtype=float).dropna()
    return c[~c.index.duplicated(keep="last")]


def rendimenti(c: pd.Series, giorni: pd.DatetimeIndex, h: int) -> pd.DataFrame:
    """Per ogni giorno GDELT d: 'reazione' = da chiusura del giorno di borsa prima di d a h sedute dopo (comprende d);
    'operativa' = dalla chiusura della prima seduta dopo d (il file di d esce la mattina dopo) a h sedute dopo."""
    pos0 = c.index.searchsorted(giorni, side="left")             # prima seduta >= d
    pos1 = c.index.searchsorted(giorni + pd.Timedelta(days=1), side="left")  # prima seduta >= d+1
    v = c.values
    n = len(v)
    reaz = [v[p + h - 1] / v[p - 1] - 1 if 0 < p and p + h - 1 < n else np.nan for p in pos0]
    oper = [v[p + h] / v[p] - 1 if p + h < n else np.nan for p in pos1]
    return pd.DataFrame({"reazione": reaz, "operativa": oper}, index=giorni) * 100


# --------------------------------------------------------------------------
# 2. Backtest walk-forward
# --------------------------------------------------------------------------
def allerte(serie: pd.Series, soglia: float) -> pd.DatetimeIndex:
    sopra = serie[serie > soglia].index
    tenute, ultima = [], None
    for d in sopra:
        if ultima is None or (d - ultima).days >= DISTANZA:
            tenute.append(d)
            ultima = d
    return pd.DatetimeIndex(tenute)


# Soglie per le parole delle statistiche. Con centinaia di confronti (titoli x teatri x orizzonti) |t| >= 2 esce per
# caso circa una volta su 20: "differenza solida" solo da |t| >= 3, tra 2 e 3 e' un indizio debole.
# Idea ripresa da bpy13/stock-advisor (licenza MIT), che usa |t| >= 3 piu' la correzione per i test multipli.
T_SOLIDA, T_INDIZIO = 3.0, 2.0


def welch_t(a: np.ndarray, b: np.ndarray, h: int = 1) -> float:
    """t di Welch tra i rendimenti dei giorni di allerta (a) e quelli di tutti i giorni (b). Con orizzonte h > 1 i
    rendimenti di giorni vicini si sovrappongono (condividono h-1 sedute): il campione b vale circa len(b)/h osservazioni
    indipendenti, e la varianza della sua media si conta cosi'. Le allerte sono a distanza >= 5 giorni, quindi a no."""
    a, b = a[~np.isnan(a)], b[~np.isnan(b)]
    if len(a) < 2 or len(b) < 2:
        return float("nan")
    nb = max(len(b) / max(h, 1), 2.0)
    return float((a.mean() - b.mean()) / math.sqrt(a.var(ddof=1) / len(a) + b.var(ddof=1) / nb))


def backtest(ind: pd.DataFrame, rend: dict) -> tuple[dict, pd.DataFrame]:
    x = ind.set_index("data")
    x = x[x["affidabile"] == 1]["indice_live"].dropna()
    anni = sorted({d.year for d in x.index})[1:]  # il primo anno serve solo a fissare la soglia
    righe, el_allerte = [], []
    for y in anni:
        train, test = x[x.index.year < y], x[x.index.year == y]
        if len(train) < 120 or len(test) < 20:
            continue
        thr = float(train.quantile(QUANTILE_SOGLIA))
        al = allerte(test, thr)
        for d in al:
            el_allerte.append(dict(data=d.date().isoformat(), anno=y, indice=round(float(test[d]), 2), soglia=round(thr, 2),
                                   canale=L.canale_probabile(ind.set_index("data").loc[d])[0],
                                   **{f"{s_}_{k}{h}": round(float(rend[s_][h].loc[d, k]), 3)
                                      for s_ in rend for h in (1, 5) for k in ("reazione", "operativa")
                                      if d in rend[s_][h].index and pd.notna(rend[s_][h].loc[d, k])}))
        for s_, segno in MERCATI_BT.items():
            if s_ not in rend:
                continue
            for h in (1, 5):
                for k in ("reazione", "operativa"):
                    r = rend[s_][h][k]
                    ra, rb = r.reindex(al).dropna().values, r.reindex(test.index).dropna().values
                    sg = segno or 1
                    righe.append(dict(anno=y, mercato=NOMI_BT[s_], simbolo=s_, segno_atteso=segno, orizzonte=h, tipo=k,
                                      soglia=round(thr, 2), n_allerte=len(ra), media_allerte=float(np.mean(ra)) if len(ra) else None,
                                      media_tutti=float(np.mean(rb)) if len(rb) else None,
                                      quota_direzione_attesa=float(np.mean(sg * ra > 0)) if len(ra) and segno else None,
                                      quota_base=float(np.mean(sg * rb > 0)) if len(rb) and segno else None,
                                      t=welch_t(ra, rb, h)))
    R = pd.DataFrame(righe)
    # risultato complessivo fuori campione: tutte le allerte degli anni di verifica insieme
    tot = []
    A = pd.DataFrame(el_allerte)
    if not A.empty:
        for s_, segno in MERCATI_BT.items():
            for h in (1, 5):
                for k in ("reazione", "operativa"):
                    col = f"{s_}_{k}{h}"
                    if col not in A:
                        continue
                    ra = A[col].dropna().values
                    anni_ok = A["anno"].unique()
                    rb = np.concatenate([rend[s_][h][k][rend[s_][h].index.year == y].dropna().values for y in anni_ok]) \
                        if s_ in rend else np.array([])
                    sg = segno or 1
                    tot.append(dict(mercato=NOMI_BT[s_], simbolo=s_, segno_atteso=segno, orizzonte=h, tipo=k, n_allerte=len(ra),
                                    media_allerte=float(np.mean(ra)) if len(ra) else None,
                                    media_tutti=float(np.mean(rb)) if len(rb) else None,
                                    quota_direzione_attesa=float(np.mean(sg * ra > 0)) if len(ra) and segno else None,
                                    quota_base=float(np.mean(sg * rb > 0)) if len(rb) and segno else None, t=welch_t(ra, rb, h)))
    out = dict(creato=datetime.now(timezone.utc).isoformat(timespec="minutes"),
               periodo=[x.index.min().date().isoformat(), x.index.max().date().isoformat()],
               metodo=("Soglia = 95esimo percentile dell'indice giornaliero negli anni precedenti (walk-forward); "
                       "allerte a distanza di almeno 5 giorni; confronto con tutti i giorni dello stesso anno."),
               per_anno=R.replace({np.nan: None}).to_dict("records"), complessivo=pd.DataFrame(tot).replace({np.nan: None}).to_dict("records"))
    return out, A


# --------------------------------------------------------------------------
# 3. Previsioni
# --------------------------------------------------------------------------
def logit_fit(X: np.ndarray, y: np.ndarray, l2: float = 1.0, it: int = 50) -> np.ndarray:
    """Regressione logistica con penalita' L2 leggera (IRLS), senza librerie esterne."""
    b = np.zeros(X.shape[1])
    P = np.eye(X.shape[1]) * l2
    P[0, 0] = 0
    for _ in range(it):
        p = 1 / (1 + np.exp(-np.clip(X @ b, -30, 30)))
        W = p * (1 - p) + 1e-9
        H = X.T @ (X * W[:, None]) + P
        g = X.T @ (y - p) - P @ b
        step = np.linalg.solve(H, g)
        b += step
        if np.abs(step).max() < 1e-8:
            break
    return b


def logit_pred(X: np.ndarray, b: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-np.clip(X @ b, -30, 30)))


def auc(y: np.ndarray, p: np.ndarray) -> float:
    pos, neg = p[y == 1], p[y == 0]
    if len(pos) == 0 or len(neg) == 0:
        return float("nan")
    r = pd.Series(np.r_[pos, neg]).rank().values
    return float((r[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def caratteristiche(z: pd.Series) -> pd.DataFrame:
    return pd.DataFrame({"z": z, "media7": z.rolling(7, min_periods=4).mean(), "max7": z.rolling(7, min_periods=4).max(),
                         "var7": z - z.shift(7)})


def wilson(k: int, n: int, zc: float = 1.645) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    den = 1 + zc ** 2 / n
    c = (p + zc ** 2 / (2 * n)) / den
    m = zc * math.sqrt(p * (1 - p) / n + zc ** 2 / (4 * n ** 2)) / den
    return (max(0.0, c - m), min(1.0, c + m))


def previsione_serie(z: pd.Series, nome: str, rng: np.random.Generator) -> dict:
    z = z.dropna()
    F = caratteristiche(z)
    fut = pd.concat([z.shift(-i) for i in range(1, 8)], axis=1)
    target = {"1 giorno": (z.shift(-1) > SOGLIA).astype(float).where(z.shift(-1).notna()),
              "7 giorni": (fut.max(axis=1) > SOGLIA).astype(float).where(fut.notna().all(axis=1))}
    out = dict(serie=nome, ultimo_giorno=z.index[-1].date().isoformat(), z_ultimo=float(z.iloc[-1]), orizzonti={})
    for oriz, y in target.items():
        D = pd.concat([F, y.rename("y")], axis=1).dropna()
        if len(D) < 200 or D["y"].sum() < 5:
            out["orizzonti"][oriz] = dict(nota="troppi pochi casi per stimare")
            continue
        cols = ["z", "media7", "max7", "var7"]
        mu, sd = D[cols].mean(), D[cols].std().replace(0, 1)
        Xd = lambda df: np.c_[np.ones(len(df)), ((df[cols] - mu) / sd).values]  # noqa: E731
        # verifica walk-forward: per ogni anno, stima sugli anni precedenti
        pred, oss, clim = [], [], []
        for yy in sorted({d.year for d in D.index})[1:]:
            tr, te = D[D.index.year < yy], D[D.index.year == yy]
            if len(tr) < 200 or tr["y"].sum() < 5 or te.empty:
                continue
            b = logit_fit(Xd(tr), tr["y"].values)
            pred.append(logit_pred(Xd(te), b))
            oss.append(te["y"].values)
            clim.append(np.full(len(te), tr["y"].mean()))
        ver = {}
        if pred:
            p_, o_, c_ = np.concatenate(pred), np.concatenate(oss), np.concatenate(clim)
            bs, bc = float(np.mean((p_ - o_) ** 2)), float(np.mean((c_ - o_) ** 2))
            cal = []
            for lo, hi in ((0, .05), (.05, .15), (.15, .3), (.3, .5), (.5, 1.01)):
                m = (p_ >= lo) & (p_ < hi)
                if m.sum():
                    k, n = int(o_[m].sum()), int(m.sum())
                    cal.append(dict(fascia=f"{lo:.0%}-{min(hi, 1):.0%}", previsto=float(p_[m].mean()), osservato=k / n,
                                    ic90=wilson(k, n), n=n))
            ver = dict(n=int(len(o_)), frequenza_eventi=float(o_.mean()), brier=bs, brier_climatologia=bc,
                       skill=1 - bs / bc if bc > 0 else float("nan"), auc=auc(o_, p_), calibrazione=cal)
        # previsione di oggi: modello stimato su tutto, banda con bootstrap a blocchi di 30 giorni
        b = logit_fit(Xd(D), D["y"].values)
        oggi = F.iloc[[-1]]
        p_oggi = float(logit_pred(Xd(oggi), b)[0])
        boot, n_bl = [], max(1, len(D) // 30)
        for _ in range(200):
            idx = np.concatenate([np.arange(s0, min(s0 + 30, len(D))) for s0 in rng.integers(0, len(D), n_bl)])
            Db = D.iloc[idx]
            if Db["y"].sum() < 3:
                continue
            boot.append(float(logit_pred(Xd(oggi), logit_fit(Xd(Db), Db["y"].values))[0]))
        out["orizzonti"][oriz] = dict(probabilita=p_oggi, banda_90=[float(np.percentile(boot, 5)), float(np.percentile(boot, 95))]
                                      if boot else None, frequenza_storica=float(D["y"].mean()), verifica=ver)
    return out


def serie_previsione(ind: pd.DataFrame, nome: str) -> pd.Series:
    """La stessa serie usata per la previsione: indice globale solo nei giorni affidabili, oppure z del teatro."""
    x = ind.copy()
    x["data"] = pd.to_datetime(x["data"])
    x = x.set_index("data")
    z = x["indice_live"].where(x["affidabile"] == 1) if nome == "Indice globale" else x.get(f"z_{nome}")
    return z.dropna() if z is not None else pd.Series(dtype=float)


def archivia_previsioni(prev: dict, ind: pd.DataFrame) -> pd.DataFrame:
    """Aggiunge le previsioni di oggi all'archivio (si tiene la PRIMA previsione fatta con gli stessi dati) e segna
    l'esito di quelle il cui periodo e' passato: evento = z sopra la soglia il giorno dopo (1 giorno) o in almeno uno
    dei 7 giorni dopo (7 giorni), come nel modello. 'ore_dopo_inizio' = quante ore dopo l'inizio del periodo previsto
    e' stata fatta la previsione: il file GDELT di un giorno esce la mattina dopo, quindi la previsione a 1 giorno
    arriva sempre a periodo iniziato; piu' e' tardi, meno vale la verifica."""
    righe = []
    for s_ in prev["serie"]:
        for oriz, v in s_["orizzonti"].items():
            if v.get("probabilita") is None:
                continue
            inizio = pd.Timestamp(s_["ultimo_giorno"], tz="UTC") + pd.Timedelta(days=1)
            righe.append(dict(creato=prev["creato"], serie=s_["serie"], ultimo_giorno=s_["ultimo_giorno"], orizzonte=oriz,
                              probabilita=round(v["probabilita"], 4), frequenza_storica=round(v.get("frequenza_storica") or 0, 4),
                              ore_dopo_inizio=round((pd.Timestamp(prev["creato"]) - inizio).total_seconds() / 3600, 1)))
    A = pd.DataFrame(righe)
    if ARCHIVIO_PREV_CSV.exists():
        A = pd.concat([pd.read_csv(ARCHIVIO_PREV_CSV), A], ignore_index=True)
    A = A.drop_duplicates(["serie", "ultimo_giorno", "orizzonte"], keep="first").reset_index(drop=True)
    esiti, z_max = [], []
    cache = {}
    for _, r in A.iterrows():
        z = cache.setdefault(r["serie"], serie_previsione(ind, r["serie"]))
        dopo = z[z.index > pd.Timestamp(r["ultimo_giorno"])]
        h = 1 if r["orizzonte"].startswith("1 ") else 7
        if len(dopo) >= h:
            m = float(dopo.iloc[:h].max())
            esiti.append(int(m > SOGLIA))
            z_max.append(round(m, 2))
        else:
            esiti.append(None)
            z_max.append(None)
    A["esito"], A["z_massimo"] = esiti, z_max
    A.to_csv(ARCHIVIO_PREV_CSV, index=False)
    V = A.dropna(subset=["esito"])
    if len(V):
        print(f"Previsioni archiviate: {len(A)}, verificate {len(V)}, Brier {float(((V['probabilita'] - V['esito']) ** 2).mean()):.3f} "
              f"(frequenza storica {float(((V['frequenza_storica'] - V['esito']) ** 2).mean()):.3f})")
    else:
        print(f"Previsioni archiviate: {len(A)}, nessuna ancora verificabile")
    return A


def movimenti_attesi(ind: pd.DataFrame, rend: dict) -> dict:
    """Movimento dei mercati nei 5 giorni successivi dato il livello attuale dell'indice (quintile), con banda 10-90%
    e verifica fuori campione della copertura (quanto spesso il movimento vero cade nella banda)."""
    x = ind.set_index("data")["indice_live"].dropna()
    oggi = float(x.iloc[-1])
    q = x.quantile([.2, .4, .6, .8]).values
    fascia = lambda v: int(np.searchsorted(q, v))  # noqa: E731
    out = dict(indice_oggi=oggi, fascia_oggi=fascia(oggi) + 1, fasce=5, mercati=[])
    for s_ in MERCATI_BT:
        if s_ not in rend:
            continue
        r = rend[s_][5]["operativa"].reindex(x.index)
        D = pd.DataFrame({"x": x, "r": r}).dropna()
        if len(D) < 250:
            continue
        D["f"] = D["x"].apply(fascia)
        stessa = D[D["f"] == fascia(oggi)]["r"]
        cop = []
        for yy in sorted({d.year for d in D.index})[1:]:
            tr, te = D[D.index.year < yy], D[D.index.year == yy]
            if len(tr) < 250:
                continue
            qtr = tr["x"].quantile([.2, .4, .6, .8]).values  # fasce stimate solo sul passato
            ftr, fte = np.searchsorted(qtr, tr["x"].values), np.searchsorted(qtr, te["x"].values)
            for f_ in np.unique(fte):
                g_ = te["r"][fte == f_]
                b_ = tr["r"][ftr == f_]
                if len(b_) < 30:
                    continue
                lo, hi = b_.quantile(.1), b_.quantile(.9)
                cop.extend(((g_ >= lo) & (g_ <= hi)).tolist())
        out["mercati"].append(dict(mercato=NOMI_BT[s_], simbolo=s_, n=int(len(stessa)), mediana=float(stessa.median()),
                                   p10=float(stessa.quantile(.1)), p90=float(stessa.quantile(.9)),
                                   mediana_tutti=float(D["r"].median()), copertura_banda_fuori_campione=float(np.mean(cop)) if cop else None))
    return out


# --------------------------------------------------------------------------
# 4. Scenari di stress da episodi storici veri (per gli investimenti e la solvibilita')
# --------------------------------------------------------------------------
# Data dell'evento (il primo giorno in cui il mercato poteva reagire e' la prima seduta >= data). Il blocco di Taiwan
# non ha precedenti: l'analogo disponibile (esercitazioni dell'agosto 2022) e' molto piu' lieve.
SCENARI = {
    # data = giorno dell'evento; il primo giorno di borsa che lo poteva prezzare e' la prima seduta >= data, e la base e'
    # la chiusura della seduta precedente. Eventi del fine settimana o a mercati chiusi: si usa il giorno dell'evento.
    "Iraq invade il Kuwait (1990)": dict(data="1990-08-02", teatro="Medio Oriente e Golfo", nota="shock petrolifero e guerra del Golfo"),
    "11 settembre (2001)": dict(data="2001-09-11", teatro="Resto del mondo", nota="Borse USA chiuse fino al 17 settembre"),
    "Invasione dell'Iraq (2003)": dict(data="2003-03-20", teatro="Medio Oriente e Golfo", nota="i mercati erano saliti nei giorni prima"),
    "Attentati di Madrid (2004)": dict(data="2004-03-11", teatro="Resto del mondo", nota="terrorismo in Europa"),
    "Attentati di Londra (2005)": dict(data="2005-07-07", teatro="Resto del mondo", nota="terrorismo in Europa"),
    "Guerra in Libia (2011)": dict(data="2011-02-21", teatro="Nord Africa e Sahel", nota="stop della produzione libica"),
    "Crimea (2014)": dict(data="2014-03-03", teatro="Russia-Ucraina", nota="prima seduta dopo il voto della Duma sull'uso della forza"),
    "Abbattimento del volo MH17 (2014)": dict(data="2014-07-17", teatro="Russia-Ucraina", nota="aereo civile abbattuto nel Donbas"),
    "Attentati di Parigi (2015)": dict(data="2015-11-13", teatro="Resto del mondo", nota="venerdi' sera: reazione dal lunedi'"),
    "Brexit (2016)": dict(data="2016-06-24", teatro="Resto del mondo", nota="risultato del referendum"),
    "Tentato golpe in Turchia (2016)": dict(data="2016-07-15", teatro="Balcani e Caucaso", nota="venerdi' sera: reazione dal lunedi'"),
    "Corea del Nord, 'fuoco e furia' (2017)": dict(data="2017-08-08", teatro="Penisola coreana", nota="minacce USA-Corea del Nord"),
    "Corea del Nord, test della bomba H (2017)": dict(data="2017-09-03", teatro="Penisola coreana", nota="domenica: reazione dal lunedi'"),
    "Dazi USA-Cina, inizio della guerra commerciale (2018)": dict(data="2018-03-22", teatro="Taiwan e Asia orientale",
                                                                  nota="annuncio dei dazi della Sezione 301"),
    "Dazi USA-Cina, rottura dei negoziati (2019)": dict(data="2019-05-05", teatro="Taiwan e Asia orientale", nota="domenica: dal lunedi'"),
    "Attacco agli impianti sauditi di Abqaiq (2019)": dict(data="2019-09-16", teatro="Medio Oriente e Golfo", nota="shock petrolifero di un giorno"),
    "Uccisione di Soleimani (2020)": dict(data="2020-01-03", teatro="Medio Oriente e Golfo", nota="tensione USA-Iran"),
    "Caduta di Kabul (2021)": dict(data="2021-08-15", teatro="India-Pakistan", nota="domenica: reazione dal lunedi'"),
    "Invasione dell'Ucraina (2022)": dict(data="2022-02-24", teatro="Russia-Ucraina", nota="guerra su larga scala in Europa"),
    "Esercitazioni attorno a Taiwan (agosto 2022)": dict(data="2022-08-02", teatro="Taiwan e Asia orientale",
                                                         nota="analogo lieve: un blocco vero non ha precedenti"),
    "Esercitazioni 'Joint Sword' attorno a Taiwan (2023)": dict(data="2023-04-08", teatro="Taiwan e Asia orientale", nota="sabato: dal lunedi'"),
    "Ammutinamento della Wagner (2023)": dict(data="2023-06-24", teatro="Russia-Ucraina", nota="sabato: reazione dal lunedi'"),
    "Attacco del 7 ottobre in Israele (2023)": dict(data="2023-10-09", teatro="Medio Oriente e Golfo", nota="prima seduta dopo l'attacco"),
    "Mar Rosso, stop delle grandi compagnie (dicembre 2023)": dict(data="2023-12-15", teatro="Mar Rosso e Corno d'Africa",
                                                                    nota="deviazioni dal Mar Rosso al Capo"),
    "Raid USA-UK sugli Houthi (2024)": dict(data="2024-01-12", teatro="Mar Rosso e Corno d'Africa", nota="inizio dei bombardamenti"),
    "Primo attacco diretto dell'Iran a Israele (aprile 2024)": dict(data="2024-04-13", teatro="Medio Oriente e Golfo", nota="sabato: dal lunedi'"),
    "Missili iraniani su Israele (ottobre 2024)": dict(data="2024-10-01", teatro="Medio Oriente e Golfo", nota="circa 180 missili balistici"),
    "Dazi del 'Liberation Day' (2025)": dict(data="2025-04-03", teatro="Resto del mondo", nota="annunciati il 2 aprile a mercati USA chiusi"),
    "India-Pakistan, operazione Sindoor (2025)": dict(data="2025-05-07", teatro="India-Pakistan", nota="raid indiani in Pakistan"),
    "Guerra Israele-Iran (giugno 2025)": dict(data="2025-06-13", teatro="Medio Oriente e Golfo", nota="attacchi diretti tra i due paesi"),
    "Raid USA sui siti nucleari iraniani (2025)": dict(data="2025-06-22", teatro="Medio Oriente e Golfo", nota="domenica: dal lunedi'"),
    "Cattura di Maduro in Venezuela (2026)": dict(data="2026-01-03", teatro="America Latina", nota="sabato: reazione dal lunedi'"),
    "Hormuz quasi chiuso (marzo 2026)": dict(data="2026-03-01", teatro="Medio Oriente e Golfo",
                                             nota="transiti crollati da circa 90 a meno di 5 navi al giorno dal 1/3/2026 secondo IMF PortWatch"),
}
MERCATI_SCENARI = {**NOMI_BT, "G.MI": "Generali", "HNR1.DE": "Hannover Re", "^TNX": "Treasury 10 anni (punti)",
                   "HYG": "High yield USA", "EEM": "Mercati emergenti", "^TWII": "Taiwan (TAIEX)"}


def scenari(sedute: int = 10) -> dict:
    out = {}
    cache = {}
    for s_ in MERCATI_SCENARI:
        try:
            cache[s_] = chiusure(s_)
        except Exception:  # noqa: BLE001
            pass
    for nome, sc in SCENARI.items():
        d = pd.Timestamp(sc["data"])
        righe = []
        for s_, c in cache.items():
            p = c.index.searchsorted(d, side="left")
            if p == 0 or p + sedute > len(c):
                continue
            prima = c.iloc[p - 1]
            fin = c.iloc[p: p + sedute]
            if s_ == "^TNX":
                cum = fin - prima
            else:
                cum = (fin / prima - 1) * 100
            righe.append(dict(mercato=MERCATI_SCENARI[s_], simbolo=s_, giorno_1=float(cum.iloc[0]), sedute_10=float(cum.iloc[-1]),
                              minimo=float(cum.min()), massimo=float(cum.max())))
        out[nome] = dict(data=sc["data"], nota=sc["nota"], teatro=sc.get("teatro", ""), sedute=sedute, mercati=righe)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Storico GDELT, backtest walk-forward e previsioni")
    ap.add_argument("--dal", default="2022-01-01")
    ap.add_argument("--max-giorni", type=int, default=600, help="giorni nuovi da scaricare in questa esecuzione")
    a = ap.parse_args()
    s = aggiorna_storico(date.fromisoformat(a.dal), a.max_giorni)
    if len(s) < 200:
        print("Storico ancora corto: servono almeno 200 giorni.")
        return
    ind = costruisci_indice(s)
    out_ind = ind[["data", "indice_live", "z_quota", "z_tono", "affidabile", *[f"z_{k}" for k in TEATRI]]].copy()
    out_ind["data"] = out_ind["data"].dt.date.astype(str)
    out_ind.round(3).to_csv(INDICE_CSV, index=False)
    giorni = pd.DatetimeIndex(ind["data"])
    rend = {}
    for s_ in MERCATI_BT:
        try:
            c = chiusure(s_)
            rend[s_] = {h: rendimenti(c, giorni, h) for h in (1, 5)}
        except Exception as ex:  # noqa: BLE001
            print(f"{s_}: mercato non letto ({ex})")
    print(f"Mercati letti: {len(rend)}/{len(MERCATI_BT)}", flush=True)
    bt, A = backtest(ind, rend)
    BACKTEST_JSON.write_text(json.dumps(bt, indent=1, default=float))
    A.to_csv(ALLERTE_CSV, index=False)
    rng = np.random.default_rng(42)
    x = ind.set_index("data")
    prev = dict(creato=datetime.now(timezone.utc).isoformat(timespec="minutes"), soglia=SOGLIA,
                serie=[previsione_serie(x["indice_live"].where(x["affidabile"] == 1), "Indice globale", rng)]
                + [previsione_serie(x[f"z_{k}"], k, rng) for k in TEATRI],
                mercati=movimenti_attesi(ind, rend))
    try:  # la previsione precedente (recuperata dal ramo storico) entra nell'archivio prima di essere sovrascritta
        archivia_previsioni(json.loads(PREVISIONI_JSON.read_text()), ind) if PREVISIONI_JSON.exists() else None
    except Exception as ex:  # noqa: BLE001
        print("Previsione precedente non archiviata:", ex)
    PREVISIONI_JSON.write_text(json.dumps(prev, indent=1, default=float))
    try:
        archivia_previsioni(prev, ind)
    except Exception as ex:  # noqa: BLE001
        print("Archivio delle previsioni non aggiornato:", ex)
    (DIR / "scenari.json").write_text(json.dumps(dict(creato=prev["creato"], scenari=scenari()), indent=1, default=float))
    try:  # titoli tematici di riferimento per la scheda Portafoglio della piattaforma
        from portafoglio import riferimento
        rif = riferimento(ind[["data", "indice_live", "affidabile", *[f"z_{k}" for k in TEATRI]]], A)
        (DIR / "reazioni_temi.json").write_text(json.dumps(dict(creato=prev["creato"], titoli=rif), indent=1, default=float))
        print(f"Titoli tematici di riferimento: {len(rif)}")
    except Exception as ex:  # noqa: BLE001
        print("Titoli di riferimento non calcolati:", ex)
    g = prev["serie"][0]["orizzonti"]
    print("Previsione indice globale:", {k: round(v.get("probabilita", float("nan")), 3) for k, v in g.items()})
    print(f"Allerte nel backtest: {len(A)}")


if __name__ == "__main__":
    main()
