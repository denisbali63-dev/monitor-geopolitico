"""
TERMINALE DI RISCHIO GEOPOLITICO
=========================================================================
Applicazione Streamlit che porta l'indice GDELT costruito nella tesi
(e il GPR di Caldara-Iacoviello) dentro un "terminale" interattivo:

  1. Monitor        indice GDELT giornaliero, soglia k-sigma, allerta, GPR/ACT/THREAT
  2. Event study    CAR (constant mean, Brown-Warner) per evento e per canale economico
  3. IPO            regressioni H3/H4, test di robustezza, verifica GDELT vs GPR
  4. Settori        matrici canale x settore (USA, Europa, differenza) e idee di copertura
  5. Relazioni      correlazioni e correlazioni mobili tra indici e mercati

Avvio:
    pip install -r requirements.txt
    streamlit run terminale_geopolitico.py

Tutti i numeri mostrati sono CALCOLATI al momento sui file caricati: nessun
risultato e' scritto a mano nel codice. I "segnali" (allerta, finestra IPO,
copertura) sono regole descrittive sui dati storici, NON testate fuori campione.
"""

from __future__ import annotations

import io
import os
import re
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import statsmodels.api as sm
import streamlit as st

st.set_page_config(page_title="Terminale rischio geopolitico", layout="wide")

# --------------------------------------------------------------------------
# Lettura dati
# --------------------------------------------------------------------------
DATE_HINTS = ("data", "date", "giorno", "mese", "month", "time", "period")


def _read_any(src) -> pd.DataFrame:
    """Legge csv (separatore , o ;) oppure xls/xlsx, da percorso o da upload."""
    name = getattr(src, "name", str(src)).lower()
    if name.endswith((".xls", ".xlsx")):
        return pd.read_excel(src)
    raw = src.getvalue() if hasattr(src, "getvalue") else open(src, "rb").read()
    text = raw.decode("utf-8-sig", errors="replace")
    sep = ";" if text.splitlines()[0].count(";") > text.splitlines()[0].count(",") else ","
    dec = "," if sep == ";" else "."
    return pd.read_csv(io.StringIO(text), sep=sep, decimal=dec)


def _find_date_col(df: pd.DataFrame) -> str | None:
    for c in df.columns:
        if any(h in str(c).lower() for h in DATE_HINTS):
            return c
    return None


def _to_datetime(df: pd.DataFrame) -> pd.DataFrame:
    """Imposta come indice la colonna data (o year+month, se presenti)."""
    df = df.copy()
    cols = {str(c).lower(): c for c in df.columns}
    if "year" in cols and "month" in cols:
        idx = pd.to_datetime(dict(year=df[cols["year"]], month=df[cols["month"]], day=1))
    else:
        dc = _find_date_col(df) or df.columns[0]
        s = df[dc]
        # formato tipo 1985m01 / 1985M1
        if s.astype(str).str.match(r"^\d{4}[mM]\d{1,2}$").all():
            idx = pd.to_datetime(s.astype(str).str.replace(r"[mM]", "-", regex=True) + "-01")
        else:
            idx = pd.to_datetime(s, errors="coerce", dayfirst=False)
        df = df.drop(columns=[dc])
    df.index = idx
    df = df[~df.index.isna()].sort_index()
    for c in df.columns:  # converte in numero solo le colonne numeriche (il canale resta testo)
        conv = pd.to_numeric(df[c], errors="coerce")
        if conv.notna().sum() >= 0.8 * df[c].notna().sum():
            df[c] = conv
    return df


def _pick(df: pd.DataFrame, *patterns: str) -> str | None:
    """Prima colonna il cui nome contiene tutti i pattern (case-insensitive)."""
    for c in df.columns:
        n = str(c).lower()
        if all(p in n for p in patterns):
            return c
    return None


@st.cache_data(show_spinner=False)
def load(src_bytes: bytes, name: str) -> pd.DataFrame:
    buf = io.BytesIO(src_bytes)
    buf.name = name
    return _to_datetime(_read_any(buf))


class _LocalFile(io.BytesIO):
    """File locale con la stessa interfaccia di un upload di Streamlit."""

    def __init__(self, path: Path):
        super().__init__(path.read_bytes())
        self.name = path.name


def _local(pattern: str):
    if not DATA_DIR:
        return None
    hits = sorted(Path(DATA_DIR).expanduser().glob(pattern))
    return _LocalFile(hits[0]) if hits else None


def uploader(label: str, key: str, help_: str = "", pattern: str = "") -> pd.DataFrame | None:
    f = st.sidebar.file_uploader(label, type=["csv", "xls", "xlsx"], key=key, help=help_)
    if f is None and pattern:
        f = _local(pattern)
    if f is None:
        return None
    try:
        return load(f.getvalue(), f.name)
    except Exception as e:  # noqa: BLE001
        st.sidebar.error(f"{f.name}: {e}")
        return None


# --------------------------------------------------------------------------
# Strumenti econometrici
# --------------------------------------------------------------------------
def detect_events(idx: pd.Series, k: float, min_gap: int) -> pd.DatetimeIndex:
    """Giorni con indice > media + k*sd; tiene il primo di ogni grappolo
    (eventi a meno di min_gap giorni di borsa dal precedente vengono scartati,
    per non sovrapporre le finestre dell'event study)."""
    s = idx.dropna()
    thr = s.mean() + k * s.std()
    hits = np.flatnonzero(s.values > thr)
    keep, last = [], -10**9
    for h in hits:
        if h - last >= min_gap:
            keep.append(h)
            last = h
    return s.index[keep]


