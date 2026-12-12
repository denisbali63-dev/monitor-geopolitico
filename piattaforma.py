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
import re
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
from gdelt_realtime import (ATTESI, GRUPPI_MERCATI, GRUPPO_DI, LINEE_ASSIC, MERCATI, PANIERI, STRETTI, TEATRI, html_in_breve,
                             in_breve, livello)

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


@st.cache_data(ttl=1800, show_spinner=False)
def leggi_storico(nome: str) -> bytes | None:
    """Previsioni, backtest e scenari: ramo `storico` (aggiornato una volta al giorno)."""
    try:
        if DATI_URL:
            url = DATI_URL.replace("/dati/", "/storico/").rstrip("/") + "/" + nome
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "piattaforma"}), timeout=20) as r:
                return r.read()
        p = LOCALE / nome
        return p.read_bytes() if p.exists() else None
    except Exception:  # noqa: BLE001
        return None


def json_storico(nome: str) -> dict | None:
    b = leggi_storico(nome)
    try:
        return json.loads(b) if b else None
    except ValueError:
        return None


def csv(nome: str) -> pd.DataFrame:
    b = leggi(nome)
    return pd.read_csv(io.BytesIO(b), dtype={"ts": str, "slot": str}) if b else pd.DataFrame()


def fmt(v, d=2, segno=True) -> str:
    try:
        return "n.d." if v is None or np.isnan(v) else (f"{v:+.{d}f}" if segno else f"{v:.{d}f}")
    except TypeError:
        return str(v)


def transiti_tab(S: dict, TEA: dict | None) -> None:
    cor = S.get("corridoi") or {}
    if not cor.get("stretti"):
        st.info("Transiti reali delle navi non disponibili in questo ciclo" + (f": {cor['errore']}" if cor.get("errore") else "."))
        return
    st.markdown(f"**Navi che passano davvero** (IMF PortWatch, dati AIS fino al {cor['ultimo_giorno']}) **e notizie.** "
                "Lo stress di uno stretto somma le notizie sopra la norma e il calo dei transiti rispetto ai 3 anni precedenti; "
                "il rischio lo pesa per l'esposizione (petrolio e GNL da EIA, capacita' container da PortWatch).")
    C = pd.DataFrame(cor["stretti"]).T.reset_index().rename(columns={"index": "stretto"})
    if TEA and TEA["stretti"]:
        C = C[C["stretto"].isin(TEA["stretti"] + ["Capo di Buona Speranza"])]
    st.dataframe(C.sort_values("rischio", ascending=False, na_position="last")[
        ["stretto", "transiti_7g", "media_3_anni", "variazione_pct", "z_transiti", "petroliere_7g", "z_notizie", "quota_petrolio",
         "quota_gnl", "quota_container", "esposizione", "rischio"]], width="stretch", hide_index=True,
        column_config={"transiti_7g": st.column_config.NumberColumn("navi/giorno (7 g)", format="%.0f"),
                       "media_3_anni": st.column_config.NumberColumn("media 3 anni", format="%.0f"),
                       "variazione_pct": st.column_config.NumberColumn("variazione %", format="%+.0f"),
                       "z_transiti": st.column_config.NumberColumn("z transiti", format="%+.1f"),
                       "petroliere_7g": st.column_config.NumberColumn("petroliere/giorno", format="%.0f"),
                       "z_notizie": st.column_config.NumberColumn("z notizie", format="%+.1f"),
                       "quota_petrolio": "petrolio %", "quota_gnl": "GNL %",
                       "quota_container": st.column_config.NumberColumn("container % (stretti monitorati)", format="%.0f"),
                       "esposizione": st.column_config.NumberColumn("esposizione", format="%.1f"),
                       "rischio": st.column_config.NumberColumn("rischio", format="%.1f")})
    if cor.get("deviazione_capo_pct") is not None:
        st.caption(f"Capo di Buona Speranza, la rotta alternativa a Suez e al Mar Rosso: {cor['deviazione_capo_pct']:+.0f}% di navi "
                   "rispetto ai 3 anni precedenti. Taiwan: secondo CSIS ci passa oltre un quinto del commercio marittimo mondiale. "
                   "La quota container e' calcolata solo tra gli stretti di questa tabella.")
    R = pd.DataFrame(cor.get("rotte", {})).T.reset_index().rename(columns={"index": "rotta"})
    if not R.empty:
        R["stretti"] = R["stretti"].apply(lambda x: " -> ".join(x))
        st.markdown("**Rotte commerciali** (il rischio di una rotta e' quello del suo stretto peggiore)")
        st.dataframe(R.sort_values("rischio", ascending=False), width="stretch", hide_index=True,
                     column_config={"rischio": st.column_config.NumberColumn("rischio", format="%.1f"),
                                    "punto_critico": "punto critico"})
    T = csv("transiti.csv")
    if not T.empty:
        scelti = st.multiselect("Navi al giorno, media mobile 7 giorni", sorted(T["stretto"].unique()),
                                default=[x for x in ("Hormuz", "Suez", "Bab el-Mandeb", "Capo di Buona Speranza") if x in set(T["stretto"])])
        T["date"] = pd.to_datetime(T["date"])
        h = T[T["stretto"].isin(scelti)].pivot_table(index="date", columns="stretto", values="n_total").rolling(7, min_periods=4).mean()
        st.plotly_chart(px.line(h, height=320, labels={"value": "navi al giorno", "date": ""}), width="stretch")
    st.divider()


def previsioni_tab(teatro: str) -> None:
    P, B = json_storico("previsioni.json"), json_storico("backtest_storico.json")
    if not P:
        st.info("Le previsioni compaiono quando il calcolo sullo storico (workflow storico-e-previsioni) ha finito: la prima "
                "volta servono 2-3 esecuzioni per scaricare circa 1.800 giorni di GDELT.")
        return
    st.markdown("**Probabilita' di una giornata di forte tensione** (indice molto sopra la norma), con quanto ci si puo' fidare "
                "della stima: l'affidabilita' viene dalla verifica sugli anni che il modello non aveva visto.")
    semp = []
    for s_ in P["serie"]:
        if teatro != "Tutti" and s_["serie"] not in ("Indice globale", teatro):
            continue
        for oriz, v in s_["orizzonti"].items():
            ver = v.get("verifica", {})
            auc, sk = ver.get("auc"), ver.get("skill")
            aff = ("buona" if (auc or 0) >= 0.75 and (sk or 0) > 0.05 else "discreta" if (auc or 0) >= 0.65 and (sk or 0) > 0
                   else "scarsa: vale come la media storica")
            if v.get("probabilita") is not None:
                semp.append({"area": s_["serie"], "quando": oriz, "probabilita'": v["probabilita"],
                             "di solito": v.get("frequenza_storica"), "affidabilita'": aff})
    if semp:
        st.dataframe(pd.DataFrame(semp), width="stretch", hide_index=True,
                     column_config={"probabilita'": st.column_config.ProgressColumn("probabilita'", min_value=0, max_value=1, format="percent"),
                                    "di solito": st.column_config.NumberColumn("di solito", format="percent",
                                                                               help="quante volte e' successo in media")})
    if not st.toggle("Mostra i dettagli tecnici (bande, skill, AUC, calibrazione, backtest)", key="prev_dettagli"):
        return
    st.markdown(f"**Probabilita' che l'indice superi {P['soglia']:g} (z) domani ed entro 7 giorni.** Modello logistico sui "
                "livelli e sull'andamento dell'ultima settimana dell'indice giornaliero; la banda e' il 90% di un bootstrap a "
                "blocchi di 30 giorni. Ogni riga dice anche quanto il modello ha funzionato fuori campione.")
    righe = []
    for s_ in P["serie"]:
        for oriz, v in s_["orizzonti"].items():
            ver = v.get("verifica", {})
            righe.append(dict(serie=s_["serie"], orizzonte=oriz, probabilita=v.get("probabilita"),
                              banda=(f"{v['banda_90'][0]:.0%} - {v['banda_90'][1]:.0%}" if v.get("banda_90") else ""),
                              frequenza_storica=v.get("frequenza_storica"), skill_fuori_campione=ver.get("skill"),
                              auc_fuori_campione=ver.get("auc"), giorni_verificati=ver.get("n"), nota=v.get("nota", "")))
    D = pd.DataFrame(righe)
    if teatro != "Tutti":
        D = D[D["serie"].isin(["Indice globale", teatro])]
    st.dataframe(D, width="stretch", hide_index=True,
                 column_config={"probabilita": st.column_config.ProgressColumn("probabilita'", min_value=0, max_value=1, format="percent"),
                                "frequenza_storica": st.column_config.NumberColumn("frequenza storica", format="percent"),
                                "skill_fuori_campione": st.column_config.NumberColumn("skill (Brier)", format="%+.2f",
                                    help="1 - Brier del modello / Brier della frequenza storica: sopra 0 il modello fa meglio "
                                         "che usare la media; sotto 0 fa peggio"),
                                "auc_fuori_campione": st.column_config.NumberColumn("AUC", format="%.2f",
                                    help="0,5 = come tirare a caso, 1 = perfetto")})
    st.caption(f"Ultimo giorno dei dati: {P['serie'][0].get('ultimo_giorno')}. Previsioni create il {P['creato'][:16]} UTC. "
               "Indice giornaliero da GDELT 1.0 (non quello a 15 minuti). Le bande non contano tutta l'incertezza del modello: "
               "vanno lette come ordine di grandezza.")
    with st.expander("Calibrazione fuori campione (quando il modello dice X%, quante volte e' successo?)"):
        for s_ in P["serie"]:
            for oriz, v in s_["orizzonti"].items():
                cal = v.get("verifica", {}).get("calibrazione")
                if cal:
                    st.markdown(f"*{s_['serie']}, {oriz}*")
                    st.dataframe(pd.DataFrame(cal), width="stretch", hide_index=True,
                                 column_config={"previsto": st.column_config.NumberColumn(format="percent"),
                                                "osservato": st.column_config.NumberColumn(format="percent")})
    M = P.get("mercati", {})
    if M.get("mercati"):
        st.markdown(f"**Mercati nei 5 giorni successivi, dato il livello di oggi dell'indice** (fascia {M['fascia_oggi']} di "
                    f"{M['fasce']}, indice {M['indice_oggi']:+.2f}).")
        st.dataframe(pd.DataFrame(M["mercati"])[["mercato", "mediana", "p10", "p90", "mediana_tutti", "n",
                                                 "copertura_banda_fuori_campione"]], width="stretch", hide_index=True,
                     column_config={"mediana": st.column_config.NumberColumn("mediana %", format="%+.2f"),
                                    "p10": st.column_config.NumberColumn("10% peggiore", format="%+.2f"),
                                    "p90": st.column_config.NumberColumn("10% migliore", format="%+.2f"),
                                    "mediana_tutti": st.column_config.NumberColumn("mediana di tutti i giorni", format="%+.2f"),
                                    "n": "giorni simili",
                                    "copertura_banda_fuori_campione": st.column_config.NumberColumn(
                                        "copertura della banda fuori campione", format="percent",
                                        help="la banda 10-90% dovrebbe contenere l'80% dei casi; molto meno vuol dire che "
                                             "l'incertezza e' sottostimata")})
    I = leggi_storico("storico_indice.csv")
    if I:
        S_ = pd.read_csv(io.BytesIO(I), parse_dates=["data"])
        col = "indice_live" if teatro == "Tutti" else f"z_{teatro}"
        if col in S_:
            fig = px.line(S_, x="data", y=col, height=280, labels={col: "z", "data": ""},
                          title="Indice giornaliero dal 2022" + ("" if teatro == "Tutti" else f", {teatro}"))
            fig.add_hline(y=P["soglia"], line_dash="dash", line_color="#990f3d")
            st.plotly_chart(fig.update_layout(margin=dict(t=40, b=0)), width="stretch")
    if B and B.get("complessivo"):
        st.markdown(f"**Backtest walk-forward delle allerte** ({B['periodo'][0]} - {B['periodo'][1]}). {B['metodo']}")
        tipo = st.radio("Rendimenti", ["operativa", "reazione"], horizontal=True,
                        format_func=lambda x: {"operativa": "operativi (dalla chiusura del giorno dopo l'allerta)",
                                               "reazione": "reazione (dal giorno prima, comprende il giorno dell'allerta)"}[x])
        C = pd.DataFrame(B["complessivo"])
        C = C[C["tipo"] == tipo]
        st.dataframe(C[["mercato", "orizzonte", "segno_atteso", "n_allerte", "media_allerte", "media_tutti",
                        "quota_direzione_attesa", "quota_base", "t"]], width="stretch", hide_index=True,
                     column_config={"orizzonte": "sedute", "segno_atteso": "direzione attesa",
                                    "media_allerte": st.column_config.NumberColumn("media dopo le allerte %", format="%+.2f"),
                                    "media_tutti": st.column_config.NumberColumn("media di tutti i giorni %", format="%+.2f"),
                                    "quota_direzione_attesa": st.column_config.NumberColumn("nella direzione attesa", format="percent"),
                                    "quota_base": st.column_config.NumberColumn("un giorno qualsiasi", format="percent"),
                                    "t": st.column_config.NumberColumn("t", format="%+.2f")})
        st.caption("t oltre +-2: differenza difficile da attribuire al caso. Con poche decine di allerte i risultati sono "
                   "fragili e possono cambiare con un anno in piu' di dati.")
        A = leggi_storico("backtest_allerte_storiche.csv")
        if A:
            with st.expander("Le allerte storiche una per una"):
                st.dataframe(pd.read_csv(io.BytesIO(A)), width="stretch", hide_index=True)


