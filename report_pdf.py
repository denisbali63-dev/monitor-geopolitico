"""
Report settimanale in PDF (fpdf2 + matplotlib, entrambi gratuiti).
Lo crea il motore ogni lunedi' (primo ciclo dopo le 6:00 UTC) in docs/report_settimanale.pdf, pubblicato su GitHub
Pages; si puo' anche lanciare a mano:  python report_pdf.py  (legge i file in gdelt_live_dati/realtime).
"""
from __future__ import annotations

import io
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

DIR = Path(__file__).resolve().parent / "gdelt_live_dati" / "realtime"


def _t(x) -> str:
    """Testo compatibile con i caratteri latin-1 dei font standard del PDF."""
    s = str(x)
    for a, b in {"→": "->", "–": "-", "—": "-", "’": "'", "‘": "'", "“": '"', "”": '"',
                 "≤": "<=", "≥": ">=", "…": "...", "·": "-"}.items():
        s = s.replace(a, b)
    return s.encode("latin-1", "replace").decode("latin-1")


def _z(v, d=1) -> str:
    try:
        return "n.d." if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:+.{d}f}"
    except TypeError:
        return str(v)


def _grafico(storia: pd.DataFrame) -> bytes | None:
    if storia.empty:
        return None
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    h = storia.copy()
    h["ora"] = pd.to_datetime(h["ora"], utc=True)
    h = h[h["ora"] > h["ora"].max() - pd.Timedelta(days=7)]
    fig, ax = plt.subplots(figsize=(7.5, 2.6), dpi=150)
    ax.plot(h["ora"], h["indice"], lw=0.8, color="#0d7680", label="sorpresa (1 ora)")
    ax.plot(h["ora"], h["pressione"], lw=2, color="#990f3d", label="pressione (24 ore)")
    ax.axhline(2, ls="--", lw=0.8, color="#990f3d")
    ax.legend(loc="upper left", fontsize=7, frameon=False)
    ax.tick_params(labelsize=7)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    fig.tight_layout()
    b = io.BytesIO()
    fig.savefig(b, format="png")
    plt.close(fig)
    return b.getvalue()