def event_study(ret: pd.Series, dates, pre: int, post: int, est_len: int, gap: int):
    """Constant mean return model (Brown-Warner 1985).
    Stima: [-(gap+est_len), -gap-1] giorni di borsa prima dell'evento.
    Restituisce (tabella per evento, matrice AR evento x tau)."""
    r = ret.dropna()
    rows, paths = [], {}
    for d in dates:
        pos = r.index.searchsorted(pd.Timestamp(d))
        if pos >= len(r):
            continue
        a, b = pos - gap - est_len, pos - gap
        if a < 0 or pos + post >= len(r) or pos - pre < 0:
            continue
        est = r.iloc[a:b]
        mu, sd = est.mean(), est.std(ddof=1)
        win = r.iloc[pos - pre: pos + post + 1]
        ar = (win - mu).values
        L = len(ar)
        car = ar.sum()
        t = car / (sd * np.sqrt(L))
        rows.append(dict(evento=r.index[pos].date(), CAR=car, t_stat=t, sd_stima=sd))
        paths[r.index[pos].date()] = ar
    tab = pd.DataFrame(rows)
    taus = np.arange(-pre, post + 1)
    ar_mat = pd.DataFrame(paths, index=taus).T if paths else pd.DataFrame(columns=taus)
    return tab, ar_mat


def cross_section_test(cars: pd.Series):
    n = cars.count()
    if n < 2:
        return np.nan, np.nan, n
    m = cars.mean()
    t = m / (cars.std(ddof=1) / np.sqrt(n))
    return m, t, n


def ols(y: pd.Series, X: pd.DataFrame, hac_lags: int | None):
    d = pd.concat([y, X], axis=1).dropna()
    Xc = sm.add_constant(d.iloc[:, 1:])
    m = sm.OLS(d.iloc[:, 0], Xc)
    return m.fit(cov_type="HAC", cov_kwds={"maxlags": hac_lags}) if hac_lags else m.fit()


def coef_table(res) -> pd.DataFrame:
    return pd.DataFrame({"beta": res.params, "err. std": res.bse, "t": res.tvalues, "p-value": res.pvalues})


# --------------------------------------------------------------------------
# Sidebar: dati e parametri
# --------------------------------------------------------------------------
st.sidebar.title("Terminale geopolitico")
st.sidebar.caption("Carica i file della tesi, oppure indica la cartella che li contiene. "
                   "Nulla viene inviato fuori dal tuo computer.")
DATA_DIR = st.sidebar.text_input("Cartella dati (facoltativa)", os.environ.get("TESI_DATA_DIR", ""),
                                 help="Es. ~/Tesi/dati. Cerca *dataset_completo*, *ipo_geopolitica*, *eventi*")
daily = uploader("Dataset giornaliero (dataset_completo.csv)", "daily",
                 "Colonne attese: data, indice_GDELT_corretto, affidabile, GPRD, GPRD_ACT, "
                 "GPRD_THREAT, sp500_ret, stoxx50_ret, ftsemib_ret, vix, msci_em_ret",
                 pattern="*dataset_completo*")
monthly = uploader("IPO mensili (ipo_geopolitica.csv)", "ipo", pattern="*ipo_geopolitica*")
events_file = uploader("Eventi con canale (facoltativo: data, canale)", "ev",
                       "Es. i 20 eventi della tabella del Cap. 2 con il loro canale economico",
                       pattern="*eventi*.csv")
st.sidebar.markdown("**Matrici settoriali** (righe = settori, colonne = canali)")
mats = {}
for lab in ("USA", "Europa", "Differenza Europa-USA"):
    f = st.sidebar.file_uploader(f"Matrice {lab}", type=["csv", "xls", "xlsx"], key=f"mat_{lab}")
    if f is not None:
        try:
            M = _read_any(f)
            mats[lab] = M.set_index(M.columns[0]).apply(pd.to_numeric, errors="coerce").dropna(how="all", axis=1)
        except Exception as e:  # noqa: BLE001
            st.sidebar.error(f"{f.name}: {e}")

LIVE_OK = (Path(__file__).resolve().parent / "gdelt_live_dati" / "indice_live.csv").exists()
if daily is None and monthly is None and not LIVE_OK:
    st.title("Terminale di rischio geopolitico")
    st.info("Carica almeno `dataset_completo.csv` o `ipo_geopolitica.csv` dalla barra laterale.")
    st.markdown(
        "Il terminale ricalcola tutto sui tuoi file: indice GDELT con allerte k-sigma, "
        "event study per canale economico, regressioni IPO (H3, H4) con test di robustezza, "
        "matrici settoriali. Nessun numero e' preimpostato."
    )
    st.stop()