def scenari_e_perdite(A: dict) -> None:
    st.divider()
    st.markdown("**Scenari di stress da episodi veri.** Come si sono mossi i mercati nelle 10 sedute dopo episodi "
                "geopolitici simili (dati Yahoo giornalieri). Servono per lo stress degli investimenti (ORSA).")
    SC = json_storico("scenari.json")
    if not SC:
        st.info("Gli scenari compaiono quando il calcolo sullo storico ha finito.")
        return
    sc = SC["scenari"]
    nome = st.selectbox("Scenario", list(sc))
    d = sc[nome]
    M = pd.DataFrame(d["mercati"])
    st.caption(f"Inizio: {d['data']}. {d['nota']}.")
    if M.empty:
        st.info("Dati di mercato non disponibili per questo scenario.")
        return
    st.dataframe(M[["mercato", "giorno_1", "sedute_10", "minimo", "massimo"]], width="stretch", hide_index=True,
                 column_config={k: st.column_config.NumberColumn(k.replace("_", " ") + " %", format="%+.2f")
                                for k in ("giorno_1", "sedute_10", "minimo", "massimo")})
    st.markdown("**Il tuo portafoglio di investimenti** (modifica le cifre): perdita se lo scenario si ripetesse uguale.")
    base = pd.DataFrame({"attivo": ["Azioni Europa", "Azioni USA", "Azioni emergenti", "Oro", "High yield USA", "Azioni assicurative"],
                         "mercato_di_riferimento": ["Euro Stoxx 50", "S&P 500", "Mercati emergenti", "Oro", "High yield USA", "Munich Re"],
                         "importo": [0.0] * 6})
    E = st.data_editor(base, width="stretch", hide_index=True, key="inv_" + nome,
                       column_config={"mercato_di_riferimento": st.column_config.SelectboxColumn(options=M["mercato"].tolist()),
                                      "importo": st.column_config.NumberColumn(format="%,.0f")})
    mov = M.set_index("mercato")
    E["peggiore_%"] = E["mercato_di_riferimento"].map(mov["minimo"])
    E["dopo_10_sedute_%"] = E["mercato_di_riferimento"].map(mov["sedute_10"])
    E["perdita_peggiore"] = E["importo"] * E["peggiore_%"].clip(upper=0).fillna(0) / 100
    if E["importo"].sum() > 0:
        st.dataframe(E, width="stretch", hide_index=True)
        st.metric("Perdita nel punto peggiore delle 10 sedute", f"{E['perdita_peggiore'].sum():,.0f}")
        st.caption("Un episodio passato non si ripete uguale: e' un ordine di grandezza, non una previsione. Il punto peggiore "
                   "di ogni mercato puo' cadere in giorni diversi.")

    st.markdown("**Perdita indicativa sul portafoglio assicurativo.** Esposizione x probabilita' che il teatro vada in "
                "allerta entro 7 giorni (previsioni) x tasso di danno se succede. I tassi di danno qui sotto sono **ipotesi "
                "illustrative da sostituire** con quelle dell'ufficio attuariale: nessuna fonte pubblica li fornisce.")
    P = json_storico("previsioni.json") or {}
    prob = {s_["serie"]: s_["orizzonti"].get("7 giorni", {}).get("probabilita") for s_ in P.get("serie", [])}
    tassi = st.data_editor(pd.DataFrame({"linea": [r["linea"] for r in A["linee"]],
                                         "tasso_di_danno_%": [2.0, 1.0, 0.5, 1.0, 0.5, 0.5, 0.0]}),
                           width="stretch", hide_index=True, key="tassi")
    up = st.file_uploader("Portafoglio per teatro (CSV con colonne teatro, linea, esposizione)", type="csv", key="pf_teatri")
    modello = pd.DataFrame({"teatro": list(TEATRI)[:3], "linea": [r["linea"] for r in A["linee"]][:3], "esposizione": [1_000_000] * 3})
    st.download_button("Scarica un modello di file", modello.to_csv(index=False).encode(), file_name="portafoglio_teatri.csv")
    if up is not None:
        try:
            E2 = pd.read_csv(up)
            E2.columns = [c_.strip().lower() for c_ in E2.columns]
            E2["probabilita_7g"] = E2["teatro"].map(prob)
            E2["tasso_di_danno_%"] = E2["linea"].map(tassi.set_index("linea")["tasso_di_danno_%"]).fillna(0)
            E2["perdita_indicativa"] = (pd.to_numeric(E2["esposizione"], errors="coerce").fillna(0) * E2["probabilita_7g"].fillna(0)
                                        * E2["tasso_di_danno_%"] / 100)
            st.dataframe(E2, width="stretch", hide_index=True,
                         column_config={"probabilita_7g": st.column_config.NumberColumn(format="percent"),
                                        "perdita_indicativa": st.column_config.NumberColumn(format="%,.0f")})
            st.metric("Perdita attesa indicativa, prossimi 7 giorni", f"{E2['perdita_indicativa'].sum():,.0f}")
        except Exception:  # noqa: BLE001
            st.error("Il file deve avere le colonne teatro, linea, esposizione (teatro come nella barra laterale).")


def qualita_tab(Q: dict, ritardo: float, DQ: dict | None = None) -> None:
    DQ = DQ or {}
    if not Q:
        st.info("La pagina si riempie dal prossimo ciclo del monitor aggiornato.")
        return
    ok = lambda b: "✅" if b else "⚠️"  # noqa: E731
    righe = [
        ("Notizie GDELT", ok(ritardo < 45), f"ultimo file delle {Q.get('gdelt_ultimo_slot', '')[11:16]} UTC, "
                                            f"{ritardo:.0f} minuti fa (GDELT pubblica ogni 15 minuti)"),
        ("Storico di confronto", ok((Q.get("slot_presenti") or 0) >= 0.9 * (Q.get("slot_attesi") or 1)),
         f"{Q.get('slot_presenti')} file su {Q.get('slot_attesi')} ({Q.get('ore_baseline')} ore di baseline)"),
        ("Volume dell'ultima ora", ok(Q.get("volume_affidabile")),
         f"{Q.get('notizie_ultima_ora')} notizie" + ("" if Q.get("volume_affidabile") else ": basso, sorpresa poco affidabile")),
        ("Mercati", ok(Q.get("mercati_letti") == Q.get("mercati_totali")),
         f"{Q.get('mercati_letti')} letti su {Q.get('mercati_totali')}, {Q.get('mercati_aperti')} aperti ora"
         + (f"; mancano: {', '.join(Q['mercati_mancanti'])}" if Q.get("mercati_mancanti") else "")),
        ("GPR Caldara-Iacoviello", ok(Q.get("gpr_ultimo_dato") and not Q.get("gpr_errore")),
         f"ultimo dato {Q.get('gpr_ultimo_dato') or 'n.d.'} (esce con alcuni giorni di ritardo)"
         + (f"; errore: {Q['gpr_errore']}" if Q.get("gpr_errore") else "")),
        ("Storico VIX per il composito", ok(Q.get("vix_storico")), "presente" if Q.get("vix_storico") else str(Q.get("vix_errore"))),
        ("Feed delle notizie", ok((Q.get("notizie_nel_feed") or 0) > 0), f"{Q.get('notizie_nel_feed')} notizie nelle ultime 24 ore"),
        ("Dichiarazioni finanziarie", ok(DQ.get("fonti_lette") == DQ.get("fonti_totali") and DQ.get("fonti_totali")),
         f"{DQ.get('fonti_lette', 0)} fonti lette su {DQ.get('fonti_totali', 0)}"
         + (f"; non lette: {', '.join(DQ['fonti_non_lette'])}" if DQ.get("fonti_non_lette") else "")),
        ("Ciclo del monitor", ok((Q.get("durata_ciclo_s") or 0) < 600),
         f"ultimo alle {Q.get('ora_ciclo', '')[11:16]} UTC, durata {Q.get('durata_ciclo_s')} s, versione {Q.get('versione')}"),
    ]
    st.dataframe(pd.DataFrame(righe, columns=["fonte", "stato", "dettaglio"]), width="stretch", hide_index=True)
    st.caption("Un dato vecchio o mancante non ferma il monitor: le allerte usano quello che c'e', e qui si vede cosa manca.")


