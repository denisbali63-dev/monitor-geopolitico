"""
PIATTAFORMA DI RISCHIO GEOPOLITICO  -  interfaccia web (Streamlit)
=================================================================
Legge i dati prodotti da gdelt_realtime.py (in locale o, online, dal ramo `dati`
del repository GitHub aggiornato ogni 15 minuti da GitHub Actions) e mostra:
panorama, mappa, notizie, stretti marittimi, mercati, allerte e metodo.

In locale:   streamlit run piattaforma.py
Online:      Streamlit Community Cloud (gratis), vedi PIATTAFORMA_ONLINE.md.
             Impostare il segreto DATI_URL, es.
             https://raw.githubusercontent.com/<utente>/monitor-geopolitico/dati/gdelt_live_dati/realtime/
"""

from __future__ import annotations

import io
import json
import os
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from gdelt_live import ESITI_TESI
from gdelt_realtime import GRUPPI_MERCATI, GRUPPO_DI, LINEE_ASSIC, MERCATI, PANIERI, STRETTI

st.set_page_config(page_title="Rischio geopolitico live", layout="wide", page_icon="🌍")

LOCALE = Path(__file__).resolve().parent / "gdelt_live_dati" / "realtime"
try:
    DATI_URL = st.secrets.get("DATI_URL", os.environ.get("DATI_URL", ""))
except Exception:  # noqa: BLE001  (nessun file secrets in locale)
    DATI_URL = os.environ.get("DATI_URL", "")
COLORI_STATO = {"CONFERMATA": "#990f3d", "NOTIZIA": "#c2410c", "MERCATO SENZA NOTIZIA": "#7c3aed", "NORMALE": "#0d7680"}