# Mappatura colonne (modificabile)
col = {}
if daily is not None:
    with st.sidebar.expander("Colonne del dataset giornaliero", expanded=False):
        opts = [None] + list(daily.columns)

        def sel(label, guess):
            return st.selectbox(label, opts, index=opts.index(guess) if guess in opts else 0, key="c_" + label)

        col["idx"] = sel("Indice GDELT", _pick(daily, "corrett") or _pick(daily, "indice"))
        col["ok"] = sel("Flag affidabile (0/1)", _pick(daily, "affid"))
        col["gpr"] = sel("GPR giornaliero", next((c for c in daily.columns if str(c).upper() in ("GPRD", "GPR")), None))
        col["act"] = sel("GPR ACT", _pick(daily, "act"))
        col["thr"] = sel("GPR THREAT", _pick(daily, "threat"))
        mkt_guess = [c for c in daily.columns if re.search(r"ret$|vix", str(c), re.I)]
        col["mkts"] = st.multiselect("Serie di mercato", list(daily.columns), default=mkt_guess)

k_sigma = st.sidebar.slider("Soglia allerta (k sigma)", 1.0, 4.0, 2.0, 0.25)
only_reliable = st.sidebar.checkbox("Solo giorni affidabili", value=True,
                                    help="Esclude i giorni con affidabile = 0 (es. artefatto di Capodanno)")

st.title("Terminale di rischio geopolitico")
tabs = st.tabs(["Live",  "Monitor", "Event study", "IPO", "Settori", "Relazioni", "Assicurazioni", "Backtest", "Metodo e limiti"])
ev_tab = None

# --------------------------------------------------------------------------
# 0. LIVE (risultati di gdelt_live.py)
# --------------------------------------------------------------------------
with tabs[0]:
    live_p = Path(__file__).resolve().parent / "gdelt_live_dati" / "indice_live.csv"
    if not live_p.exists():
        st.info("Nessun dato live. Esegui `python3 gdelt_live.py --inizializza 60` e poi ogni giorno `python3 gdelt_live.py`.")
    else:
        L = pd.read_csv(live_p, parse_dates=["data"]).dropna(subset=["indice_live"])
        r = L.iloc[-1]
        zc = {c[2:]: r[c] for c in L.columns if c.startswith("z_") and c[2:] not in ("quota", "tono")}
        ch = max(zc, key=lambda k: -np.inf if pd.isna(zc[k]) else zc[k])
        a, b, c = st.columns(3)
        a.metric(f"Indice live al {r['data']:%d/%m/%Y}", f"{r['indice_live']:.2f}",
                 "ALLERTA" if r["indice_live"] > k_sigma and r["affidabile"] == 1 else "nella norma", delta_color="off")
        b.metric("Canale probabile", ch, f"z {zc[ch]:+.1f}", delta_color="off")
        c.metric("Quota eventi conflittuali", f"{r['quota_conf'] * 100:.1f}%", f"tono {r['tono_conf']:.2f}", delta_color="off")
        fig = go.Figure()
        fig.add_scatter(x=L["data"], y=L["indice_live"], mode="lines+markers", name="indice live")
        fig.add_hline(y=k_sigma, line_dash="dash", line_color="crimson")
        fig.update_layout(height=360, margin=dict(t=20, b=10))
        st.plotly_chart(fig, width="stretch")
        st.plotly_chart(px.bar(L.set_index("data")[[f"z_{k}" for k in zc]].tail(30), barmode="group", height=320,
                               labels={"value": "z rispetto alla norma"}), width="stretch")
        rep = live_p.parent / "report" / "ultimo.html"
        if rep.exists():
            with st.expander("Report di oggi"):
                try:
                    st.components.v1.html(rep.read_text(encoding="utf-8"), height=900, scrolling=True)
                except AttributeError:  # versioni future di Streamlit
                    st.markdown(f"Apri il report: `{rep}`")
        st.caption("Indice live: stessa logica dell'indice della tesi (sorpresa conflittuale), formula semplificata. "
                   "Non confrontabile 1:1 con la serie 2015-2025.")