def verifica_a_posteriori(registro: pd.DataFrame, merc_st: pd.DataFrame) -> None:
    """Per ogni allerta passata: cosa hanno fatto i mercati attesi per quel canale 1, 4 e 24 ore dopo
    (idea dell'"hindsight validator" di BasilSuhail, licenza MIT)."""
    st.markdown("**Verifica a posteriori delle allerte.** Per ogni NOTIZIA o CONFERMATA si guarda se i mercati attesi per "
                "quel canale si sono mossi nella direzione prevista nelle ore successive.")
    al = registro[registro["stato"].isin(["NOTIZIA", "CONFERMATA"])].copy()
    if al.empty or merc_st.empty:
        st.caption("Servono allerte passate e lo storico dei mercati (14 giorni).")
        return
    al["t"] = pd.to_datetime(al["ora"], utc=True, errors="coerce", format="mixed")
    m = merc_st.copy()
    m["t"] = pd.to_datetime(m["ora"], utc=True, errors="coerce", format="mixed")
    piv = m.pivot_table(index="t", columns="simbolo", values="prezzo").sort_index().ffill()
    righe = []
    for _, a in al.dropna(subset=["t"]).iterrows():
        attesi = ATTESI.get(a["canale"], {})
        dopo0 = piv[piv.index >= a["t"]]
        if dopo0.empty:
            continue
        p0, r = dopo0.iloc[0], dict(ora=a["t"].tz_convert(None), stato=a["stato"], canale=a["canale"])
        for ore in (1, 4, 24):
            d = piv[piv.index >= a["t"] + pd.Timedelta(hours=ore)]
            if d.empty:
                r[f"coerenti_{ore}h"] = None
                continue
            mosse = [segno * (d.iloc[0][s_] / p0[s_] - 1) for s_, segno in attesi.items()
                     if s_ in piv and pd.notna(p0.get(s_)) and pd.notna(d.iloc[0].get(s_)) and d.iloc[0][s_] != p0[s_]]
            r[f"coerenti_{ore}h"] = f"{sum(x > 0 for x in mosse)} su {len(mosse)}" if mosse else None
            r[f"_q{ore}"] = (sum(x > 0 for x in mosse) / len(mosse)) if mosse else np.nan
        righe.append(r)
    if not righe:
        st.caption("Nessuna allerta con dati di mercato successivi.")
        return
    R = pd.DataFrame(righe)
    st.dataframe(R[[c_ for c_ in R.columns if not c_.startswith("_")]], width="stretch", hide_index=True)
    if "_q24" in R and R["_q24"].notna().any():
        q = R["_q24"].dropna()
        st.metric("Allerte con la maggioranza dei mercati nella direzione attesa a 24 ore",
                  f"{(q > 0.5).sum()} su {len(q)}")
    st.caption("Con poche allerte questo numero dice poco: e' la base per misurare nel tempo quanto vale il segnale. "
               "I prezzi sono quelli salvati ogni 15 minuti; i mercati chiusi non si muovono.")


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
        esposizione_portafoglio(feed, A)
    scenari_e_perdite(A)


def esposizione_portafoglio(feed: pd.DataFrame, A: dict) -> None:
    """Il portafoglio dell'assicuratore (somme assicurate per paese e linea) incrociato con il rischio di oggi.
    Il file resta nel browser della sessione: non viene salvato ne' inviato altrove."""
    st.markdown("**Il tuo portafoglio.** Carica un CSV con le colonne `paese`, `linea`, `esposizione` (somme assicurate, "
                "in qualsiasi valuta). Il paese puo' essere il codice FIPS usato da GDELT o il nome in inglese; la linea "
                "una di quelle sopra. Il file resta in questa sessione e non viene salvato.")
    f = feed.copy()
    f["nome_paese"] = f["luogo"].fillna("").str.split(",").str[-1].str.strip()
    nomi = (f[f["nome_paese"] != ""].groupby("paese")["nome_paese"].agg(lambda x: x.mode().iloc[0]))
    P = f.groupby("paese").agg(notizie=("url", "count"), impatto=("impatto", "mean"))
    P["punteggio"] = (P["notizie"] * P["impatto"]) / max((P["notizie"] * P["impatto"]).max(), 1e-9) * 100
    P["nome"] = nomi.reindex(P.index).fillna("")
    linee = [r["linea"] for r in A["linee"]]
    top = P.sort_values("punteggio", ascending=False).head(5).index.tolist() or ["UP"]
    modello = pd.DataFrame({"paese": top, "linea": (linee * len(top))[:len(top)], "esposizione": [1_000_000] * len(top)})
    st.download_button("Scarica un modello di file", modello.to_csv(index=False).encode(), file_name="portafoglio_modello.csv")
    up = st.file_uploader("Portafoglio (CSV)", type="csv")
    if up is None:
        return
    try:
        E = pd.read_csv(up)
        E.columns = [c_.strip().lower() for c_ in E.columns]
        assert {"paese", "linea", "esposizione"} <= set(E.columns)
    except Exception:  # noqa: BLE001
        st.error("Il file deve avere le colonne paese, linea, esposizione.")
        return
    da_nome = {v.lower(): k for k, v in P["nome"].items() if v}
    E["codice"] = E["paese"].astype(str).str.strip().map(lambda x: x.upper() if x.upper() in P.index else da_nome.get(x.lower()))
    liv = {r["linea"]: r for r in A["linee"]}
    fatt = {"alto": 1.0, "attenzione": 0.5, "normale": 0.1}
    E["punteggio_paese"] = E["codice"].map(P["punteggio"]).fillna(0)
    E["livello_linea"] = E["linea"].map(lambda x: liv.get(x, {}).get("livello", "n.d."))
    E["esposizione_a_rischio"] = (pd.to_numeric(E["esposizione"], errors="coerce").fillna(0) * E["punteggio_paese"] / 100
                                  * E["livello_linea"].map(fatt).fillna(0.1))
    st.dataframe(E.sort_values("esposizione_a_rischio", ascending=False), width="stretch", hide_index=True,
                 column_config={"punteggio_paese": st.column_config.NumberColumn("rischio paese 0-100", format="%.0f"),
                                "esposizione_a_rischio": st.column_config.NumberColumn("esposizione a rischio", format="%,.0f")})
    tot = pd.to_numeric(E["esposizione"], errors="coerce").sum()
    st.metric("Esposizione a rischio oggi", f"{E['esposizione_a_rischio'].sum():,.0f}",
              help="somma di esposizione x rischio paese (0-100, dalle notizie delle ultime 24 ore) x peso del livello della "
                   "linea (alto 1, attenzione 0,5, normale 0,1)")
    st.caption(f"Su un'esposizione totale di {tot:,.0f}. E' un indicatore di priorita' per decidere dove guardare, "
               "non una stima di perdita: non usa probabilita' di sinistro ne' dati di danno. Paesi non trovati nelle notizie "
               "delle ultime 24 ore hanno rischio 0.")