@st.cache_data(ttl=120, show_spinner=False)
def leggi(nome: str) -> bytes | None:
    try:
        if DATI_URL:
            req = urllib.request.Request(DATI_URL.rstrip("/") + "/" + nome, headers={"User-Agent": "piattaforma"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read()
        p = LOCALE / nome
        return p.read_bytes() if p.exists() else None
    except Exception:  # noqa: BLE001
        return None


def csv(nome: str) -> pd.DataFrame:
    b = leggi(nome)
    return pd.read_csv(io.BytesIO(b), dtype={"ts": str, "slot": str}) if b else pd.DataFrame()


def fmt(v, d=2, segno=True) -> str:
    try:
        return "n.d." if v is None or np.isnan(v) else (f"{v:+.{d}f}" if segno else f"{v:.{d}f}")
    except TypeError:
        return str(v)


COL_LIV = {"alto": "#990f3d", "attenzione": "#c2410c", "normale": "#0d7680", "n.d.": "#777"}


def assicurazioni_tab(S: dict, g: dict, storia: pd.DataFrame, merc_st: pd.DataFrame, feed: pd.DataFrame) -> None:
    A = S.get("assicurazioni")
    if not A:
        st.info("Il lato assicurativo compare dal prossimo ciclo del monitor aggiornato.")
        return
    st.markdown("**Livello di attenzione per linea di business.** Ogni linea ha un indicatore guida, calcolato sulle "
                "notizie GDELT e sui mercati come z rispetto alla norma: normale sotto 1, attenzione tra 1 e 2, alto sopra 2.")
    L = pd.DataFrame(A["linee"])
    cols = st.columns(len(L))
    for c_, (_, r) in zip(cols, L.iterrows()):
        c_.markdown(f"<div style='border-left:6px solid {COL_LIV.get(r['livello'], '#777')};padding:4px 8px;min-height:92px'>"
                    f"<small>{r['linea']}</small><br><b style='color:{COL_LIV.get(r['livello'], '#777')}'>"
                    f"{r['livello'].upper()}</b><br><small>z {fmt(r['z'], 1)}</small></div>", unsafe_allow_html=True)
    if A.get("accumulo"):
        st.warning("Rischio di accumulo: piu' regioni sono sopra la norma insieme (" + ", ".join(A["regioni_sopra_2"]) +
                   "). Sinistri in linee diverse possono arrivare dallo stesso evento.")
    with st.expander("Indicatori e cosa controllare, linea per linea", expanded=True):
        for _, r in L.iterrows():
            st.markdown(f"**{r['linea']}** · {r['livello']} · {r['indicatore']}  \n{r['cosa_controllare']}")

    a, b = st.columns(2)
    pan = A.get("panieri") or {}
    if pan:
        P = pd.DataFrame(pan).T
        a.plotly_chart(px.bar(P["relativo_giorno"].astype(float).sort_values(), orientation="h", height=240,
                              labels={"value": "punti rispetto al mercato", "index": ""},
                              title="Assicuratori oggi, rispetto al mercato").update_layout(showlegend=False,
                                                                                             margin=dict(t=40, b=0)),
                       width="stretch")
    if not merc_st.empty:
        h = merc_st.pivot_table(index="ora", columns="simbolo", values="prezzo")
        h.index = pd.to_datetime(h.index)
        h = h.ffill()
        serie = {}
        for nome in ("Riassicuratori", "Assicuratori Europa", "Specialisti Lloyd's", "Assicuratori USA"):
            ss = [x for x in PANIERI[nome] if x in h]
            if ss:
                serie[nome] = (h[ss] / h[ss].bfill().iloc[0] * 100).mean(axis=1)
        if "^STOXX50E" in h:
            serie["Euro Stoxx 50"] = h["^STOXX50E"] / h["^STOXX50E"].bfill().iloc[0] * 100
        if serie:
            b.plotly_chart(px.line(pd.DataFrame(serie), height=240, labels={"value": "base 100", "ora": ""},
                                   title="Panieri assicurativi, ultime due settimane").update_layout(margin=dict(t=40, b=0)),
                           width="stretch")

    st.markdown("**Prova di un trigger parametrico.** Una polizza parametrica paga quando un indice supera una soglia, "
                "senza perizia sul danno. Qui si vede quante volte un trigger costruito sugli indicatori della piattaforma "
                "sarebbe scattato nello storico salvato.")
    if storia.empty or len(storia) < 2:
        st.info("Lo storico e' ancora troppo corto per provare un trigger.")
    else:
        cand = [c_ for c_ in storia.columns if c_ in ("indice", "pressione", "composito") or
                c_.startswith(("stretto_", "assic_", "regione_"))]
        c1, c2, c3 = st.columns(3)
        var = c1.selectbox("Indicatore", cand, index=cand.index("pressione") if "pressione" in cand else 0)
        soglia = c2.number_input("Soglia (z)", value=2.0, step=0.5)
        durata = c3.number_input("Per almeno (ore)", value=2.0, min_value=0.0, step=0.5)
        h = storia[["ora", var]].copy()
        h["ora"] = pd.to_datetime(h["ora"])
        h = h.dropna().set_index("ora")[var]
        sopra = h > soglia
        episodi, inizio = [], None
        for t, v in sopra.items():
            if v and inizio is None:
                inizio = t
            if not v and inizio is not None:
                episodi.append((inizio, t))
                inizio = None
        if inizio is not None:
            episodi.append((inizio, h.index[-1]))
        ep = [(i, f) for i, f in episodi if (f - i).total_seconds() / 3600 >= durata]
        giorni = max((h.index[-1] - h.index[0]).total_seconds() / 86400, 1 / 24)
        st.metric("Attivazioni nello storico", f"{len(ep)} in {giorni:.1f} giorni")
        fig = px.line(h, height=260, labels={"value": var, "ora": ""})
        fig.add_hline(y=soglia, line_dash="dash", line_color="#990f3d")
        for i, f in ep:
            fig.add_vrect(x0=i, x1=f, fillcolor="#990f3d", opacity=0.15, line_width=0)
        st.plotly_chart(fig.update_layout(showlegend=False, margin=dict(t=10, b=0)), width="stretch")
        st.caption("Rischio di base: il trigger misura le notizie, non il danno dell'assicurato, quindi puo' scattare "
                   "senza perdite o non scattare con perdite. Lo storico della piattaforma e' di 30 giorni: per tarare "
                   "davvero una soglia servono anni di dati (vedi backtest.py).")

    if not feed.empty:
        st.markdown("**Esposizione per paese, ultime 24 ore** (notizie geopolitiche e impatto medio): utile per controllare "
                    "l'accumulo di somme assicurate nei luoghi colpiti.")
        P = (feed.assign(paese=feed["paese"].fillna("n.d."))
             .groupby("paese").agg(notizie=("url", "count"), impatto_medio=("impatto", "mean"), regione=("regione", "first"))
             .sort_values("notizie", ascending=False).head(15).reset_index())
        st.dataframe(P, width="stretch", hide_index=True,
                     column_config={"paese": "paese (codice FIPS)",
                                    "impatto_medio": st.column_config.NumberColumn("impatto medio", format="%.1f")})


@st.fragment(run_every="5m")
def pagina() -> None:
    raw = leggi("stato.json")
    if not raw:
        st.title("Rischio geopolitico live")
        st.warning("Nessun dato ancora. Avvia `python3 gdelt_realtime.py` (in locale) oppure il workflow GitHub, "
                   "e controlla il segreto DATI_URL se la piattaforma e' online.")
        return
    S = json.loads(raw)
    g, comp = S["gdelt"], S.get("composito", {})
    feed, storia, merc_st, registro = csv("feed.csv"), csv("indice_storia.csv"), csv("mercati_storia.csv"), csv("registro_allerte.csv")
    if not feed.empty:
        for c_ in ("canali", "stretti", "titolo", "luogo"):
            feed[c_] = feed[c_].fillna("").astype(str).str.strip(",")
    stato = S["stato"]
    t_slot = datetime.strptime(str(g["ts"]), "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
    ritardo = (datetime.now(timezone.utc) - t_slot).total_seconds() / 60

    # ---------------- intestazione
    st.markdown(f"<div style='background:{COLORI_STATO.get(stato, '#333')};color:#fff;padding:14px 20px;border-radius:10px'>"
                f"<span style='font-size:28px;font-weight:800'>{stato}</span>&nbsp;&nbsp; canale piu' sopra la norma: "
                f"<b>{g['canale']}</b> · notizie fino alle {t_slot.astimezone():%H:%M} "
                f"({ritardo:.0f} min fa)</div>", unsafe_allow_html=True)
    if ritardo > 60:
        st.warning("I dati hanno piu' di un'ora: il monitor potrebbe essere fermo.")
    c = st.columns(5)
    c[0].metric("Sorpresa, ultima ora", fmt(g["indice"]), help="z-score della quota di notizie geopolitiche e del tono")
    c[1].metric("Pressione, 24 ore", fmt(g.get("pressione")), help="media dell'indice nell'ultima giornata")
    c[2].metric("Indice composito", fmt(comp.get("valore")), help=comp.get("fonte", ""))
    c[3].metric("Notizie geopolitiche, ultima ora", f"{g.get('notizie_geo', 0)} su {g.get('notizie_tot', 0)}")
    c[4].metric("De-escalation", fmt(g.get("z_deesc")), help="tregue e negoziati tra Stati, z rispetto alla norma")

    tabs = st.tabs(["Panorama", "Mappa", "Notizie", "Stretti marittimi", "Mercati", "Assicurazioni", "Allerte", "Metodo"])

    # ---------------- Panorama
    with tabs[0]:
        a, b = st.columns([3, 2])
        if not storia.empty:
            h = storia.copy()
            h["ora"] = pd.to_datetime(h["ora"])
            fig = go.Figure()
            for col_, nome, w in (("indice", "sorpresa (1 h)", 1), ("pressione", "pressione (24 h)", 3), ("composito", "composito", 1.5)):
                fig.add_scatter(x=h["ora"], y=h[col_], name=nome, mode="lines", line=dict(width=w))
            fig.add_hline(y=2, line_dash="dash", line_color="#990f3d")
            fig.update_layout(height=360, margin=dict(t=10, b=10), legend=dict(orientation="h"))
            a.plotly_chart(fig, width="stretch")
        else:
            a.info("Lo storico si riempie a ogni ciclo del monitor.")
        zc = pd.Series(g["z_canali"]).dropna().sort_values()
        b.plotly_chart(px.bar(zc, orientation="h", height=200, labels={"value": "z", "index": ""},
                              title="Canali economici").update_layout(showlegend=False, margin=dict(t=40, b=0)), width="stretch")
        zr = pd.Series(g["z_regioni"]).dropna().sort_values()
        b.plotly_chart(px.bar(zr, orientation="h", height=220, labels={"value": "z", "index": ""},
                              title="Regioni").update_layout(showlegend=False, margin=dict(t=40, b=0)), width="stretch")
        es = ESITI_TESI.get(g["canale"], {})
        st.info(f"**Se lo shock si conferma, canale {g['canale']}.** Evidenza storica: {es.get('evidenza', '')}\n\n"
                f"**Portafoglio:** {es.get('portafoglio', '')}\n\n**IPO:** {es.get('ipo', '')}\n\n"
                f"**Assicurazioni:** {es.get('assicurazioni', '')}")
        conf, anom = S.get("conferma", []), S.get("anomalie", [])
        testo_c = ("Conferma di mercato: " + "; ".join(conf) + ". ") if conf else "Nessuna conferma di mercato. "
        st.caption(testo_c + (("Movimenti anomali: " + "; ".join(anom)) if anom else ""))
        alte = [r["linea"] for r in S.get("assicurazioni", {}).get("linee", []) if r["livello"] == "alto"]
        if alte:
            st.warning("Lato assicurativo, livello alto: " + ", ".join(alte) + ". Dettagli nella scheda Assicurazioni.")

    # ---------------- Mappa
    with tabs[1]:
        if feed.empty:
            st.info("Nessuna notizia nel feed.")
        else:
            ore = st.slider("Ultime ore", 1, 24, 6)
            f = feed.copy()
            f["t"] = pd.to_datetime(f["ts"].astype(str), format="%Y%m%d%H%M%S", utc=True)
            f = f[(f["t"] >= f["t"].max() - pd.Timedelta(hours=ore)) & f["lat"].notna()]
            colore = st.radio("Colore per", ["regione", "canale principale"], horizontal=True)
            f["canale principale"] = f["canali"].fillna("").str.split(",").str[0].replace("", "altro")
            fig = px.scatter_geo(f, lat="lat", lon="lon", color=colore, size="impatto", size_max=16, hover_name="titolo",
                                 hover_data={"luogo": True, "impatto": True, "lat": False, "lon": False, colore: False},
                                 projection="natural earth", height=560)
            zs = {k: v.get("z") for k, v in g.get("stretti", {}).items()}
            fig.add_scattergeo(lat=[d["lat"] for d in STRETTI.values()], lon=[d["lon"] for d in STRETTI.values()],
                               text=[f"{k}: z {fmt(zs.get(k))}" for k in STRETTI], mode="markers+text", textposition="top center",
                               marker=dict(symbol="diamond", size=11, color="black"), name="stretti", hoverinfo="text")
            fig.update_layout(margin=dict(t=0, b=0, l=0, r=0), legend=dict(orientation="h"))
            st.plotly_chart(fig, width="stretch")
            st.caption("Punti = notizie geopolitiche (dimensione = impatto). Rombi = stretti marittimi. "
                       "Le coordinate di GDELT sono spesso il centro del paese: la mappa indica dove, non il punto esatto.")

    # ---------------- Notizie
    with tabs[2]:
        if feed.empty:
            st.info("Nessuna notizia nel feed.")
        else:
            f = feed.copy()
            f["ora"] = pd.to_datetime(f["ts"].astype(str), format="%Y%m%d%H%M%S", utc=True).dt.tz_convert(None)
            c1, c2, c3, c4 = st.columns(4)
            ch = c1.multiselect("Canale", list(g["z_canali"]))
            rg = c2.multiselect("Regione", sorted(f["regione"].dropna().unique()))
            stv = c3.multiselect("Stretto", list(STRETTI))
            imp = c4.slider("Impatto minimo", 0.0, 10.0, 3.0, 0.5)
            q = st.text_input("Cerca nel titolo")
            m = f["impatto"] >= imp
            if ch:
                m &= f["canali"].fillna("").apply(lambda x: any(c_ in x.split(",") for c_ in ch))
            if rg:
                m &= f["regione"].isin(rg)
            if stv:
                m &= f["stretti"].fillna("").apply(lambda x: any(s_ in x for s_ in stv))
            if q:
                m &= f["titolo"].fillna("").str.contains(q, case=False, regex=False)
            vis = f[m].sort_values(["ora", "impatto"], ascending=False)
            st.caption(f"{len(vis)} notizie su {len(f)} nelle ultime 24 ore")
            st.dataframe(vis[["ora", "impatto", "titolo", "luogo", "regione", "canali", "stretti", "url"]], width="stretch",
                         hide_index=True, height=560,
                         column_config={"url": st.column_config.LinkColumn("fonte", display_text="apri"),
                                        "impatto": st.column_config.ProgressColumn("impatto", min_value=0, max_value=10, format="%.1f"),
                                        "ora": st.column_config.DatetimeColumn("ora (UTC)", format="DD/MM HH:mm")})

    # ---------------- Stretti
    with tabs[3]:
        righe = []
        for k, d in STRETTI.items():
            v = g.get("stretti", {}).get(k, {})
            z = v.get("z", float("nan"))
            righe.append(dict(stretto=k, petrolio_mbd=d["mbd"], quota_commercio_pct=d["quota"], notizie_ultima_ora=v.get("n", 0),
                              z=z, rischio_esposto=(max(z, 0) * d["quota"] / 10) if d["quota"] and not np.isnan(z) else np.nan))
        T = pd.DataFrame(righe).sort_values("rischio_esposto", ascending=False)
        st.dataframe(T, width="stretch", hide_index=True,
                     column_config={"petrolio_mbd": "petrolio (mln barili/g)", "quota_commercio_pct": "quota commercio marittimo %",
                                    "rischio_esposto": st.column_config.NumberColumn("rischio esposto", format="%.2f")})
        st.caption("Flussi: EIA, World Oil Transit Chokepoints (1° semestre 2025). Rischio esposto = z delle notizie "
                   "(solo se positivo) × quota del commercio di petrolio / 10: idea dei punteggi per corridoio di "
                   "VanshGupta18/Forsyt, pesati per l'esposizione reale. Taiwan: nessun dato EIA, conta per commercio e chip.")
        if not storia.empty:
            cols = [c_ for c_ in storia.columns if c_.startswith("stretto_")]
            h = storia.set_index(pd.to_datetime(storia["ora"]))[cols].rename(columns=lambda x: x[8:])
            st.plotly_chart(px.line(h, height=300, labels={"value": "z", "ora": ""}), width="stretch")
        if not feed.empty:
            sel = st.selectbox("Ultime notizie sullo stretto", list(STRETTI))
            n = feed[feed["stretti"].fillna("").str.contains(sel, regex=False)].sort_values("ts", ascending=False).head(10)
            for _, r in n.iterrows():
                st.markdown(f"- [{r['titolo'] or r['url'][:80]}]({r['url']}) · impatto {r['impatto']}")

    # ---------------- Mercati
    with tabs[4]:
        Mk = pd.DataFrame(S.get("mercati", []))
        if Mk.empty:
            st.info("Quotazioni non disponibili in questo ciclo.")
        else:
            if "gruppo" not in Mk:
                Mk["gruppo"] = Mk["simbolo"].map(GRUPPO_DI).fillna("Altro")
            if "aperto" not in Mk:
                Mk["aperto"] = True
            pan = S.get("panieri", {})
            if pan:
                P = pd.DataFrame(pan).T.reset_index().rename(columns={"index": "paniere"})
                st.markdown("**Panieri a pesi uguali**")
                st.dataframe(P[["paniere", "var_giorno", "var_15m", "relativo_giorno", "riferimento", "n"]], width="stretch",
                             hide_index=True,
                             column_config={"var_giorno": st.column_config.NumberColumn("oggi %", format="%+.2f"),
                                            "var_15m": st.column_config.NumberColumn("15 min %", format="%+.2f"),
                                            "relativo_giorno": st.column_config.NumberColumn("vs riferimento (punti)",
                                                                                             format="%+.2f"),
                                            "n": "titoli"})
            gruppi = [g_ for g_ in GRUPPI_MERCATI if g_ in set(Mk["gruppo"])]
            scelta = st.pills("Gruppi", gruppi, selection_mode="multi", default=gruppi[:3]) or gruppi
            for gr in scelta:
                st.markdown(f"**{gr}**")
                st.dataframe(Mk[Mk["gruppo"] == gr][["nome", "prezzo", "var_giorno", "var_15m", "z_15m", "aperto", "ora"]],
                             width="stretch", hide_index=True,
                             column_config={"var_giorno": st.column_config.NumberColumn("oggi %", format="%+.2f"),
                                            "var_15m": st.column_config.NumberColumn("15 min %", format="%+.2f"),
                                            "z_15m": st.column_config.NumberColumn("z 15 min", format="%+.1f"),
                                            "aperto": st.column_config.CheckboxColumn("aperto")})
            sp = {x["simbolo"]: x["prezzo"] for x in S["mercati"]}
            if "BZ=F" in sp and "CL=F" in sp:
                st.caption(f"Spread Brent-WTI: {sp['BZ=F'] - sp['CL=F']:.2f} USD. Quotazioni Yahoo, ritardo circa 15 minuti; "
                           "per il Treasury la variazione e' in punti percentuali. Un mercato chiuso non conferma ne' smentisce "
                           "una notizia.")
        if not merc_st.empty:
            scelti = st.multiselect("Storico (base 100)", list(MERCATI), default=["^STOXX50E", "^VIX", "BZ=F", "GC=F"],
                                    format_func=lambda s_: f"{MERCATI.get(s_, s_)} · {GRUPPO_DI.get(s_, '')}")
            h = merc_st[merc_st["simbolo"].isin(scelti)].pivot_table(index="ora", columns="simbolo", values="prezzo")
            if not h.empty:
                h.index = pd.to_datetime(h.index)
                h = h / h.bfill().iloc[0] * 100
                st.plotly_chart(px.line(h.rename(columns=MERCATI), height=340, labels={"value": "base 100", "ora": ""}),
                                width="stretch")

    # ---------------- Assicurazioni
    with tabs[5]:
        assicurazioni_tab(S, g, storia, merc_st, feed)

    # ---------------- Allerte
    with tabs[6]:
        if registro.empty:
            st.info("Nessun cambio di stato registrato.")
        else:
            st.dataframe(registro.iloc[::-1], width="stretch", hide_index=True)

    # ---------------- Metodo
    with tabs[7]:
        st.markdown("""
**Cosa misura.** Ogni 15 minuti il monitor legge gli eventi GDELT 2.0 e i temi GKG. Tiene solo le notizie davvero
geopolitiche: eventi di conflitto con attori statali o tra paesi diversi, su un tema di conflitto, senza la cronaca
locale. Le conta per notizia, non per evento. La **sorpresa** confronta l'ultima ora con le ore dei giorni precedenti
(quota di notizie geopolitiche e tono). La **pressione** e' la media delle ultime 24 ore. Il **composito** aggiunge il GPR
"atti" di Caldara e Iacoviello e il VIX, con pesi stimati nel backtest se battono la media fuori campione.

**Stati.** NOTIZIA: sorpresa oltre la soglia. CONFERMATA: notizia piu' un movimento di mercato coerente con il canale.
MERCATO SENZA NOTIZIA: il mercato si muove per altre ragioni. Una de-escalation molto sopra la norma blocca la NOTIZIA.

**Lato assicurativo.** Per ogni linea (marine war, aviazione, violenza politica e terrorismo, rischio politico e credito,
energia, cyber, investimenti) c'e' un indicatore guida: temi GKG contati su tutti i documenti dello slot (incidenti
marittimi e aerei solo se in contesto bellico; terrorismo; sanzioni, confische e nazionalizzazioni; attacchi informatici),
i canali, gli stretti e il composito. Sono regole di lavoro trasparenti, non un modello attuariale. I panieri di
assicuratori e riassicuratori si confrontano con il mercato di riferimento.

**Mercati.** Circa 80 titoli in 11 gruppi. Solo i mercati principali possono far scattare MERCATO SENZA NOTIZIA, e un
mercato chiuso non conferma ne' smentisce una notizia.

**Impatto di una notizia (0-10).** 1,5·log(1+articoli) + 1,5·log(1+fonti) + 0,4·gravita' Goldstein, con un massimo di 10.

**Fonti.** GDELT 2.0 (eventi e GKG), Yahoo Finance (ritardo ~15 min, servizio non ufficiale), GPR giornaliero
Caldara-Iacoviello, FRED, EIA per i flussi negli stretti.

**Limiti.** Le soglie e le indicazioni sono regole di lavoro basate su medie storiche e non sono testate fuori campione
in tempo reale. Il canale viene dai temi GKG ed e' un suggerimento. Non e' consulenza finanziaria.
""")


pagina()