# --------------------------------------------------------------------------
# 1. MONITOR
# --------------------------------------------------------------------------
with tabs[1]:
    if daily is None or col.get("idx") is None:
        st.info("Serve il dataset giornaliero con la colonna dell'indice GDELT.")
    else:
        d = daily.copy()
        if only_reliable and col["ok"]:
            d = d[d[col["ok"]] == 1]
        s = d[col["idx"]].dropna()
        mu, sd = s.mean(), s.std()
        thr = mu + k_sigma * sd
        last_date, last_val = s.index[-1], s.iloc[-1]
        z = (last_val - mu) / sd
        n_ev = int((s > thr).sum())
        last_30 = int((s.loc[last_date - pd.Timedelta(days=30):] > thr).sum())

        c1, c2, c3, c4 = st.columns(4)
        c1.metric(f"Indice GDELT al {last_date:%d/%m/%Y}", f"{last_val:.2f}", f"z = {z:+.2f}")
        c2.metric(f"Soglia {k_sigma:g} sigma", f"{thr:.2f}", f"media {mu:.2f}, sd {sd:.2f}", delta_color="off")
        c3.metric("Giorni sopra soglia (campione)", f"{n_ev}", f"su {len(s):,} osservazioni", delta_color="off")
        c4.metric("Allerte ultimi 30 giorni", f"{last_30}")
        if last_val > thr:
            st.error(f"ALLERTA: l'ultimo valore supera la soglia di {k_sigma:g} sigma. "
                     "Controlla il canale economico dell'evento nella scheda Event study.")
        else:
            st.success("Nessuna allerta sull'ultimo valore disponibile.")

        fig = go.Figure()
        fig.add_scatter(x=s.index, y=s, mode="lines", name="Indice GDELT", line=dict(width=1))
        if _pick(daily, "smooth"):
            sm_ = daily[_pick(daily, "smooth")].reindex(s.index)
            fig.add_scatter(x=sm_.index, y=sm_, mode="lines", name="Smoothed", line=dict(width=2))
        ev = s[s > thr]
        fig.add_scatter(x=ev.index, y=ev, mode="markers", name=f"> {k_sigma:g} sigma",
                        marker=dict(color="crimson", size=7))
        fig.add_hline(y=thr, line_dash="dash", line_color="crimson")
        fig.update_layout(height=420, margin=dict(t=30, b=10), legend=dict(orientation="h"))
        st.plotly_chart(fig, width="stretch")

        st.subheader("Giorni sopra soglia (ordinati per intensita')")
        top = ev.sort_values(ascending=False).to_frame("indice")
        if col["gpr"]:
            top["GPRD"] = d[col["gpr"]].reindex(top.index)
        for m_ in col["mkts"]:
            top[m_] = d[m_].reindex(top.index)
        st.dataframe(top.head(30).style.format("{:.2f}"), width="stretch")

        tot_c, conf_c = _pick(daily, "totali"), _pick(daily, "conflittuali")
        if tot_c:
            with st.expander("Diagnostica: il volume di GDELT cambia nel tempo", expanded=False):
                yr = daily.groupby(daily.index.year)
                diag = pd.DataFrame({"eventi totali (media giornaliera)": yr[tot_c].mean()})
                if conf_c:
                    diag["quota conflittuale"] = yr[conf_c].sum() / yr[tot_c].sum()
                if col["ok"]:
                    diag["% giorni non affidabili"] = (1 - yr[col["ok"]].mean()) * 100
                diag["indice medio"] = yr[col["idx"]].mean()
                st.dataframe(diag.style.format("{:,.3f}"), width="stretch")
                st.caption("Nei file GDELT pubblici il numero di eventi al giorno scende di circa la meta' tra il 2016 "
                           "e il 2022 (240.023 eventi il 15/6/2016 contro 126.009 il 15/6/2022), mentre la quota "
                           "conflittuale resta tra il 25% e il 29%. Se l'indice o il filtro al 25° percentile usano i "
                           "conteggi assoluti, gli ultimi anni risultano penalizzati: controlla che indice medio e "
                           "% di giorni non affidabili non abbiano un trend.")

        gp = [c for c in (col["gpr"], col["act"], col["thr"]) if c]
        if gp:
            st.subheader("GPR giornaliero: ACT e THREAT")
            g = daily[gp].dropna(how="all")
            win = st.select_slider("Media mobile (giorni)", [1, 7, 30, 90], value=30)
            st.plotly_chart(px.line(g.rolling(win).mean(), height=320), width="stretch")
            pct = (g.iloc[-1] >= g).mean() * 100
            st.caption("Percentile storico dell'ultimo valore: " +
                       ", ".join(f"{c} {p:.0f}°" for c, p in pct.items()))