# ---------------------------------------------------------------------------------------------------------------------
# Dichiarazioni finanziarie (dichiarazioni.py)
# ---------------------------------------------------------------------------------------------------------------------
def dichiarazioni_tab(TEA_nome: str | None) -> None:
    D = csv("dichiarazioni.csv")
    fb = leggi("dichiarazioni_fonti.json")
    fonti = json.loads(fb) if fb else {}
    if D.empty:
        st.info("Il flusso delle dichiarazioni si riempie dal prossimo ciclo del monitor (ogni 15 minuti).")
        return
    for c_ in ("teatri", "mercati", "dopo_1_ora", "da_allora", "parole_chiave", "sommario"):
        D[c_] = D[c_].fillna("").astype(str) if c_ in D else ""
    D["ora"] = pd.to_datetime(D["pubblicato"], utc=True, format="ISO8601").dt.tz_convert(None)
    lim = pd.Timestamp.now(tz="UTC").tz_convert(None) - pd.Timedelta(hours=24)
    c = st.columns(4)
    c[0].metric("Dichiarazioni nelle ultime 24 ore", int((D["ora"] >= lim).sum()))
    c[1].metric("Rilevanti (alta) nelle 24 ore", int(((D["ora"] >= lim) & (D["rilevanza"] == "alta")).sum()))
    c[2].metric("Decisioni nei 30 giorni", int(D["decisione"].astype(str).str.lower().eq("true").sum()),
                help="decisioni sui tassi: queste arrivano anche come allerta")
    if fonti:
        c[3].metric("Fonti lette", f"{sum(v.get('errore') is None for v in fonti.values())} su {len(fonti)}")
    f1, f2, f3, f4 = st.columns(4)
    amb = f1.multiselect("Ambito", ["monetaria", "sanzioni", "aziende"], format_func=lambda x: {"monetaria": "banche centrali", "sanzioni": "sanzioni e UE", "aziende": "capi azienda (CEO)"}[x])
    ent = f2.multiselect("Ente", sorted(D["ente"].dropna().unique()))
    ril = f3.multiselect("Rilevanza", ["alta", "media", "bassa"], default=["alta", "media"])
    ton = f4.multiselect("Tono", sorted(D["tono"].dropna().unique()))
    cerca_ = st.text_input("Cerca nel titolo", key="dich_cerca")
    m = pd.Series(True, index=D.index)
    if amb:
        m &= D["ambito"].isin(amb)
    if ent:
        m &= D["ente"].isin(ent)
    if ril:
        m &= D["rilevanza"].isin(ril)
    if ton:
        m &= D["tono"].isin(ton)
    if cerca_:
        m &= D["titolo"].str.contains(cerca_, case=False, regex=False)
    if TEA_nome:
        m &= D["teatri"].str.contains(TEA_nome, regex=False) | D["ambito"].eq("monetaria")
    V = D[m].sort_values("ora", ascending=False).copy()
    V["mercati"] = V["mercati"].apply(lambda s: ", ".join(MERCATI.get(x, x) for x in s.split()))
    st.caption(f"{len(V)} dichiarazioni su {len(D)} negli ultimi 30 giorni")
    st.dataframe(V[["ora", "ente", "titolo", "tono", "rilevanza", "teatri", "mercati", "dopo_1_ora", "da_allora", "link"]],
                 width="stretch", hide_index=True, height=520,
                 column_config={"link": st.column_config.LinkColumn("fonte", display_text="apri"),
                                "ora": st.column_config.DatetimeColumn("ora (UTC)", format="DD/MM HH:mm"),
                                "dopo_1_ora": st.column_config.TextColumn("mercati dopo 1 ora"),
                                "da_allora": st.column_config.TextColumn("mercati da allora")})
    st.caption("Fonti ufficiali: Federal Reserve, BCE, Bank of England, Bank of Japan, discorsi dei banchieri centrali "
               "raccolti dalla BIS, OFAC (sanzioni USA), Consiglio dell'UE (anche le sanzioni) e, dal feed pubblico di Google "
               "News, le dichiarazioni dei capi di Nvidia, TSMC, ASML, AMD, Intel, Aramco, Exxon, Chevron, Eni, Shell, "
               "Rheinmetall, Lockheed, Leonardo, MP Materials, Lynas e Cameco. Il tono viene da un elenco "
               "di parole su titolo e sommario (per le decisioni sui tassi anche dal testo ufficiale): e' una prima lettura, "
               "non un'analisi. Il sito dell'OPEC rifiuta la lettura automatica: le sue notizie restano nel flusso GDELT. "
               "Per OFAC e i discorsi "
               "BIS c'e' solo la data: l'ora e' quella in cui il monitor li ha visti. Il movimento dei mercati dopo una "
               "dichiarazione non dimostra che l'abbia causato lei.")
    if fonti:
        with st.expander("Stato delle fonti"):
            st.dataframe(pd.DataFrame([dict(fonte=k, ente=v.get("ente"), voci=v.get("voci"), errore=v.get("errore") or "",
                                            url=v.get("url")) for k, v in fonti.items()]), width="stretch", hide_index=True)


# ---------------------------------------------------------------------------------------------------------------------
# Portafoglio: esposizione geopolitica e comportamento storico (portafoglio.py). Nessun consiglio di acquisto o vendita.
# ---------------------------------------------------------------------------------------------------------------------
@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _risolvi(riga: str) -> dict | None:
    import portafoglio as P
    v = P.leggi_righe(riga)
    if not v:
        return None
    r = P.risolvi(v[0])
    if not r:
        return None
    return dict(simbolo=r["simbolo"], nome=v[0]["nome"] or r["meta"].get("nome"), borsa=r["meta"].get("borsa"),
                valuta=r["meta"].get("valuta"), dal=r["meta"].get("primo_giorno"), valore=v[0]["valore"])


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _analisi_portafoglio(pesi: tuple, ind: pd.DataFrame, A: pd.DataFrame) -> dict | None:
    import portafoglio as P
    try:
        serie_ = {s_: P.serie(s_)[0] for s_, _ in pesi}
        c = P.serie_portafoglio(serie_, dict(pesi))
        return P.analisi("PORTAFOGLIO", ind, A, c, dict(nome="Portafoglio intero (pesi attuali)", primo_giorno=str(c.index.min().date())))
    except Exception as ex:  # noqa: BLE001
        return dict(simbolo="PORTAFOGLIO", errore=str(ex)[:150])


def _segreto(nome: str) -> str:
    try:
        return str(st.secrets.get(nome, "") or "")
    except Exception:  # noqa: BLE001
        return ""


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _analisi(sym: str, ind: pd.DataFrame, A: pd.DataFrame) -> dict | None:
    import portafoglio as P
    try:
        return P.analisi(sym, ind, A)
    except Exception as ex:  # noqa: BLE001
        return dict(simbolo=sym, errore=str(ex)[:150])


def _f(v, d=2, pct=True) -> str:
    return "n.d." if v is None or (isinstance(v, float) and np.isnan(v)) else f"{v:+.{d}f}{'%' if pct else ''}"


def lettura(a1: dict, a5: dict) -> tuple[str, dict, str]:
    """Una frase al posto della statistica t: si guarda l'orizzonte (1 o 5 sedute) con la differenza piu' netta.
    Restituisce anche l'orizzonte usato, per mostrare i numeri coerenti con la frase."""
    x, h = max(((a1, "1 seduta"), (a5, "5 sedute")),
               key=lambda d: abs(d[0]["t"]) if d[0].get("t") is not None and not np.isnan(d[0]["t"]) else -1)
    t = x.get("t")
    if t is None or np.isnan(t) or x.get("n", 0) < 5:
        return "⚪ troppo pochi dati", x, h
    verso = "peggio" if x["media_allerte"] < x["media_normale"] else "meglio"
    # |t| >= 3 per "solida": con tanti titoli e teatri, |t| >= 2 esce per caso circa una volta su 20
    if abs(t) >= 3:
        return f"{'🔴' if verso == 'peggio' else '🟢'} {verso} del solito (differenza solida)", x, h
    if abs(t) >= 2:
        return f"🟡 tendenza a fare {verso} del solito (indizio debole)", x, h
    return "⚪ nessuna differenza chiara", x, h


def tabella_sintesi(R: list[dict], tecnico: bool = False) -> pd.DataFrame:
    righe = []
    for r in R:
        if r.get("errore"):
            continue
        a1, a5 = r["allerte_globali"]["reazione_1"], r["allerte_globali"]["reazione_5"]
        o5 = r["allerte_globali"]["operativa_5"]
        sc = r.get("scenari") or {}
        peggio = min(sc.items(), key=lambda kv: kv[1]["minimo"]) if sc else None
        if not tecnico:
            righe.append({"titolo": r.get("etichetta") or r.get("nome"),
                          "temi": "vedi esposizione tematica" if r["simbolo"] == "PORTAFOGLIO" else
                          "; ".join(sorted({t["teatro"] for t in r.get("temi", [])})) or "nessuno riconosciuto",
                          "nei giorni di allerta": (lt := lettura(a1, a5))[0],
                          "media nelle allerte": f"{_f(lt[1]['media_allerte'])} in {lt[2]}",
                          "media di un giorno qualsiasi": f"{_f(lt[1]['media_normale'])} in {lt[2]}",
                          "caso peggiore negli scenari": f"{peggio[1]['minimo']:+.1f}% ({peggio[0]})" if peggio else "n.d.",
                          "scenari con dati": len(sc)})
            continue
        righe.append({"titolo": r.get("etichetta") or r.get("nome"), "simbolo": r["simbolo"],
                      "temi (dal nome)": "vedi esposizione tematica" if r["simbolo"] == "PORTAFOGLIO" else
                      "; ".join(sorted({t["teatro"] for t in r.get("temi", [])})) or "nessuno riconosciuto",
                      "allerte (n)": a1["n"],
                      "giorno di allerta": _f(a1["media_allerte"]), "giorno normale": _f(a1["media_normale"]),
                      "t (1 seduta)": None if a1["t"] is None else round(a1["t"], 2),
                      "5 sedute, allerta": _f(a5["media_allerte"]), "t (5 sedute)": None if a5["t"] is None else round(a5["t"], 2),
                      "5 sedute dal giorno dopo, t": None if o5["t"] is None else round(o5["t"], 2),
                      "scenario peggiore (minimo in 10 sedute)": f"{peggio[1]['minimo']:+.1f}% ({peggio[0]})" if peggio else "n.d."})
    return pd.DataFrame(righe)


def dati_storici() -> tuple[pd.DataFrame | None, pd.DataFrame]:
    bi, ba = leggi_storico("storico_indice.csv"), leggi_storico("backtest_allerte_storiche.csv")
    if not bi:
        return None, pd.DataFrame()
    return pd.read_csv(io.BytesIO(bi)), (pd.read_csv(io.BytesIO(ba)) if ba else pd.DataFrame())


def righe_portafoglio() -> list[str]:
    return [r.strip() for r in st.session_state.get("pf_input", "").splitlines()
            if r.strip() and not r.strip().startswith("#")][:30]


def analizza_righe(righe: list[str], ind: pd.DataFrame, A: pd.DataFrame) -> tuple[dict, list[dict], tuple]:
    """Riconosce i titoli e ne calcola la storia (in cache per 6 ore). R: analisi con temi dal nome e valore."""
    import portafoglio as P
    ris = {t: _risolvi(t) for t in righe}
    ok_ = {t: v for t, v in ris.items() if v}
    R = []
    for v in ok_.values():
        r = _analisi(v["simbolo"], ind, A)
        if r and not r.get("errore"):
            r = dict(r, valore=v.get("valore"))
            if v.get("nome"):  # il nome scritto dall'utente prevale su quello di Yahoo per i temi
                r["temi"] = P.temi(v["nome"] + " " + str(r.get("nome", "")))
                r["nome"] = v["nome"]
            R.append(r)
        elif r:
            R.append(r)
    pesi = tuple((v["simbolo"], float(v["valore"])) for v in ok_.values() if v.get("valore"))
    return ris, R, pesi