def crea_pdf(S: dict, storia: pd.DataFrame, feed: pd.DataFrame, prev: dict | None, bt: dict | None, path: Path) -> Path:
    from fpdf import FPDF
    g = S["gdelt"]
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(True, 15)
    pdf.add_page()
    W = pdf.w - 2 * pdf.l_margin

    def titolo(t, size=11):
        pdf.ln(2)
        pdf.set_font("Helvetica", "B", size)
        pdf.cell(0, 7, _t(t), new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 9)

    def testo(t):
        pdf.set_font("Helvetica", "", 9)
        pdf.multi_cell(W, 4.6, _t(t), new_x="LMARGIN", new_y="NEXT")

    def tabella(righe, larghezze):
        pdf.set_font("Helvetica", "", 8)
        for i, r in enumerate(righe):
            pdf.set_font("Helvetica", "B" if i == 0 else "", 8)
            for v, w in zip(r, larghezze):
                pdf.cell(w, 5, _t(v)[:int(w / 1.6)], border="B")
            pdf.ln(5)

    oggi = datetime.now(timezone.utc)
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 9, _t("Rischio geopolitico: report settimanale"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    testo(f"Generato il {oggi:%d/%m/%Y %H:%M} UTC dal monitor automatico. Fonti: GDELT 2.0, IMF PortWatch, Yahoo Finance, "
          "GPR Caldara-Iacoviello, EIA. Regole di lavoro trasparenti: non e' consulenza finanziaria ne' un modello attuariale.")

    pres, reg = S.get("pressioni", {}), S.get("regime", {})
    titolo("1. Stato")
    testo(f"Stato: {S['stato']}. Regime: {reg.get('regime', 'n.d.')}. Sorpresa ultima ora {_z(g['indice'])}; pressione "
          f"24 ore {_z(pres.get('p24'))}, 7 giorni {_z(pres.get('p7'))}, 30 giorni {_z(pres.get('p30'))}. "
          f"Canale piu' sopra la norma: {g['canale']}.")
    png = _grafico(storia)
    if png:
        pdf.image(io.BytesIO(png), w=W)

    titolo("2. Teatri di crisi (notizie dell'ultima ora, z)")
    te = sorted(g.get("teatri", {}).items(), key=lambda kv: -(kv[1]["z"] if kv[1]["z"] == kv[1]["z"] else -99))
    righe = [("teatro", "notizie", "z", "prob. allerta 7 giorni")]
    pmap = {s_["serie"]: s_ for s_ in (prev or {}).get("serie", [])}
    for k, v in te:
        p7 = pmap.get(k, {}).get("orizzonti", {}).get("7 giorni", {})
        pr = f"{p7['probabilita']:.0%} ({p7['banda_90'][0]:.0%}-{p7['banda_90'][1]:.0%})" if p7.get("banda_90") else "n.d."
        righe.append((k, v["n"], _z(v["z"]), pr))
    tabella(righe, [70, 25, 25, 60])

    cor = S.get("corridoi", {})
    if cor.get("stretti"):
        titolo(f"3. Stretti e rotte (transiti IMF PortWatch fino al {cor.get('ultimo_giorno')})")
        righe = [("stretto", "navi/giorno 7g", "vs 3 anni", "z transiti", "z notizie", "rischio")]
        for k, v in sorted(cor["stretti"].items(), key=lambda kv: -(kv[1]["rischio"] if kv[1]["rischio"] == kv[1]["rischio"] else -1)):
            righe.append((k, f"{v['transiti_7g']:.0f}", f"{v['variazione_pct']:+.0f}%", _z(v["z_transiti"]), _z(v["z_notizie"]),
                          "n.d." if v["rischio"] != v["rischio"] else f"{v['rischio']:.1f}"))
        tabella(righe, [48, 28, 25, 25, 25, 25])

    titolo("4. Lato assicurativo")
    righe = [("linea", "livello", "indicatore")]
    for r in S.get("assicurazioni", {}).get("linee", []):
        righe.append((r["linea"], r["livello"], r["indicatore"]))
    tabella(righe, [55, 22, 103])
    pan = S.get("panieri", {})
    if pan:
        testo("Panieri oggi rispetto al mercato (punti): " + ", ".join(
            f"{k} {v['relativo_giorno']:+.2f}" for k, v in pan.items() if v["relativo_giorno"] == v["relativo_giorno"]) + ".")

    if prev:
        titolo("5. Previsioni (indice giornaliero, verificate fuori campione)")
        s0 = prev["serie"][0]
        for oriz, v in s0.get("orizzonti", {}).items():
            if "probabilita" not in v:
                continue
            ver = v.get("verifica", {})
            testo(f"Indice globale sopra {prev['soglia']:g} entro {oriz}: {v['probabilita']:.0%} "
                  f"(banda {v['banda_90'][0]:.0%}-{v['banda_90'][1]:.0%}; frequenza storica {v['frequenza_storica']:.0%}). "
                  f"Fuori campione: skill sul Brier {_z(ver.get('skill'), 2)}, AUC {ver.get('auc', float('nan')):.2f}.")
        m = prev.get("mercati", {})
        if m.get("mercati"):
            testo(f"Movimenti dei mercati nei 5 giorni dopo giorni con l'indice nella stessa fascia di oggi "
                  f"({m['fascia_oggi']} di 5): " + "; ".join(
                      f"{x['mercato']} mediana {x['mediana']:+.1f}% (10-90%: {x['p10']:+.1f}/{x['p90']:+.1f})"
                      for x in m["mercati"][:6]) + ".")
    if bt and bt.get("complessivo"):
        titolo("6. Backtest walk-forward delle allerte")
        righe = [("mercato", "giorni", "allerte", "media allerte %", "media tutti %", "t")]
        for r in bt["complessivo"]:
            if r["tipo"] == "operativa" and r["orizzonte"] == 5:
                righe.append((r["mercato"], 5, r["n_allerte"], _z(r["media_allerte"], 2), _z(r["media_tutti"], 2), _z(r["t"], 2)))
        tabella(righe, [50, 20, 20, 32, 32, 20])
        testo("t oltre +-2 indica una differenza difficile da attribuire al caso; con poche allerte i risultati sono fragili.")

    if not feed.empty:
        titolo("7. Notizie piu' rilevanti (ultime 24 ore)")
        f = feed.copy()
        if "internazionale" in f:
            f = f[f["internazionale"].fillna(True).astype(bool)]
        for _, r in f.sort_values("impatto", ascending=False).head(8).iterrows():
            testo(f"- {r['titolo'] if isinstance(r['titolo'], str) and r['titolo'] else r['url']} "
                  f"(impatto {r['impatto']:.1f})")
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))
    return path


if __name__ == "__main__":
    S = json.loads((DIR / "stato.json").read_text())
    leggi = lambda n: pd.read_csv(DIR / n) if (DIR / n).exists() else pd.DataFrame()  # noqa: E731
    leggi_j = lambda n: json.loads((DIR / n).read_text()) if (DIR / n).exists() else None  # noqa: E731
    p = crea_pdf(S, leggi("indice_storia.csv"), leggi("feed.csv"), leggi_j("previsioni.json"), leggi_j("backtest_storico.json"),
                 Path(__file__).resolve().parent / "docs" / "report_settimanale.pdf")
    print("Creato", p)