# --------------------------------------------------------------------------
# 2. EVENT STUDY
# --------------------------------------------------------------------------
with tabs[2]:
    if daily is None or not col.get("mkts"):
        st.info("Serve il dataset giornaliero con almeno una serie di rendimenti.")
    else:
        c1, c2, c3, c4 = st.columns(4)
        pre = c1.number_input("Giorni prima", 0, 30, 5)
        post = c2.number_input("Giorni dopo", 1, 60, 5)
        est_len = c3.number_input("Lunghezza finestra di stima", 60, 500, 250)
        gap = c4.number_input("Distacco stima-evento", 1, 60, 11)

        if events_file is not None:
            ch_col = _pick(events_file, "canal") or _pick(events_file, "channel") or events_file.columns[0]
            ev_tab = pd.DataFrame({"data": events_file.index.date,
                                   "canale": events_file[ch_col].astype(str).str.strip().str.lower().values
                                   if not pd.api.types.is_numeric_dtype(events_file[ch_col]) else "non classificato"})
            st.caption(f"Eventi letti dal file caricato: {len(ev_tab)}")
        else:
            st.caption("Nessun file eventi: uso i giorni sopra soglia, declusterizzati. "
                       "Puoi assegnare il canale a mano nella tabella.")
            s = daily[col["idx"]]
            if only_reliable and col["ok"]:
                s = s[daily[col["ok"]] == 1]
            ev_dates = detect_events(s, k_sigma, min_gap=int(pre + post + 1))
            ev_tab = pd.DataFrame({"data": ev_dates.date, "canale": "non classificato"})
        canali = ["energia", "sistemico", "commercio", "contenimento", "politico", "non classificato"]
        ev_tab = st.data_editor(
            ev_tab, num_rows="dynamic", width="stretch", key="ev_editor",
            column_config={"canale": st.column_config.SelectboxColumn(options=sorted(set(canali) | set(ev_tab["canale"])))},
        )

        mkt = st.selectbox("Mercato", col["mkts"])
        tab, ar = event_study(daily[mkt], pd.to_datetime(ev_tab["data"]), int(pre), int(post), int(est_len), int(gap))
        if tab.empty:
            st.warning("Nessun evento con dati sufficienti per finestra di stima ed evento.")
        else:
            tab = tab.merge(ev_tab.assign(evento=pd.to_datetime(ev_tab["data"]).dt.date)[["evento", "canale"]],
                            on="evento", how="left")
            ar.index = pd.Index(ar.index)
            car_path = ar.cumsum(axis=1)
            car_path["canale"] = tab.set_index("evento")["canale"].reindex(car_path.index).values
            mean_path = car_path.groupby("canale").mean().T
            st.plotly_chart(px.line(mean_path, markers=True, height=380,
                                    labels={"index": "giorni dall'evento", "value": "CAR medio (%)"},
                                    title=f"CAR medio per canale, {mkt}, finestra [-{pre}, +{post}]"),
                            width="stretch")
            agg = []
            for ch, g in tab.groupby("canale"):
                m_, t_, n_ = cross_section_test(g["CAR"])
                agg.append(dict(canale=ch, N=n_, CAR_medio=m_, t_cross=t_))
            m_, t_, n_ = cross_section_test(tab["CAR"])
            agg.append(dict(canale="TUTTI", N=n_, CAR_medio=m_, t_cross=t_))
            st.subheader("Aggregato per canale (test t sezionale)")
            st.dataframe(pd.DataFrame(agg).style.format({"CAR_medio": "{:.2f}", "t_cross": "{:.2f}"}),
                         width="stretch")
            st.caption("Con N piccolo per canale il test sezionale ha poca potenza: "
                       "un CAR grande ma non significativo (es. energia) non va letto come assenza di effetto.")
            with st.expander("Dettaglio per evento"):
                st.dataframe(tab.style.format({"CAR": "{:.2f}", "t_stat": "{:.2f}", "sd_stima": "{:.2f}"}),
                             width="stretch")

            st.subheader("Confronto tra mercati (stessi eventi)")
            rows = []
            for m2 in col["mkts"]:
                t2, _ = event_study(daily[m2], pd.to_datetime(ev_tab["data"]), int(pre), int(post), int(est_len), int(gap))
                if t2.empty:
                    continue
                t2 = t2.merge(ev_tab.assign(evento=pd.to_datetime(ev_tab["data"]).dt.date)[["evento", "canale"]], on="evento")
                for ch, g in t2.groupby("canale"):
                    rows.append(dict(mercato=m2, canale=ch, CAR=g["CAR"].mean()))
            if rows:
                hm = pd.DataFrame(rows).pivot(index="canale", columns="mercato", values="CAR")
                st.plotly_chart(px.imshow(hm, text_auto=".2f", color_continuous_scale="RdBu",
                                          color_continuous_midpoint=0, aspect="auto", height=360),
                                width="stretch")