def portafoglio_tab(TEA_nome: str | None) -> None:
    st.warning("**Strumento informativo.** Mostra a quali tensioni geopolitiche sono esposti i titoli e come si sono mossi "
               "nei dati passati. Non dice cosa comprare o vendere e non e' consulenza finanziaria: le decisioni vanno prese "
               "con un consulente abilitato, che conosca obiettivi, orizzonte e rischio sopportabile. Nel backtest, entrare "
               "il giorno dopo un'allerta non ha dato vantaggi statisticamente significativi.")
    ind, A = dati_storici()
    if ind is None:
        st.info("Lo storico giornaliero non e' ancora disponibile (ramo `storico`).")
        return
    if _segreto("PORTAFOGLIO"):
        st.caption("Il suo portafoglio si carica dalla barra laterale con il codice.")
    testo = st.text_area("Oppure scrivi i titoli, uno per riga: simbolo Yahoo (es. CSPX.L), ISIN o nome; per pesare il "
                         "portafoglio usa TICKER;ISIN;BORSA;VALORE (es. CSPX;IE00B5BMR087;LSE;1413.54)", height=150,
                         key="pf_testo", placeholder="SPY\nIE00B4L5Y983\nCSPX;IE00B5BMR087;LSE;1000")
    if st.button("Analizza", key="pf_vai"):
        st.session_state["pf_input"] = testo
    righe = righe_portafoglio()
    rb = leggi_storico("reazioni_temi.json")
    rif = json.loads(rb).get("titoli", []) if rb else []
    R, tot = [], None
    if righe:
        with st.spinner("Riconosco i titoli e leggo le serie storiche da Yahoo Finance..."):
            ris, R, pesi = analizza_righe(righe, ind, A)
            ok_ = {t: v for t, v in ris.items() if v}
            tot = _analisi_portafoglio(pesi, ind, A) if len(pesi) >= 2 else None
        somma = sum(p for _, p in pesi) if righe and pesi else 0
        st.dataframe(pd.DataFrame([dict(riga=t.split(";")[0], simbolo=(v or {}).get("simbolo", "non trovato"),
                                        nome=(v or {}).get("nome", ""), borsa=(v or {}).get("borsa", ""),
                                        valuta=(v or {}).get("valuta", ""), dati_dal=(v or {}).get("dal", ""),
                                        peso=f"{100 * v['valore'] / somma:.1f}%" if v and v.get("valore") and somma else "")
                                   for t, v in ris.items()]), width="stretch", hide_index=True)
        err = [r["simbolo"] for r in R if r and r.get("errore")]
        if err:
            st.caption("Serie non lette: " + ", ".join(err))
        R = [r for r in R if r and not r.get("errore")]
        if pesi and somma:
            esp: dict[str, float] = {}
            for v in ok_.values():
                rr = next((r for r in R if r["simbolo"] == v["simbolo"]), None)
                for t in {x["teatro"] for x in (rr or {}).get("temi", [])} or {"nessun tema riconosciuto"}:
                    esp[t] = esp.get(t, 0) + 100 * (v.get("valore") or 0) / somma
            st.subheader("Esposizione tematica del portafoglio (% del valore, dal nome dei titoli)")
            E = pd.Series(esp).sort_values()
            fig = go.Figure(go.Bar(x=E.values, y=E.index, orientation="h", text=[f"{x:.0f}%" for x in E.values]))
            fig.update_layout(height=60 + 40 * len(E), margin=dict(t=10, b=10), xaxis_title="% del valore")
            st.plotly_chart(fig, width="stretch")
            st.caption("Un titolo puo' contare per piu' teatri, quindi la somma puo' superare 100%. 'Tutti i teatri' = "
                       "titoli che reagiscono al rischio generale (azionario ampio, difesa, credito).")
        if tot and not tot.get("errore"):
            R = [tot] + R
    else:
        st.caption("Scrivi i titoli e premi Analizza. Sotto, intanto, alcuni titoli tematici di riferimento.")
    mostra = R if R else rif
    if not mostra:
        return
    st.subheader("Allerte globali del backtest: come si e' mosso ogni titolo" if R else "Titoli tematici di riferimento")
    tecnico = st.toggle("Mostra i numeri tecnici (statistica t, 5 sedute, entrata il giorno dopo)", key="pf_tecnico")
    st.dataframe(tabella_sintesi(mostra, tecnico), width="stretch", hide_index=True)
    st.caption("Media dei rendimenti nei giorni di allerta (dalla chiusura prima del giorno di allerta) contro un giorno "
               "qualsiasi degli stessi anni. Allerte fuori campione: soglia fissata solo con gli anni precedenti. Con t tra "
               "-2 e +2 la differenza puo' essere solo caso. '5 sedute dal giorno dopo' = quello che avrebbe visto chi "
               "entrava la mattina dopo l'allerta.")
    # teatri
    teatri = [k for k in TEATRI if any(k in r.get("teatri", {}) for r in mostra)]
    if teatri:
        st.subheader("Per teatro di crisi: 5 sedute dai giorni con il teatro sopra z = 2, differenza dal giorno normale")
        Z = pd.DataFrame({k: [None if (x := r["teatri"].get(k, {}).get("reazione_5", {})).get("media_allerte") is None
                              or x.get("media_normale") is None else x["media_allerte"] - x["media_normale"] for r in mostra]
                          for k in teatri}, index=[r.get("etichetta") or r.get("nome") or r["simbolo"] for r in mostra])
        T_ = pd.DataFrame({k: [r["teatri"].get(k, {}).get("reazione_5", {}).get("t") for r in mostra] for k in teatri}, index=Z.index)
        N_ = pd.DataFrame({k: [r["teatri"].get(k, {}).get("reazione_5", {}).get("n") for r in mostra] for k in teatri}, index=Z.index)
        testo_c = Z.round(2).astype(str) + "%<br>t " + T_.astype(float).round(1).astype(str) + ", n " + N_.astype(str)
        fig = go.Figure(go.Heatmap(z=Z.values.astype(float), x=teatri, y=list(Z.index), text=testo_c.values, texttemplate="%{text}",
                                   colorscale="RdBu", zmid=0, colorbar=dict(title="punti %")))
        fig.update_layout(height=120 + 34 * len(Z), margin=dict(t=10, b=10))
        st.plotly_chart(fig, width="stretch")
        st.caption("Indice giornaliero GDELT dal 2022, giorni di allerta a distanza di almeno 5 giorni. Il colore e' la "
                   "differenza media. Con tante celle, |t| tra 2 e 3 puo' uscire per caso: e' solida solo con |t| >= 3 e un numero di allerte non troppo piccolo.")
    # scenari
    nomi_sc = list(dict.fromkeys(k for r in mostra for k in (r.get("scenari") or {})))
    if nomi_sc:
        st.subheader("Scenari storici: variazione nelle prime 10 sedute (minimo tra parentesi)")
        tea_sc = {k: next(((r.get("scenari") or {}).get(k, {}).get("teatro", "") for r in mostra if k in (r.get("scenari") or {})), "")
                  for k in nomi_sc}
        filtro = st.selectbox("Teatro degli scenari", ["Tutti", *sorted({t for t in tea_sc.values() if t})], key="pf_sc_teatro")
        scelti = [k for k in nomi_sc if filtro == "Tutti" or tea_sc[k] == filtro]
        etich = [r.get("etichetta") or r.get("nome") or r["simbolo"] for r in mostra]
        T_sc = pd.DataFrame({e_: [f"{x['sedute_10']:+.1f}% ({x['minimo']:+.1f}%)" if (x := (r.get("scenari") or {}).get(k)) else "n.d."
                                  for k in scelti] for e_, r in zip(etich, mostra)}, index=scelti)
        T_sc.insert(0, "teatro", [tea_sc[k] for k in scelti])
        st.dataframe(T_sc, width="stretch", height=min(40 + 35 * len(T_sc), 720))
        st.caption(f"{len(nomi_sc)} episodi veri dal 1990 a oggi, dalla chiusura prima dell'evento. 'n.d.' = il titolo non "
                   "esisteva ancora. Un evento passato non si ripete uguale: serve a vedere direzione e ordine di grandezza, "
                   "non a prevedere.")
    # temi e dichiarazioni collegate
    with st.expander("Perche' questi temi (dal nome del titolo)"):
        st.dataframe(pd.DataFrame([dict(titolo=r.get("etichetta") or r.get("nome"), teatro=t["teatro"], motivo=t["motivo"],
                                        parola=t["parola"]) for r in mostra for t in r.get("temi", [])]),
                     width="stretch", hide_index=True)
    if R:
        tea_pf = {t["teatro"] for r in R for t in r.get("temi", []) if t["teatro"] in TEATRI}
        D = csv("dichiarazioni.csv")
        if not D.empty and tea_pf:
            D["teatri"] = D["teatri"].fillna("").astype(str)
            # temi delle dichiarazioni dei CEO -> parole nei nomi dei titoli del portafoglio
            parole_tema = {"semiconduttori": ("semicond", "chip"), "terre rare": ("rare earth", "strategic metal"),
                           "petrolio": ("oil", "energy"), "difesa": ("defen", "aerospace"), "uranio": ("uranium", "nuclear")}
            nomi_pf = " ".join(str(r.get("nome", "")) for r in R).lower()
            temi_pf = {t for t, ps in parole_tema.items() if any(p_ in nomi_pf for p_ in ps)}
            D["temi"] = D["temi"].fillna("").astype(str) if "temi" in D else ""
            sel = D[D["teatri"].apply(lambda s: any(t in s for t in tea_pf)) | D["decisione"].astype(str).str.lower().eq("true")
                    | D["temi"].isin(temi_pf)]
            if not sel.empty:
                st.subheader("Dichiarazioni recenti che toccano i temi di questi titoli")
                st.dataframe(sel.sort_values("pubblicato", ascending=False).head(20)[
                    ["pubblicato", "ente", "titolo", "tono", "teatri", "link"]], width="stretch", hide_index=True,
                    column_config={"link": st.column_config.LinkColumn("fonte", display_text="apri")})