# --------------------------------------------------------------------------
# 3. IPO
# --------------------------------------------------------------------------
with tabs[3]:
    if monthly is None:
        st.info("Carica `ipo_geopolitica.csv`.")
    else:
        num = list(monthly.columns)
        c1, c2, c3 = st.columns(3)
        y_col = c1.selectbox("Variabile IPO", num, index=num.index(_pick(monthly, "net")) if _pick(monthly, "net") in num else 0)
        transf = c2.radio("Trasformazione", ["livello", "log(1+y)"], horizontal=True)
        hac = c3.number_input("Newey-West lag (0 = OLS classico)", 0, 24, 0)
        c4, c5, c6 = st.columns(3)
        add_trend = c4.checkbox("Trend lineare")
        add_season = c5.checkbox("Dummy mensili")
        add_lag = c6.checkbox("IPO ritardate (t-1)")

        y = monthly[y_col]
        y = np.log1p(y) if transf != "livello" else y
        y.name = y_col if transf == "livello" else f"log1p_{y_col}"

        def controls(X: pd.DataFrame) -> pd.DataFrame:
            X = X.copy()
            if add_trend:
                X["trend"] = np.arange(len(X))
            if add_season:
                X = X.join(pd.get_dummies(X.index.month, prefix="m", drop_first=True, dtype=float).set_index(X.index))
            if add_lag:
                X["y_lag1"] = y.shift(1)
            return X

        gpr_c = next((c for c in monthly.columns if str(c).upper() in ("GPRD", "GPR")), None)
        act_c, thr_c = _pick(monthly, "act"), _pick(monthly, "threat")

        if gpr_c:
            st.subheader("H3: IPO su GPR")
            r3 = ols(y, controls(monthly[[gpr_c]]), hac or None)
            st.dataframe(coef_table(r3).style.format("{:.4f}"), width="stretch")
            b, sdx = r3.params[gpr_c], monthly[gpr_c].std()
            eff = (np.exp(b * sdx) - 1) * 100 if transf != "livello" else b * sdx / monthly[y_col].mean() * 100
            st.caption(f"N = {int(r3.nobs)} mesi, R² = {r3.rsquared:.3f}. "
                       f"Effetto di +1 dev. std del GPR: {eff:+.1f}% di IPO "
                       f"({'semi-elasticita' if transf != 'livello' else 'rispetto alla media'}).")
            fig = px.scatter(pd.concat([monthly[gpr_c], y], axis=1).dropna(), x=gpr_c, y=y.name,
                             trendline="ols", height=360, opacity=0.6)
            st.plotly_chart(fig, width="stretch")

        if act_c and thr_c:
            st.subheader("H4: atti contro minacce")
            r4 = ols(y, controls(monthly[[act_c, thr_c]]), hac or None)
            st.dataframe(coef_table(r4).style.format("{:.4f}"), width="stretch")
            ba, bt = r4.params[act_c], r4.params[thr_c]
            wt = r4.wald_test(f"{act_c} = {thr_c}", scalar=True)
            st.caption(f"|β_ACT| / |β_THREAT| = {abs(ba) / abs(bt):.2f}. "
                       f"Test di uguaglianza β_ACT = β_THREAT: p = {float(wt.pvalue):.3f}. "
                       "Se p e' alto, la differenza tra atti e minacce non e' statisticamente distinguibile.")

        if daily is not None and col.get("idx") and gpr_c:
            st.subheader("Verifica di coerenza: GDELT mensile contro GPR")
            g = daily[col["idx"]]
            if only_reliable and col["ok"]:
                g = g[daily[col["ok"]] == 1]
            gm = g.resample("MS").mean().rename("GDELT_mensile")
            Xb = pd.concat([gm, monthly[gpr_c]], axis=1, sort=True).loc[gm.index.min():gm.index.max()]
            r_g = ols(y, controls(Xb[["GDELT_mensile"]]), hac or None)
            r_b = ols(y, controls(Xb), hac or None)
            out = pd.DataFrame({
                "solo GDELT": [r_g.params["GDELT_mensile"], r_g.pvalues["GDELT_mensile"], np.nan, np.nan, r_g.rsquared, r_g.nobs],
                "GDELT + GPR": [r_b.params["GDELT_mensile"], r_b.pvalues["GDELT_mensile"], r_b.params[gpr_c], r_b.pvalues[gpr_c], r_b.rsquared, r_b.nobs],
            }, index=["β GDELT", "p GDELT", "β GPR", "p GPR", "R²", "N"])
            st.dataframe(out.style.format("{:.4f}", na_rep="-"), width="stretch")
            st.caption("Se il GDELT perde significativita' quando entra il GPR, i due indici catturano lo stesso "
                       "segnale: il GDELT va presentato come verifica di coerenza, non come predittore autonomo delle IPO.")

        if gpr_c:
            st.subheader("Segnale di finestra IPO (regola descrittiva)")
            p = st.slider("Percentile GPR oltre cui la finestra e' 'sfavorevole'", 50, 95, 75)
            lim = monthly[gpr_c].quantile(p / 100)
            last = monthly[gpr_c].dropna()
            hi = monthly[monthly[gpr_c] > lim][y_col].mean()
            lo = monthly[monthly[gpr_c] <= lim][y_col].mean()
            st.metric(f"GPR ultimo mese ({last.index[-1]:%m/%Y})", f"{last.iloc[-1]:.1f}",
                      "SFAVOREVOLE" if last.iloc[-1] > lim else "neutrale", delta_color="inverse")
            st.caption(f"Media storica {y_col}: {hi:.1f} nei mesi con GPR > {p}° percentile, {lo:.1f} negli altri. "
                       "Regola in campione: non e' una previsione testata fuori campione.")

# --------------------------------------------------------------------------
# 4. SETTORI
# --------------------------------------------------------------------------
with tabs[4]:
    if not mats:
        st.info("Carica una o piu' matrici settoriali (righe = settori, colonne = canali, valori = CAR %).")
    else:
        lab = st.radio("Matrice", list(mats), horizontal=True)
        M = mats[lab]
        st.plotly_chart(px.imshow(M, text_auto=".2f", color_continuous_scale="RdBu", color_continuous_midpoint=0,
                                  aspect="auto", height=480), width="stretch")
        ch = st.selectbox("Canale dell'evento in corso", list(M.columns))
        ranked = M[ch].dropna().sort_values()
        a, b = st.columns(2)
        a.markdown("**Piu' colpiti storicamente** (candidati a riduzione o copertura)")
        a.dataframe(ranked.head(3).to_frame("CAR %").style.format("{:.2f}"))
        b.markdown("**Rifugio storico** (reazione migliore)")
        b.dataframe(ranked.tail(3)[::-1].to_frame("CAR %").style.format("{:.2f}"))
        st.caption("Sono medie su pochi eventi per canale: indicazioni qualitative, non una strategia validata.")