# ---------------------------------------------------------------------------------------------------------------------
# Pagina principale: allerta -> cosa e' successo -> la sua esposizione -> cosa e' successo in passato -> le sue regole
# ---------------------------------------------------------------------------------------------------------------------
@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _coperture(ind: pd.DataFrame, A: pd.DataFrame) -> dict:
    import avvisi as AV
    out = {}
    for s_ in AV.COPERTURE:
        r = _analisi(s_, ind, A)
        if r and not r.get("errore"):
            out[s_] = r
    return out


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _misure(voci_t: tuple) -> dict | None:
    """Esposizioni misurate sui dati e volatilita' dei mercati di riferimento (portafoglio.misure), in cache 6 ore.
    voci_t: le voci del portafoglio come tuple di coppie (per la cache)."""
    import portafoglio as P
    try:
        return P.misure([dict(v) for v in voci_t])
    except Exception:  # noqa: BLE001
        return None


def titoli_home(S: dict, g: dict, feed: pd.DataFrame) -> None:
    """Pagina principale: per ogni titolo del portafoglio, se c'e' adesso un evento globale che potrebbe colpirlo, perche',
    cosa e' successo in passato e le azioni che l'utente ha deciso per quel caso (sue regole)."""
    import avvisi as AV
    import portafoglio as P
    righe = righe_portafoglio()
    if not righe:
        st.info("Carichi il suo portafoglio dalla barra laterale (codice) oppure scriva i titoli nella scheda "
                "**Il mio portafoglio**: qui vedra', titolo per titolo, se un evento globale di adesso potrebbe colpirlo.")
        return
    voci = []
    for r_ in righe:
        v = (P.leggi_righe(r_) or [None])[0]
        if not v:
            continue
        if not v["nome"]:
            x = _risolvi(r_)
            v["nome"] = (x or {}).get("nome") or v["ticker"] or v["isin"]
        voci.append(v)
    m_ = re.search(r"aggiornato\s*:?\s*(\d{4}-\d{2}-\d{2})", st.session_state.get("pf_input", ""), re.I)
    if m_ and (datetime.now(timezone.utc).date() - datetime.strptime(m_.group(1), "%Y-%m-%d").date()).days > 30:
        st.warning(f"Il portafoglio caricato e' aggiornato al {m_.group(1)}: se ha comprato o venduto, aggiorni il segreto "
                   "PORTAFOGLIO, altrimenti pesi e avvisi non sono giusti.")
    D = csv("dichiarazioni.csv")
    with st.spinner("Misuro sui dati a quali crisi e' esposto ogni titolo..."):
        M = _misure(tuple(tuple(sorted(v.items())) for v in voci))
    val = AV.valuta_titoli(voci, dict(g, _stato=S.get("stato", "")), S.get("mercati", []), feed, D, M)
    regole = AV.leggi_regole(st.session_state.get("regole", ""))
    alti = [t for t in val if t["livello"] == "alto"]
    att = [t for t in val if t["livello"] == "attenzione"]
    ICONA = {"alto": "🔴", "attenzione": "🟡", "normale": "🟢"}
    if alti:
        st.error(f"**{len(alti)} {'titolo potrebbe essere colpito' if len(alti) == 1 else 'titoli potrebbero essere colpiti'} da eventi di "
                 f"adesso:** " + ", ".join(t["nome"] for t in alti))
    elif att:
        st.warning(f"Nessun titolo a rischio alto. Da tenere d'occhio: " + ", ".join(t["nome"] for t in att))
    else:
        st.success("Nessun evento di adesso sembra toccare i suoi titoli.")
    st.dataframe(pd.DataFrame([{"": ICONA[t["livello"]], "titolo": t["nome"],
                                "peso": f"{t['peso']:.1f}%".replace(".", ",") if t.get("peso") else "",
                                "perche'": "; ".join(t["motivi"]) or "nessun segnale"} for t in val]),
                 width="stretch", hide_index=True)
    st.caption("🔴 rischio alto, 🟡 da tenere d'occhio, 🟢 nessun segnale. Segnali controllati ogni 15 minuti: notizie del "
               "teatro del titolo molto sopra la norma, mercato di riferimento in forte calo, dichiarazioni rilevanti "
               "(banche centrali, sanzioni, CEO), molte notizie sul suo tema. Sono regole di lavoro trasparenti, non un "
               "modello di previsione. Su Telegram arriva un messaggio quando un titolo passa a 🔴 (al massimo uno ogni 6 ore "
               "per titolo).")
    if M and M.get("esposizioni"):
        with st.expander("A quali crisi e' esposto ogni titolo, misurato sui dati"):
            tab = {}
            for t in val:
                e = (M["esposizioni"].get(t["nome"]) or {})
                tab[t["nome"]] = {k: (f"{x['mossa']:+.1f}%".replace(".", ",") if x["esposto"] else "")
                                  for k, x in e.items()}
            E = pd.DataFrame(tab).T.fillna("")
            if not E.empty:
                st.dataframe(E, width="stretch")
            st.caption("Per ogni titolo e teatro: quanto si muove di solito il titolo in una settimana in cui il mercato del "
                       "teatro (petrolio per il Medio Oriente, gas per Russia-Ucraina, Borsa di Taiwan, di Seul, di Hong Kong, "
                       "di Mumbai, di Istanbul) va nel verso della crisi piu' del normale, al netto dell'andamento delle borse "
                       "mondiali. Dati settimanali degli ultimi 3 anni; casella vuota = nessuna esposizione chiara (serve "
                       "|t| >= 3 e un calo di almeno 0,3% a settimana). Gli avvisi usano questi teatri insieme a quelli "
                       "dedotti dal nome.")
    da_vedere = alti + att
    if not da_vedere:
        return
    st.subheader("Titolo per titolo")
    ind, A = dati_storici()
    R = {}
    if ind is not None:
        with st.spinner("Leggo la storia dei titoli..."):
            for r_ in righe:
                x = _risolvi(r_)
                if x:
                    v = (P.leggi_righe(r_) or [{}])[0]
                    R[v.get("nome") or x.get("nome")] = x
    for t in da_vedere:
        with st.expander(f"{ICONA[t['livello']]} {t['nome']}", expanded=t["livello"] == "alto"):
            st.markdown("**Perche':**\n" + "\n".join(f"- {m}" for m in t["motivi"]))
            for u in t["link"][:3]:
                st.markdown(f"- [{u[:90]}]({u})")
            storia, a = None, None
            if t["nome"] in R and ind is not None:
                a = _analisi(R[t["nome"]]["simbolo"], ind, A)
                if a and not a.get("errore"):
                    storia = (AV.frase_storia(a, t["teatri"][0]) if t["teatri"] else None) or AV.frase_globale(a)
                    if t["teatri"]:
                        st.dataframe(pd.DataFrame([{"teatro": k, **AV.riga_storia(a, k)} for k in t["teatri"]]),
                                     width="stretch", hide_index=True)
            st.markdown(f"**In passato:** {storia}." if storia else "**In passato:** dati storici insufficienti per una frase.")
            simile = AV.frase_simile(t, a if a and not a.get("errore") else None)
            if simile:
                st.markdown(f"**Episodio simile:** {simile}.")
            rr = AV.regole_titolo(t, regole)
            if rr:
                st.markdown("**Azioni che ha deciso lei per questo caso (sue regole):**\n" + "\n".join(f"- ✅ {x}" for x in rr))
            else:
                st.markdown("**Sue regole:** nessuna per questo titolo. Puo' scriverne una nella scheda *Teatri di crisi* "
                            f"> Le sue regole, ad esempio `{t['ticker'] or t['nome']} | rivedere il peso con il consulente`.")
            st.caption(AV.AVVERTENZA)
    st.caption("La piattaforma non dice cosa comprare o vendere: le azioni mostrate sono solo quelle scritte da lei nelle "
               "regole. Per le decisioni serve un consulente abilitato.")


def allerte_home(S: dict, g: dict, feed: pd.DataFrame, teatro_scelto: str) -> None:
    import avvisi as AV
    st.caption("Il percorso di ogni allerta: cosa e' successo, quanto e' esposto, cosa e' successo in passato, le sue regole. "
               "Strumento informativo: riporta dati passati e le regole scritte da lei, non e' consulenza finanziaria.")
    zte = {k: v.get("z") for k, v in g.get("teatri", {}).items()}
    ordinati = sorted(zte, key=lambda k: -(zte[k] if isinstance(zte[k], (int, float)) and not np.isnan(zte[k]) else -99))
    AT = csv("allerte_teatri.csv")
    recenti = pd.DataFrame()
    if not AT.empty:
        AT["t"] = pd.to_datetime(AT["ora"], utc=True)
        recenti = AT[AT["t"] >= pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=48)].sort_values("t", ascending=False)

    # 1. allerta
    st.subheader("1. Allerta")
    if not recenti.empty:
        for _, r in recenti.head(5).iterrows():
            st.error(f"**{r['teatro']}**, {r['t'].tz_convert(None):%d/%m %H:%M} UTC: notizie {livello(r['z'])[0]} "
                     f"({int(r['notizie'])} nell'ultima ora).")
    else:
        top = ordinati[0] if ordinati else None
        lv = livello(zte.get(top)) if top else ("", "", "")
        st.success("Nessuna allerta negli ultimi 2 giorni." + (f" Il teatro piu' teso adesso e' **{top}**: {lv[0]}." if top else ""))
    default = (recenti["teatro"].iloc[0] if not recenti.empty else teatro_scelto if teatro_scelto in zte
               else (ordinati[0] if ordinati else None))
    if not default:
        return
    opzioni = ordinati or list(TEATRI)
    k = st.selectbox("Teatro da esaminare", opzioni, index=opzioni.index(default) if default in opzioni else 0,
                     format_func=lambda x: f"{livello(zte.get(x))[2]} {x}", key="home_teatro")
    info = g.get("teatri", {}).get(k, {})

    # 2. cosa e' successo
    st.subheader("2. Cosa e' successo")
    lv = livello(info.get("z"))
    st.markdown(f"Notizie su **{k}** nell'ultima ora: **{info.get('n', 0)}**, {lv[2]} {lv[0]}.")
    notizie = AV.notizie_teatro(feed, k, ore=24, n=5)
    for n_ in notizie:
        st.markdown(f"- [{n_['titolo'][:150]}]({n_['url']})")
    if not notizie:
        st.caption("Nessuna notizia geopolitica del teatro nelle ultime 24 ore.")
    D = csv("dichiarazioni.csv")
    if not D.empty:
        D["teatri"] = D["teatri"].fillna("").astype(str)
        D = D[D["teatri"].str.contains(k, regex=False) & D["rilevanza"].isin(["alta", "media"])].sort_values("pubblicato", ascending=False)
        for _, r in D.head(3).iterrows():
            st.markdown(f"- 📢 **{r['ente']}**: [{str(r['titolo'])[:140]}]({r['link']}) (tono {r['tono']})")

    # 3. la sua esposizione
    st.subheader("3. La sua esposizione")
    ind, A = dati_storici()
    righe = righe_portafoglio()
    R = []
    if ind is None:
        st.info("Lo storico non e' ancora disponibile.")
    elif not righe:
        st.info("Carichi il suo portafoglio dalla barra laterale (codice) oppure scriva i titoli nella scheda Il mio portafoglio.")
    else:
        with st.spinner("Leggo i suoi titoli..."):
            _, R, _ = analizza_righe(righe, ind, A)
        R = [r for r in R if not r.get("errore")]
        somma = sum(r.get("valore") or 0 for r in R)
        diretti = [r for r in R if any(t["teatro"] == k for t in r.get("temi", []))]
        generali = [r for r in R if r not in diretti and any(t["teatro"] == "tutti i teatri" for t in r.get("temi", []))]
        peso = lambda L_: f" ({100 * sum(r.get('valore') or 0 for r in L_) / somma:.0f}% del valore)" if somma else ""  # noqa: E731
        if diretti:
            st.warning(f"**Esposti direttamente a {k}**{peso(diretti)}: " + ", ".join(r.get("nome") or r["simbolo"] for r in diretti))
        else:
            st.success(f"Nessuno dei suoi titoli e' esposto direttamente a {k} (in base al nome).")
        if generali:
            st.markdown(f"Esposti al rischio generale{peso(generali)}: " + ", ".join(r.get("nome") or r["simbolo"] for r in generali))

    # 4. cosa e' successo in passato
    st.subheader("4. Cosa e' successo in passato")
    if ind is not None:
        episodi = [(n_, x) for n_, x in __import__("storico").SCENARI.items() if x.get("teatro") == k]
        if episodi:
            st.caption("Episodi storici di questo teatro: " + "; ".join(f"{n_} ({x['data'][:4]})" for n_, x in episodi))
        with st.spinner("Calcolo la storia delle coperture..."):
            cop = _coperture(ind, A)
        tab = []
        for r in [r for r in R if any(t["teatro"] in (k, "tutti i teatri") for t in r.get("temi", []))]:
            tab.append({"titolo": "👤 " + str(r.get("nome") or r["simbolo"]), **AV.riga_storia(r, k)})
        for s_, (nome, nota) in AV.COPERTURE.items():
            if s_ in cop:
                tab.append({"titolo": nome + (f" ({nota})" if nota else ""), **AV.riga_storia(cop[s_], k)})
        if tab:
            st.dataframe(pd.DataFrame(tab), width="stretch", hide_index=True)
        st.caption("👤 = suoi titoli. 'Salito X volte su Y' = quante volte il titolo era piu' alto 10 sedute dopo l'episodio. "
                   + AV.AVVERTENZA)

    # 5. le sue regole
    st.subheader("5. Le sue regole")
    regole_s = st.session_state.get("regole", "")
    rg = AV.regole_per(k, AV.leggi_regole(regole_s))
    if rg:
        for x in rg:
            st.markdown(f"- ✅ {x}")
    else:
        st.caption("Nessuna regola per questo teatro.")
    with st.expander("Scrivere o provare le regole"):
        st.markdown("Una regola per riga, nella forma `chiave | azione`. La chiave puo' essere il ticker di un titolo, una "
                    "parola del suo nome, un teatro, oppure `*` per qualsiasi allerta. Esempi:\n\n"
                    "`SEME | rivedere con il consulente il peso dei semiconduttori`\n\n"
                    "`Taiwan e Asia orientale | controllare le coperture (oro, franco svizzero)`\n\n"
                    "Le regole le decide lei: la piattaforma le ricorda quando scatta l'allerta, su Telegram e qui. Per "
                    "salvarle in modo permanente vanno nei segreti REGOLE (Streamlit e GitHub).")
        prova = st.text_area("Regole (solo per questa sessione)", value=regole_s, key="regole_prova", height=120)
        if st.button("Usa queste regole", key="regole_usa"):
            st.session_state["regole"] = prova
    with st.expander("Anteprima del messaggio Telegram per questo teatro"):
        if ind is not None:
            pub = AV.testo_pubblico(k, info, AV.notizie_teatro(feed, k, ore=24), _coperture(ind, A))
            st.text(pub + "\n\n" + AV.testo_personale(k, R, AV.leggi_regole(regole_s)))