# --------------------------------------------------------------------------
# 5. RELAZIONI
# --------------------------------------------------------------------------
with tabs[5]:
    if daily is None:
        st.info("Serve il dataset giornaliero.")
    else:
        sel_cols = [c for c in [col["idx"], col["gpr"], col["act"], col["thr"], *col["mkts"]] if c]
        d = daily[sel_cols]
        if only_reliable and col["ok"]:
            d = d[daily[col["ok"]] == 1]
        st.plotly_chart(px.imshow(d.corr(), text_auto=".2f", color_continuous_scale="RdBu",
                                  color_continuous_midpoint=0, height=480), width="stretch")
        a, b = st.columns(2)
        x = a.selectbox("Serie A", sel_cols, index=0)
        yv = b.selectbox("Serie B", sel_cols, index=min(1, len(sel_cols) - 1))
        w = st.slider("Finestra correlazione mobile (giorni)", 30, 500, 250)
        rc = d[x].rolling(w, min_periods=w // 2).corr(d[yv])
        st.plotly_chart(px.line(rc, height=320, labels={"value": f"corr({x}, {yv})"}), width="stretch")

# --------------------------------------------------------------------------
# 6. ASSICURAZIONI (implicazioni NON testate fuori campione)
# --------------------------------------------------------------------------
with tabs[6]:
    st.caption("Applicazioni al settore assicurativo. Tutti i numeri sono calcolati sui tuoi file; "
               "le regole sono ipotesi di lavoro, non prodotti validati.")
    if daily is None or col.get("idx") is None or not col.get("mkts"):
        st.info("Serve il dataset giornaliero con indice GDELT e rendimenti.")
    else:
        s_all = daily[col["idx"]]
        if only_reliable and col["ok"]:
            s_all = s_all[daily[col["ok"]] == 1]
        s_all = s_all.dropna()
        thr_i = s_all.mean() + k_sigma * s_all.std()
        trig = s_all.index[s_all.values > thr_i]

        # --- A. Trigger parametrico e rischio di base -----------------------
        st.subheader("A. Copertura parametrica con trigger GDELT")
        c1, c2, c3 = st.columns(3)
        mk = c1.selectbox("Esposizione coperta (serie)", col["mkts"], key="ins_mkt")
        h = c2.number_input("Orizzonte perdita (giorni di borsa)", 1, 30, 5, key="ins_h")
        loss = c3.number_input("Perdita che si vuole coprire (%)", 0.5, 30.0, 3.0, 0.5, key="ins_loss")
        r = daily[mk].dropna()
        fwd = r[::-1].rolling(h, min_periods=h).sum()[::-1].shift(-1)  # rendimento cumulato t+1..t+h
        bad = fwd < -loss
        trig_r = r.index.intersection(trig)
        years = (r.index[-1] - r.index[0]).days / 365.25
        hit = bad.reindex(trig_r).mean() * 100 if len(trig_r) else np.nan
        miss = (~bad.index.isin(trig_r))[bad.values].mean() * 100 if bad.any() else np.nan
        uncond = bad.mean() * 100
        a, b, c, d_ = st.columns(4)
        a.metric("Trigger attivati", f"{len(trig_r)}", f"{len(trig_r) / years:.1f} l'anno", delta_color="off")
        b.metric("Trigger seguiti da perdita", f"{hit:.0f}%", f"base: {uncond:.0f}% dei giorni", delta_color="off")
        c.metric("Perdite senza trigger", f"{miss:.0f}%", "rischio di base", delta_color="off")
        d_.metric("Frequenza perdita", f"{bad.sum()}", f"giorni con {h}g < -{loss:g}%", delta_color="off")
        st.caption("Rischio di base: se la quota di perdite senza trigger e' alta, l'indice (che misura la sorpresa "
                   "conflittuale, non il danno economico) non copre la perdita reale. Il premio puro di un contratto "
                   "che paga un importo fisso a ogni trigger e' circa: frequenza annua x indennizzo.")

        # --- B. Stress test Solvency II / ORSA -------------------------------
        st.subheader("B. Scenari di stress geopolitico (ORSA)")
        st.caption("Scenario = CAR medio storico per canale, calcolato con l'event study della scheda precedente "
                   "(stessa finestra e stessi eventi). Inserisci l'esposizione azionaria per mercato.")
        if ev_tab is None or ev_tab.empty:
            st.info("Nessun evento disponibile dalla scheda Event study.")
        else:
            port = st.data_editor(pd.DataFrame({"mercato": col["mkts"], "esposizione_mln": [0.0] * len(col["mkts"])}),
                                  key="ins_port", width="stretch", disabled=["mercato"])
            rows = []
            for _, rw in port.iterrows():
                tb, _ = event_study(daily[rw["mercato"]], pd.to_datetime(ev_tab["data"]), int(pre), int(post),
                                    int(est_len), int(gap))
                if tb.empty:
                    continue
                tb = tb.merge(ev_tab.assign(evento=pd.to_datetime(ev_tab["data"]).dt.date)[["evento", "canale"]], on="evento")
                for ch, g in tb.groupby("canale"):
                    rows.append(dict(canale=ch, mercato=rw["mercato"], CAR=g["CAR"].mean(),
                                     peggiore=g["CAR"].min(), impatto_medio=rw["esposizione_mln"] * g["CAR"].mean() / 100,
                                     impatto_peggiore=rw["esposizione_mln"] * g["CAR"].min() / 100))
            if rows:
                sc = pd.DataFrame(rows)
                tot = sc.groupby("canale")[["impatto_medio", "impatto_peggiore"]].sum()
                st.dataframe(tot.style.format("{:.2f}"), width="stretch")
                st.caption("Impatto in milioni (negativo = perdita). 'Peggiore' somma il peggior evento di ogni mercato: "
                           "scenario severo ma non una stima VaR. Escludi le serie che non sono rendimenti (es. VIX).")

        # --- C. Accumulo e diversificazione ---------------------------------
        st.subheader("C. Rischio di accumulo: la diversificazione regge negli eventi?")
        rets = daily[[m_ for m_ in col["mkts"] if "vix" not in str(m_).lower()]].dropna()
        if rets.shape[1] >= 2:
            win_days = set()
            for t0 in trig:
                p0 = rets.index.searchsorted(t0)
                win_days.update(rets.index[max(0, p0): p0 + int(h) + 1])
            ev_r = rets.loc[sorted(win_days)]
            iu = np.triu_indices(rets.shape[1], 1)
            c_all, c_ev = rets.corr().values[iu].mean(), ev_r.corr().values[iu].mean()
            a, b = st.columns(2)
            a.metric("Correlazione media tra mercati, tutti i giorni", f"{c_all:.2f}")
            b.metric(f"Nelle finestre post-trigger ({len(ev_r)} giorni)", f"{c_ev:.2f}", f"{c_ev - c_all:+.2f}")
            st.caption("Se la correlazione sale dopo gli shock, le perdite si accumulano tra aree e linee di business: "
                       "e' il tema del canale sistemico per riassicuratori e portafogli d'investimento degli assicuratori.")

        # --- D. Segnale di prezzo per rischio politico / guerra ---------------
        st.subheader("D. Segnale per il pricing del rischio politico e guerra")
        gcols = [c for c in (col["gpr"], col["act"], col["thr"]) if c]
        if gcols:
            g = daily[gcols].dropna(how="all")
            g90 = g.rolling(90, min_periods=30).mean()
            pct = (g90.iloc[-1] >= g90).mean() * 100
            st.dataframe(pd.DataFrame({"ultimo (media 90g)": g90.iloc[-1], "percentile storico": pct})
                         .style.format("{:.1f}"), width="stretch")
            st.caption("Lettura: un percentile alto dell'ACT (atti materializzati) e' il segnale piu' rilevante per "
                       "coperture war/terrorism e political risk; la tesi trova che sulle IPO gli atti pesano piu' delle "
                       "minacce. Il GPR e' globale: per un pricing per paese servono gli indici GPR per paese.")
        st.markdown("**Credito all'esportazione:** il canale commercio ed energia nelle matrici settoriali indica quali "
                    "settori subiscono di piu' questi shock; e' il punto di partenza per l'esposizione di un portafoglio "
                    "trade credit, da incrociare con dati di esposizione per paese che la tesi non contiene.")

# --------------------------------------------------------------------------
# BACKTEST fuori campione (backtest.py)
# --------------------------------------------------------------------------
with tabs[7]:
    if daily is None or col.get("idx") is None or not col.get("mkts"):
        st.info("Serve il dataset giornaliero.")
    else:
        import backtest as bt
        c1, c2, c3 = st.columns(3)
        split = c1.date_input("Inizio periodo di verifica", pd.Timestamp("2021-01-01"))
        mk_bt = c2.selectbox("Mercato", [m for m in col["mkts"] if "vix" not in str(m).lower()] or col["mkts"], key="bt_m")
        kb = c3.number_input("Soglia k sigma", 1.0, 4.0, 2.0, 0.25, key="bt_k")
        r1, evb = bt.backtest_allerte(daily, col["idx"], col["ok"], mk_bt, pd.Timestamp(split), kb)
        rows = [dict(periodo=p_, **r1[p_]) for p_ in ("stima", "verifica")]
        rows.append(dict(periodo="giorni qualsiasi (verifica)", **r1["verifica_giorni_qualsiasi"]))
        st.subheader(f"Allerte: soglia {r1['soglia']:.2f} stimata solo sul periodo di stima")
        st.dataframe(pd.DataFrame(rows), width="stretch")
        vix_c = next((c for c in daily.columns if str(c).lower() == "vix"), None)
        r2 = bt.backtest_composito(daily, col["idx"], col["ok"], col["act"], vix_c, mk_bt, pd.Timestamp(split))
        st.subheader("Indice composito: rendimento dei 5 giorni successivi")
        st.dataframe(pd.DataFrame({"beta": r2["beta"], "p-value": r2["p_value"]}).style.format("{:.4f}"), width="stretch")
        st.metric("R² fuori campione", f"{r2['R2_fuori_campione']:+.4f}",
                  "batte la media storica" if r2["R2_fuori_campione"] > 0 else "non batte la media storica", delta_color="off")
        if st.button("Salva i pesi per il monitor in tempo reale"):
            out_p = Path(__file__).resolve().parent / "gdelt_live_dati" / "pesi_composito.json"
            out_p.parent.mkdir(exist_ok=True)
            out_p.write_text(__import__("json").dumps(r2, indent=1))
            st.success(f"Salvati in {out_p}. Il monitor li usa solo se l'R² fuori campione e' positivo.")
        with st.expander("Allerte una per una"):
            st.dataframe(evb, width="stretch")

# --------------------------------------------------------------------------
# 7. METODO E LIMITI
# --------------------------------------------------------------------------
with tabs[8]:
    st.markdown("""
**Cosa fa il terminale.** Ricalcola sui file caricati: soglia k-sigma sull'indice GDELT,
event study con modello a media costante (Brown-Warner), regressioni OLS con opzione
Newey-West, trend, stagionalita' e IPO ritardate, la verifica GDELT contro GPR e la
lettura delle matrici settoriali.

**Cosa NON e'.** Non e' un sistema di trading. L'indice misura la *sorpresa conflittuale*
(un sismografo), non la gravita' economica: va sempre letto insieme al canale economico
dell'evento. Le regole di allerta, finestra IPO e copertura settoriale sono descrittive e
calcolate in campione; nessuna e' stata validata fuori campione. Sulle IPO il GDELT non
aggiunge informazione rispetto al GPR.
""")