@st.fragment(run_every="5m")
def pagina(teatro: str = "Tutti") -> None:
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
        if "teatri" not in feed:
            feed["teatri"] = ""
        for c_ in ("canali", "stretti", "titolo", "luogo", "teatri"):
            feed[c_] = feed[c_].fillna("").astype(str).str.strip(",")
    feed_tutto = feed.copy()
    TEA = TEATRI.get(teatro)
    if TEA and not feed.empty:  # preset per teatro: si tengono solo le notizie del teatro scelto
        feed = feed[feed["teatri"].str.contains(teatro, regex=False) | feed["paese"].isin(TEA["paesi"].split())]
    pres, reg, Q = S.get("pressioni", {}), S.get("regime", {}), S.get("qualita", {})
    stato = S["stato"]
    t_slot = datetime.strptime(str(g["ts"]), "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
    ritardo = (datetime.now(timezone.utc) - t_slot).total_seconds() / 60

    # ---------------- intestazione: "Oggi in breve" in parole semplici, i numeri tecnici dentro un riquadro apribile
    st.markdown("<style>@media (max-width:640px){.block-container{padding:0.6rem 0.6rem 2rem 0.6rem}"
                "h1,h2{font-size:1.3rem}}</style>", unsafe_allow_html=True)
    B = in_breve(S)
    if TEA:
        zt = g.get("teatri", {}).get(teatro, {})
        lv = livello(zt.get("z"))
        B["punti"].insert(0, f"{lv[2]} Vista per {teatro}: notizie dell'ultima ora {lv[0]} ({zt.get('n', 'n.d.')} notizie). "
                             "Mappa, notizie, stretti e mercati sono filtrati.")
    st.markdown(html_in_breve(B, f" · notizie fino alle {t_slot.astimezone():%H:%M} ({ritardo:.0f} min fa)"), unsafe_allow_html=True)
    if ritardo > 60:
        st.warning("I dati hanno piu' di un'ora: il monitor potrebbe essere fermo. Dettagli in Dettagli tecnici > Qualita' dei dati.")
    with st.expander("Numeri tecnici dell'ultima ora"):
        c = st.columns(3)
        c[0].metric("Sorpresa, ultima ora", fmt(g["indice"]), help="z-score della quota di notizie geopolitiche e del tono")
        c[1].metric("Pressione, 24 ore", fmt(g.get("pressione")),
                    help=(f"media dell'indice nell'ultima giornata. 7 giorni {fmt(pres.get('p7'))}, 30 giorni {fmt(pres.get('p30'))}, "
                          f"composta {fmt(pres.get('composta'))}") if pres else "media dell'indice nell'ultima giornata")
        c[2].metric("Indice composito", fmt(comp.get("valore")), help=comp.get("fonte", ""))
        c = st.columns(3)
        c[0].metric("Notizie geopolitiche, ultima ora", f"{g.get('notizie_geo', 0)} su {g.get('notizie_tot', 0)}")
        c[1].metric("De-escalation", fmt(g.get("z_deesc")), help="tregue e negoziati tra Stati, z rispetto alla norma")
        c[2].metric("Stato tecnico", stato, help=f"canale piu' sopra la norma: {g['canale']}")
        st.caption("z = di quante deviazioni standard un dato e' sopra la sua norma. Sotto 1: nella norma (verde); "
                   "da 1 a 2: sopra la norma (giallo); oltre 2: molto sopra la norma (rosso).")

    top = st.tabs(["🚨 I miei titoli adesso", "🌍 Teatri di crisi", "👤 Il mio portafoglio", "🔎 Approfondimenti"])
    with top[0]:
        titoli_home(S, g, feed_tutto)
    with top[1]:
        allerte_home(S, g, feed, teatro)
    with top[2]:
        portafoglio_tab(teatro if TEA else None)
    with top[3]:
        sotto = st.tabs(["Situazione", "Notizie", "Dichiarazioni", "Mappa", "Stretti e rotte", "Mercati", "Assicurazioni",
                         "Previsioni", "Storico allerte", "Qualita' dei dati", "Metodo"])
    with sotto[2]:
        dichiarazioni_tab(teatro if TEA else None)
    # stessa numerazione delle sezioni di prima: 0 Situazione, 1 Mappa, 2 Notizie, 3 Stretti, 4 Mercati, 5 Assicurazioni,
    # 6 Previsioni, 7 Allerte, 8 Qualita', 9 Metodo
    tabs = [sotto[0], sotto[3], sotto[1], sotto[4], sotto[5], sotto[6], sotto[7], sotto[8], sotto[9], sotto[10]]

    # ---------------- Oggi (ex Panorama): grafici semplici con il semaforo, il resto in riquadri apribili
    with tabs[0]:
        a, b = st.columns([3, 2])
        if not storia.empty:
            h = storia.copy()
            h["ora"] = pd.to_datetime(h["ora"])
            fig = go.Figure()
            top_y = max(3.0, float(pd.to_numeric(h["pressione"], errors="coerce").max() or 0) + 0.5)
            for y0, y1, colore in ((-10, 1, "#0d7680"), (1, 2, "#c98a00"), (2, top_y, "#990f3d")):
                fig.add_hrect(y0=y0, y1=y1, fillcolor=colore, opacity=0.08, line_width=0)
            fig.add_scatter(x=h["ora"], y=h["pressione"], name="tensione (media 24 ore)", mode="lines", line=dict(width=3, color="#1a1817"))
            fig.add_scatter(x=h["ora"], y=h["indice"], name="ultima ora", mode="lines", line=dict(width=1, color="#8a8580"))
            fig.update_layout(height=320, margin=dict(t=30, b=10), legend=dict(orientation="h"), title="Tensione delle notizie",
                              yaxis=dict(range=[min(-1.5, float(pd.to_numeric(h["indice"], errors="coerce").min() or 0)), top_y]))
            a.plotly_chart(fig, width="stretch")
            a.caption("Fascia verde: nella norma. Gialla: sopra la norma. Rossa: molto sopra la norma.")
        else:
            a.info("Lo storico si riempie a ogni ciclo del monitor.")
        zte = {k: v.get("z") for k, v in g.get("teatri", {}).items()}
        if zte:
            zt = pd.Series(zte, dtype=float).dropna().sort_values()
            lv = [livello(v) for v in zt.values]
            fig = go.Figure(go.Bar(x=zt.values, y=zt.index, orientation="h", marker_color=[x[1] for x in lv],
                                   text=[x[0] for x in lv], textposition="auto"))
            fig.update_layout(height=80 + 26 * len(zt), margin=dict(t=30, b=0), title="Teatri di crisi, ultima ora", xaxis_title="")
            b.plotly_chart(fig, width="stretch")
        conf, anom = S.get("conferma", []), S.get("anomalie", [])
        if conf or anom:
            st.caption(("Conferma di mercato: " + "; ".join(conf) + ". " if conf else "")
                       + ("Movimenti anomali: " + "; ".join(anom) if anom else ""))
        es = ESITI_TESI.get(g["canale"], {})
        with st.expander(f"Cosa e' successo in passato quando prevaleva il canale '{g['canale']}'"):
            st.markdown(f"**Evidenza storica:** {es.get('evidenza', '')}\n\n**Portafoglio:** {es.get('portafoglio', '')}\n\n"
                        f"**IPO:** {es.get('ipo', '')}\n\n**Assicurazioni:** {es.get('assicurazioni', '')}")
        with st.expander("Dettagli: canali economici, regioni e tensione su 7 e 30 giorni"):
            c1, c2 = st.columns(2)
            zc = pd.Series(g["z_canali"]).dropna().sort_values()
            c1.plotly_chart(px.bar(zc, orientation="h", height=220, labels={"value": "z", "index": ""},
                                   title="Canali economici").update_layout(showlegend=False, margin=dict(t=40, b=0)), width="stretch")
            zr = pd.Series(g["z_regioni"]).dropna().sort_values()
            c2.plotly_chart(px.bar(zr, orientation="h", height=220, labels={"value": "z", "index": ""},
                                   title="Regioni").update_layout(showlegend=False, margin=dict(t=40, b=0)), width="stretch")
            if pres:
                p_ = st.columns(4)
                p_[0].metric("Pressione 24 ore", fmt(pres.get("p24")))
                p_[1].metric("Pressione 7 giorni", fmt(pres.get("p7")))
                p_[2].metric("Pressione 30 giorni", fmt(pres.get("p30")))
                p_[3].metric("Pressione composta", fmt(pres.get("composta")), help="0,5·24h + 0,3·7g + 0,2·30g")
        rap = leggi("sitrep.txt")
        if rap:
            with st.expander("Rapporto completo (lo stesso che arriva ogni mattina su GitHub e Telegram)"):
                st.text(rap.decode("utf-8"))
                st.download_button("Scarica il rapporto", rap, file_name="rapporto_geopolitico.txt")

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
            if TEA:
                fig.update_geos(center=dict(lat=TEA["centro"][0], lon=TEA["centro"][1]), projection_scale=TEA["scala"])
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
            if "internazionale" in f and st.checkbox("Solo notizie con attori statali o tra paesi diversi", value=True,
                                                     help="esclude la violenza locale entrata nel filtro solo per la gravita'"):
                m &= f["internazionale"].fillna(True).astype(bool)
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
            if "testate" not in vis:
                vis = vis.assign(testate=1)
            st.dataframe(vis[["ora", "impatto", "testate", "titolo", "luogo", "regione", "canali", "stretti", "url"]], width="stretch",
                         hide_index=True, height=560,
                         column_config={"url": st.column_config.LinkColumn("fonte", display_text="apri"),
                                        "impatto": st.column_config.ProgressColumn("impatto", min_value=0, max_value=10, format="%.1f"),
                                        "ora": st.column_config.DatetimeColumn("ora (UTC)", format="DD/MM HH:mm")})

    # ---------------- Stretti
    with tabs[3]:
        transiti_tab(S, TEA)
        righe = []
        for k, d in STRETTI.items():
            if TEA and TEA["stretti"] and k not in TEA["stretti"]:
                continue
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
            if TEA:
                st.markdown(f"**Mercati da guardare per {teatro}**")
                st.dataframe(Mk[Mk["simbolo"].isin(TEA["mercati"])][["nome", "prezzo", "var_giorno", "var_15m", "z_15m", "aperto"]],
                             width="stretch", hide_index=True,
                             column_config={"var_giorno": st.column_config.NumberColumn("oggi %", format="%+.2f"),
                                            "var_15m": st.column_config.NumberColumn("15 min %", format="%+.2f"),
                                            "z_15m": st.column_config.NumberColumn("z 15 min", format="%+.1f")})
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

    # ---------------- Previsioni e backtest
    with tabs[6]:
        previsioni_tab(teatro)

    # ---------------- Allerte
    with tabs[7]:
        if registro.empty:
            st.info("Nessun cambio di stato registrato.")
        else:
            st.dataframe(registro.iloc[::-1], width="stretch", hide_index=True)
            verifica_a_posteriori(registro, merc_st)

    # ---------------- Qualita' dei dati
    with tabs[8]:
        qualita_tab(Q, ritardo, S.get("dichiarazioni"))

    # ---------------- Metodo
    with tabs[9]:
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

**Pressione e regime.** Oltre alla pressione a 24 ore ci sono le medie a 7 e 30 giorni e una pressione composta
(0,5·24h + 0,3·7g + 0,2·30g). Se la pressione a 24 ore resta sopra 1 per 6 ore il regime passa a CRISI PERSISTENTE e
arriva un'allerta; torna NORMALE quando scende sotto 0,5.

**Teatri di crisi.** Dalla barra laterale si sceglie un teatro (Medio Oriente e Golfo, Russia-Ucraina, Taiwan e Asia
orientale, Mar Rosso e Corno d'Africa, India-Pakistan): la piattaforma filtra notizie, mappa, stretti e mercati. Una notizia
appartiene al teatro se avviene in uno dei suoi paesi o ne cita le parole chiave.

**Rapporto del mattino.** Ogni giorno, al primo ciclo dopo le 6:00 UTC, un riassunto arriva nell'issue di GitHub e su
Telegram. Lo stesso testo e' nel Panorama.

**Impatto di una notizia (0-10).** 1,2·log(1+articoli) + 2·log(1+testate) + 0,4·gravita' Goldstein, con un massimo di 10.
Le testate sono i domini diversi che riportano lo stesso evento (stesso luogo preciso e stesso tipo di evento) nelle 24 ore.

**Stretti e rotte.** Oltre alle notizie, le navi che passano davvero ogni giorno (IMF PortWatch, dati AIS con alcuni giorni
di ritardo), confrontate con i 3 anni precedenti. Il rischio pesa lo stress per l'esposizione: petrolio e GNL (EIA) e
capacita' container.

**Previsioni e backtest.** Ogni mattina `storico.py` ricostruisce l'indice giornaliero dal 2022 con GDELT 1.0, verifica le
allerte anno per anno (walk-forward) e stima la probabilita' di allerta a 1 e 7 giorni con una regressione logistica,
verificata fuori campione (skill sul Brier, AUC, calibrazione). E' un indice giornaliero, diverso da quello a 15 minuti.

**Dichiarazioni finanziarie.** Ogni 15 minuti il monitor legge i comunicati e i discorsi di Federal Reserve, BCE,
Bank of England e Bank of Japan, i discorsi dei banchieri centrali raccolti dalla BIS, le azioni dell'OFAC (sanzioni USA)
e i comunicati del Consiglio dell'UE. A ognuno assegna un tono (restrittivo o espansivo; escalation o distensione) con un
elenco di parole, i teatri e i mercati collegati, e misura come si sono mossi quei mercati un'ora dopo. Per le decisioni
sui tassi il tono si legge nel testo ufficiale, e la decisione arriva anche come allerta.

**Portafoglio.** Per i titoli inseriti mostra i temi geopolitici (dal nome), il comportamento nei giorni di allerta del
backtest, nei giorni di tensione di ogni teatro e negli scenari storici. E' uno strumento informativo: non dice cosa
comprare o vendere.

**Fonti.** GDELT 2.0 (eventi e GKG), Yahoo Finance (ritardo ~15 min, servizio non ufficiale), GPR giornaliero
Caldara-Iacoviello, FRED, EIA per i flussi negli stretti.

**Limiti.** Le soglie e le indicazioni sono regole di lavoro basate su medie storiche e non sono testate fuori campione
in tempo reale. Il canale viene dai temi GKG ed e' un suggerimento. Non e' consulenza finanziaria.
""")


with st.sidebar:
    if _segreto("PORTAFOGLIO") and _segreto("PORTAFOGLIO_CODICE"):
        st.header("Il mio portafoglio")
        if st.session_state.get("pf_input") == _segreto("PORTAFOGLIO"):
            st.success("Portafoglio caricato.")
        else:
            _cod = st.text_input("Codice", type="password", key="pf_codice")
            if st.button("Carica portafoglio e regole", key="pf_carica"):
                if _cod == _segreto("PORTAFOGLIO_CODICE"):
                    st.session_state["pf_input"] = _segreto("PORTAFOGLIO")
                    st.session_state["regole"] = _segreto("REGOLE")
                    st.rerun()
                else:
                    st.error("Codice non corretto.")
    st.header("Teatro di crisi")
    _teatro = st.selectbox("Mostra", ["Tutti", *TEATRI], index=0,
                       help="Filtra mappa, notizie, stretti e mercati sul teatro scelto (paesi e parole chiave)")
    if DATI_URL and "raw.githubusercontent.com/" in DATI_URL:
        _u, _r = DATI_URL.split("raw.githubusercontent.com/")[1].split("/")[:2]
        _pages = f"https://{_u}.github.io/{_r}/"
        st.markdown(f"[Report PDF settimanale]({_pages}report_settimanale.pdf) · [English version]({_pages}en/) · "
                    f"[API dei segnali]({_pages}api/)")
pagina(_teatro)
