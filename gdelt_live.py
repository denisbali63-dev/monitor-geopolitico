"""
GDELT LIVE  -  monitor giornaliero del rischio geopolitico
========================================================================
Ogni mattina:
  1. scarica il file eventi GDELT del giorno prima (gratuito, nessun account:
     http://data.gdeltproject.org/events/AAAAMMGG.export.CSV.zip, ~7 MB);
  2. calcola quota di eventi conflittuali e tono medio;
  3. costruisce l'indice di SORPRESA rispetto agli ultimi N giorni (z-score);
  4. se supera la soglia (default 2 sigma) apre un'ALLERTA;
  5. propone il canale economico piu' probabile (parole chiave negli URL
     delle notizie conflittuali) e lo collega ai risultati della tesi;
  6. scrive un report HTML e manda una notifica sul Mac.

Primo uso (scarica lo storico per la baseline, circa 7 MB al giorno):
    python3 gdelt_live.py --inizializza 60
Controllo che il parsing sia corretto su un giorno di riferimento:
    python3 gdelt_live.py --verifica
Uso quotidiano (anche automatico, vedi LEGGIMI.md):
    python3 gdelt_live.py
Un giorno specifico:
    python3 gdelt_live.py --giorno 2026-12-10

IMPORTANTE (onesta' metodologica)
- Questo indice live replica la LOGICA dell'indice della tesi (sorpresa
  conflittuale, quota + tono, z-score, filtro sui giorni a basso volume al 25°
  percentile) ma non la formula esatta di 04_indice_gdelt.m, che va portata qui
  se si vuole la stessa scala. I valori non sono confrontabili 1:1 con la serie
  2015-2025 della tesi.
- Il canale e' un SUGGERIMENTO da regole su parole chiave: va confermato a mano
  leggendo le notizie elencate nel report.
- Le azioni suggerite derivano da medie storiche in campione (event study della
  tesi). Non sono state testate fuori campione e non sono consulenza finanziaria.
"""

from __future__ import annotations

import argparse
import html
import io
import json
import re
import subprocess
import sys
import urllib.request
import warnings
import zipfile
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore", category=RuntimeWarning)  # z-score su baseline costanti

URL_V1 = "http://data.gdeltproject.org/events/{d}.export.CSV.zip"
DIR = Path(__file__).resolve().parent / "gdelt_live_dati"
STORICO = DIR / "storico_live.csv"

# Posizioni delle colonne nel file giornaliero GDELT 1.0 (58 colonne, verificate sul file 20261210)
C_ROOT, C_QUAD, C_ARTICLES, C_TONE, C_GEO, C_URL = 28, 29, 33, 34, 51, 57

# Valori di controllo per --verifica, calcolati in modo indipendente sul file 20261210
VERIFICA = {"giorno": "2026-12-10", "n_totali": 115926, "n_conf_quad": 29817, "n_conf_cameo": 17685,
            "tono_conf": -4.0836}

# --------------------------------------------------------------------------
# Canali economici: parole chiave cercate negli URL delle notizie conflittuali
# --------------------------------------------------------------------------
CANALI = {
    "energia": ["oil", "gas", "pipeline", "refinery", "refiner", "opec", "lng", "crude", "energy", "tanker",
                "hormuz", "brent", "nordstream", "nord-stream", "power-plant", "grid", "petrol", "fuel"],
    "commercio": ["tariff", "tariffs", "sanction", "sanctions", "trade", "export", "exports", "import", "embargo",
                  "shipping", "port", "suez", "red-sea", "houthi", "houthis", "supply-chain", "chip", "chips",
                  "semiconductor", "customs", "blockade"],
    "sistemico": ["invasion", "invade", "invades", "nuclear", "nato", "world-war", "escalation", "escalate",
                  "mobilisation", "mobilization", "missile", "missiles", "ballistic", "troops", "declares-war",
                  "default", "bank-run", "contagion", "martial-law"],
    "politico": ["election", "elections", "coup", "protest", "protests", "parliament", "impeachment", "impeach",
                 "referendum", "resigns", "resignation", "government-collapse", "no-confidence", "vote"],
    "contenuto": ["terror", "terrorist", "attack", "shooting", "gunman", "bombing", "stabbing", "hostage",
                  "massacre", "explosion"],
}

# Risultati VERIFICATI della tesi (sintesi, luglio 2026) usati per i segnali
ESITI_TESI = {
    "sistemico": dict(
        evidenza="CAR (-5,+5): S&P 500 -5,90%, Euro Stoxx 50 -10,59% (signif. 5%); si amplifica fino a -17% e -24% su (-5,+15).",
        portafoglio="Ridurre il beta azionario, soprattutto Europa; valutare put su Euro Stoxx 50; negli USA la tesi osserva fuga verso la qualita' (oro, Treasury).",
        ipo="Rinviare le quotazioni in pipeline: le IPO reagiscono agli atti materializzati (H4).",
        assicurazioni="Trigger parametrico attivo. Controllare l'accumulo tra aree e linee: e' il canale che colpisce USA ed Europa insieme. Stress ORSA con lo scenario sistemico."),
    "energia": dict(
        evidenza="CAR (-5,+5): S&P 500 -4,60%, Euro Stoxx 50 -6,87%, non significativo nell'aggregato (alta varianza).",
        portafoglio="Europa piu' esposta degli USA: sottopesare i settori energivori europei, monitorare Brent e gas TTF.",
        ipo="Prudenza sulle IPO di settori energivori; segnale meno forte del sistemico.",
        assicurazioni="Esposizioni trade credit ed energy verso i paesi coinvolti; scenario ORSA energia (stima incerta)."),
    "commercio": dict(
        evidenza="Nessun CAR medio stimato per questo canale; dalle matrici settoriali gli USA soffrono di piu' sul canale commercio.",
        portafoglio="Controllare i settori esportatori e le catene di fornitura esposte.",
        ipo="Nessuna indicazione verificata.",
        assicurazioni="Credito all'esportazione e marine cargo verso le rotte e i paesi citati nelle notizie."),
    "politico": dict(
        evidenza="CAR che converge a zero: nessun canale economico diretto.",
        portafoglio="Nessuna azione: evitare reazioni eccessive a un evento di forte eco mediatica.",
        ipo="Nessuna indicazione.",
        assicurazioni="Rilevante solo per coperture political risk sul paese specifico."),
    "contenuto": dict(
        evidenza="CAR che converge a zero (es. eventi di grande eco ma economicamente circoscritti).",
        portafoglio="Nessuna azione sul portafoglio aggregato.",
        ipo="Nessuna indicazione.",
        assicurazioni="Coperture terrorism e property locali; impatto di mercato atteso limitato."),
}


# --------------------------------------------------------------------------
# Download e statistiche giornaliere
# --------------------------------------------------------------------------
def scarica(d: date) -> pd.DataFrame:
    url = URL_V1.format(d=d.strftime("%Y%m%d"))
    req = urllib.request.Request(url, headers={"User-Agent": "gdelt-live-tesi/1.0"})
    with urllib.request.urlopen(req, timeout=180) as r:
        raw = r.read()
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        with z.open(z.namelist()[0]) as f:
            return leggi(f)


def leggi(f) -> pd.DataFrame:
    df = pd.read_csv(f, sep="\t", header=None, dtype=str, quoting=3, on_bad_lines="skip",
                     usecols=[C_ROOT, C_QUAD, C_ARTICLES, C_TONE, C_GEO, C_URL])
    df.columns = ["root", "quad", "articles", "tone", "geo", "url"]
    df["root"] = pd.to_numeric(df["root"], errors="coerce")
    df["quad"] = pd.to_numeric(df["quad"], errors="coerce")
    df["articles"] = pd.to_numeric(df["articles"], errors="coerce").fillna(1)
    df["tone"] = pd.to_numeric(df["tone"], errors="coerce")
    return df


def tokens(url: str) -> set[str]:
    u = str(url).lower()
    u = re.sub(r"^https?://[^/]+", "", u)  # solo il percorso, non il dominio
    parts = set(re.split(r"[^a-z0-9]+", u))
    # anche bigrammi con trattino (es. red-sea, nord-stream)
    words = [w for w in re.split(r"[^a-z0-9]+", u) if w]
    parts |= {f"{a}-{b}" for a, b in zip(words, words[1:])}
    return parts


def statistiche(df: pd.DataFrame, d: date) -> tuple[dict, dict]:
    conf_q = df["quad"].isin([3, 4])
    conf_c = df["root"].between(13, 20)
    mat = df["quad"] == 4
    st = dict(data=d.isoformat(), n_totali=len(df), n_conf_quad=int(conf_q.sum()),
              n_conf_cameo=int(conf_c.sum()), n_conf_materiale=int(mat.sum()),
              tono_conf=float(df.loc[conf_q, "tone"].mean()))
    # canali: URL unici delle notizie di conflitto materiale, pesati per numero di articoli
    m = df.loc[mat].groupby("url")["articles"].sum()
    punti = Counter()
    esempi = {k: [] for k in CANALI}
    for url, w in m.sort_values(ascending=False).items():
        t = tokens(url)
        for ch, kws in CANALI.items():
            if t.intersection(kws):
                punti[ch] += w
                if len(esempi[ch]) < 5:
                    esempi[ch].append(url)
    tot = sum(punti.values()) or 1
    for ch in CANALI:
        st[f"quota_{ch}"] = punti[ch] / tot
    paesi = df.loc[mat, "geo"].dropna().value_counts().head(8)
    dettaglio = dict(esempi=esempi, paesi=paesi.to_dict(),
                     top_url=m.sort_values(ascending=False).head(12).index.tolist())
    return st, dettaglio


# --------------------------------------------------------------------------
# Altre fonti gratuite (URL e colonne verificati l'11/12/2026)
# --------------------------------------------------------------------------
URL_GPR = "https://www.matteoiacoviello.com/gpr_files/data_gpr_daily_recent.xls"
URL_FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={id}&cosd={da}"
SERIE_FRED = {"VIXCLS": "VIX (volatilita' S&P 500)", "OVXCLS": "OVX (volatilita' petrolio)",
              "GVZCLS": "GVZ (volatilita' oro)", "DCOILBRENTEU": "Brent (USD/barile)"}


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "gdelt-live-tesi/1.0"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def _z_ultimo(x: pd.Series, giorni: int = 365) -> dict:
    x = x.dropna()
    base = x.iloc[-giorni - 1:-1]
    return dict(data=x.index[-1].date().isoformat(), valore=float(x.iloc[-1]),
                z=float((x.iloc[-1] - base.mean()) / base.std()),
                percentile=float((base < x.iloc[-1]).mean() * 100),
                var_5g=float(x.iloc[-1] / x.iloc[-6] - 1) * 100 if len(x) > 6 else float("nan"))


def fonti_esterne() -> dict:
    """GPR giornaliero (Caldara-Iacoviello) e serie di mercato FRED. Ogni fonte che
    fallisce viene saltata: il monitor GDELT funziona comunque."""
    out = {}
    try:
        g = pd.read_excel(io.BytesIO(_get(URL_GPR)))  # richiede xlrd
        g.index = pd.to_datetime(g["DAY"].astype(str), format="%Y%m%d")
        for c in ("GPRD", "GPRD_ACT", "GPRD_THREAT"):
            out[c] = _z_ultimo(g[c].astype(float).rolling(7).mean())  # media 7 giorni, come GPRD_MA7
    except Exception as ex:  # noqa: BLE001
        out["errore_GPR"] = str(ex)
    da = (date.today() - timedelta(days=800)).isoformat()
    for sid in SERIE_FRED:
        try:
            f = pd.read_csv(io.BytesIO(_get(URL_FRED.format(id=sid, da=da))), na_values=".")
            f.index = pd.to_datetime(f.iloc[:, 0])
            out[sid] = _z_ultimo(pd.to_numeric(f.iloc[:, 1], errors="coerce"))
        except Exception as ex:  # noqa: BLE001
            out[f"errore_{sid}"] = str(ex)
    return out


def conferme(canale: str, fx: dict, z_gdelt: float) -> dict:
    """Combina le fonti: indice composito (media degli z disponibili) e conferma di mercato
    coerente con il canale. Regole di lavoro, non testate fuori campione."""
    zs = {"GDELT live": z_gdelt}
    if "GPRD_ACT" in fx:
        zs["GPR ACT (7g)"] = fx["GPRD_ACT"]["z"]
    if "VIXCLS" in fx:
        zs["VIX"] = fx["VIXCLS"]["z"]
    composito = float(np.nanmean(list(zs.values())))
    mercato = {"energia": ["OVXCLS", "DCOILBRENTEU"], "sistemico": ["VIXCLS", "GVZCLS"],
               "commercio": ["VIXCLS"], "politico": ["VIXCLS"], "contenuto": ["VIXCLS"]}[canale]
    conf = [SERIE_FRED[m] for m in mercato if m in fx and fx[m]["z"] > 1]
    return dict(z=zs, composito=composito, conferma_mercato=conf)


# --------------------------------------------------------------------------
# Indice di sorpresa
# --------------------------------------------------------------------------
def indice(storico: pd.DataFrame, finestra: int, definizione: str) -> pd.DataFrame:
    s = storico.sort_values("data").reset_index(drop=True).copy()
    num = "n_conf_quad" if definizione == "quadclass" else "n_conf_cameo"
    s["quota_conf"] = s[num] / s["n_totali"]
    out = []
    for i in range(len(s)):
        base = s.iloc[max(0, i - finestra): i]
        if len(base) < 20:
            out.append((np.nan, np.nan, np.nan, np.nan))
            continue
        zq = (s.at[i, "quota_conf"] - base["quota_conf"].mean()) / base["quota_conf"].std()
        zt = -(s.at[i, "tono_conf"] - base["tono_conf"].mean()) / base["tono_conf"].std()  # tono piu' negativo = piu' rischio
        affid = s.at[i, "n_totali"] >= base["n_totali"].quantile(0.25)
        zc = [(s.at[i, f"quota_{ch}"] - base[f"quota_{ch}"].mean()) / base[f"quota_{ch}"].std() for ch in CANALI]
        out.append((zq, zt, (zq + zt) / 2, int(affid), *zc))
    s[["z_quota", "z_tono", "indice_live", "affidabile", *[f"z_{ch}" for ch in CANALI]]] = pd.DataFrame(out)
    return s


def canale_probabile(riga: pd.Series) -> tuple[str, float]:
    """Il canale le cui notizie sono piu' sopra la norma (z rispetto alla baseline).
    Sulla quota grezza vincerebbe quasi sempre 'contenuto' (cronaca), quindi si usa l'eccesso."""
    z = {ch: riga.get(f"z_{ch}", np.nan) for ch in CANALI}
    z = {k: v for k, v in z.items() if pd.notna(v)}
    if not z:
        return "contenuto", float("nan")
    ch = max(z, key=z.get)
    return ch, z[ch]


# --------------------------------------------------------------------------
# Report e notifica
# --------------------------------------------------------------------------
def report(s: pd.DataFrame, det: dict, soglia: float, fx: dict) -> tuple[Path, bool, str]:
    r = s.iloc[-1]
    ch, peso = canale_probabile(r)
    allerta = bool(r["indice_live"] > soglia and r["affidabile"] == 1)
    e = ESITI_TESI[ch]
    e_ = lambda x: html.escape(str(x))  # noqa: E731
    cf = conferme(ch, fx, float(r["indice_live"]))
    nomi = {"GPRD": "GPR giornaliero (7g)", "GPRD_ACT": "GPR atti (7g)", "GPRD_THREAT": "GPR minacce (7g)", **SERIE_FRED}
    righe_fx = "".join(f"<tr><td style='text-align:left'>{e_(nomi[k])}</td><td>{e_(v['data'])}</td><td>{v['valore']:.1f}</td>"
                       f"<td>{v['z']:+.2f}</td><td>{v['percentile']:.0f}°</td><td>{v['var_5g']:+.1f}%</td></tr>"
                       for k, v in fx.items() if not k.startswith("errore"))
    err_fx = "; ".join(e_(k.replace("errore_", "")) for k in fx if k.startswith("errore"))
    conf_txt = (", ".join(cf["conferma_mercato"]) + " sopra la norma") if cf["conferma_mercato"] else "nessuna serie di mercato coerente con il canale e' sopra la norma"
    righe = "".join(f"<tr><td>{e_(x.data)}</td><td>{x.indice_live:.2f}</td><td>{x.quota_conf * 100:.1f}%</td>"
                    f"<td>{x.tono_conf:.2f}</td></tr>" for x in s.tail(15).iloc[::-1].itertuples())
    ex = "".join(f"<li><b>{e_(k)}</b> ({r[f'quota_{k}'] * 100:.0f}%): " +
                 ", ".join(f'<a href="{e_(u)}">{e_(u[:90])}</a>' for u in v[:3]) + "</li>"
                 for k, v in det["esempi"].items() if v)
    top = "".join(f'<li><a href="{e_(u)}">{e_(u[:110])}</a></li>' for u in det["top_url"])
    paesi = ", ".join(f"{e_(k)} ({v})" for k, v in det["paesi"].items())
    stato = "ALLERTA" if allerta else "nessuna allerta"
    col = "#990f3d" if allerta else "#0d7680"
    body = f"""<!DOCTYPE html><html lang="it"><head><meta charset="utf-8"><title>GDELT live {e_(r.data)}</title>
<style>body{{font:16px/1.5 -apple-system,Helvetica,sans-serif;max-width:860px;margin:30px auto;padding:0 16px;color:#1a1817;background:#fff8f5}}
h1{{font-size:30px;margin:0}}.s{{color:{col};font-weight:800}}table{{border-collapse:collapse}}td,th{{padding:4px 10px;border-bottom:1px solid #e8c4b9;text-align:right}}
.box{{background:#ffe3dc;padding:12px 16px;border-radius:8px;margin:14px 0}}small{{color:#5b524e}}</style></head><body>
<h1>Rischio geopolitico, {e_(r.data)}: <span class="s">{stato}</span></h1>
<p>Indice live <b>{r.indice_live:.2f}</b> (soglia {soglia:g}). Quota conflittuale {r.quota_conf * 100:.1f}% (z {r.z_quota:.2f}),
tono medio dei conflitti {r.tono_conf:.2f} (z {r.z_tono:.2f}). Giorno {'affidabile' if r.affidabile == 1 else 'a basso volume, non affidabile'}.</p>
<div class="box"><b>Canale probabile: {e_(ch)}</b> (notizie del canale a {peso:+.1f} dev. std dalla norma). Da confermare leggendo le notizie sotto.<br>
<b>Conferma di mercato:</b> {conf_txt}. <b>Indice composito</b> (media z di GDELT, GPR atti, VIX): {cf['composito']:+.2f}.<br>
<b>Cosa dice la tesi:</b> {e_(e['evidenza'])}<br><b>Portafoglio:</b> {e_(e['portafoglio'])}<br><b>IPO:</b> {e_(e['ipo'])}<br>
<b>Assicurazioni:</b> {e_(e['assicurazioni'])}</div>
<p><small>{'Senza allerta le indicazioni sono solo informative.' if not allerta else ''} Segnali derivati da medie storiche in campione,
non testati fuori campione; non sono consulenza finanziaria.</small></p>
<h3>Altre fonti (z e percentile rispetto all'ultimo anno)</h3>
<table><tr><th style='text-align:left'>serie</th><th>ultimo dato</th><th>valore</th><th>z</th><th>percentile</th><th>5 giorni</th></tr>{righe_fx}</table>
<p><small>GPR: Caldara e Iacoviello, aggiornato con qualche giorno di ritardo. Mercati: FRED. {('Non disponibili oggi: ' + err_fx) if err_fx else ''}</small></p>
<h3>Paesi piu' citati negli eventi di conflitto materiale</h3><p>{paesi} <small>(codici FIPS)</small></p>
<h3>Esempi per canale</h3><ul>{ex}</ul><h3>Notizie con piu' articoli</h3><ol>{top}</ol>
<h3>Ultimi 15 giorni</h3><table><tr><th>data</th><th>indice</th><th>quota conf.</th><th>tono</th></tr>{righe}</table>
</body></html>"""
    p = DIR / "report" / f"report_{r.data}.html"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body, encoding="utf-8")
    (DIR / "report" / "ultimo.html").write_text(body, encoding="utf-8")
    return p, allerta, ch


def notifica(titolo: str, testo: str) -> None:
    if sys.platform != "darwin":
        return
    t = testo.replace('"', "'")
    subprocess.run(["osascript", "-e", f'display notification "{t}" with title "{titolo}"'], check=False)


# --------------------------------------------------------------------------
# Comandi
# --------------------------------------------------------------------------
def carica_storico() -> pd.DataFrame:
    return pd.read_csv(STORICO) if STORICO.exists() else pd.DataFrame()


def aggiungi(d: date, storico: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    if not storico.empty and d.isoformat() in set(storico["data"]):
        det_p = DIR / "dettagli" / f"{d.isoformat()}.json"
        return storico, json.loads(det_p.read_text()) if det_p.exists() else dict(esempi={}, paesi={}, top_url=[])
    df = scarica(d)
    st_, det = statistiche(df, d)
    storico = pd.concat([storico, pd.DataFrame([st_])], ignore_index=True).sort_values("data")
    DIR.mkdir(exist_ok=True)
    storico.to_csv(STORICO, index=False)
    (DIR / "dettagli").mkdir(exist_ok=True)
    (DIR / "dettagli" / f"{d.isoformat()}.json").write_text(json.dumps(det))
    return storico, det


def main() -> None:
    ap = argparse.ArgumentParser(description="Monitor giornaliero GDELT")
    ap.add_argument("--giorno", help="AAAA-MM-GG (default: ieri)")
    ap.add_argument("--inizializza", type=int, metavar="N", help="scarica gli ultimi N giorni per la baseline")
    ap.add_argument("--verifica", action="store_true", help="controlla il parsing su un giorno di riferimento")
    ap.add_argument("--soglia", type=float, default=2.0)
    ap.add_argument("--finestra", type=int, default=90, help="giorni della baseline (default 90)")
    ap.add_argument("--definizione", choices=["quadclass", "cameo"], default="quadclass",
                    help="conflittuale = QuadClass 3/4 oppure CAMEO 13-20 (allinearla alla tesi)")
    a = ap.parse_args()

    if a.verifica:
        df = scarica(date.fromisoformat(VERIFICA["giorno"]))
        st_, _ = statistiche(df, date.fromisoformat(VERIFICA["giorno"]))
        ok = True
        for k in ("n_totali", "n_conf_quad", "n_conf_cameo"):
            esito = st_[k] == VERIFICA[k]
            ok &= esito
            print(f"{k:14s} atteso {VERIFICA[k]:>8}  ottenuto {st_[k]:>8}  {'OK' if esito else 'DIVERSO'}")
        esito = abs(st_["tono_conf"] - VERIFICA["tono_conf"]) < 1e-3
        ok &= esito
        print(f"{'tono_conf':14s} atteso {VERIFICA['tono_conf']:>8}  ottenuto {st_['tono_conf']:8.4f}  {'OK' if esito else 'DIVERSO'}")
        print("VERIFICA SUPERATA" if ok else "VERIFICA FALLITA: controllare il tracciato GDELT")
        sys.exit(0 if ok else 1)

    storico = carica_storico()
    ieri = date.today() - timedelta(days=1)
    if a.inizializza:
        for i in range(a.inizializza, 0, -1):
            d = ieri - timedelta(days=i)
            try:
                storico, _ = aggiungi(d, storico)
                print("scaricato", d)
            except Exception as ex:  # noqa: BLE001
                print("saltato", d, ex)

    d = date.fromisoformat(a.giorno) if a.giorno else ieri
    try:
        storico, det = aggiungi(d, storico)
    except Exception as ex:  # noqa: BLE001
        print(f"File GDELT del {d} non disponibile ({ex}). GDELT lo pubblica di solito entro le 7 del mattino (ora USA Est).")
        sys.exit(1)

    s = indice(storico, a.finestra, a.definizione)
    s = s[s["data"] <= d.isoformat()]
    if s["indice_live"].isna().iloc[-1]:
        print(f"Storico troppo corto ({len(s)} giorni): servono almeno 20 giorni. Eseguire --inizializza 60.")
        sys.exit(1)
    s.to_csv(DIR / "indice_live.csv", index=False)
    fx = fonti_esterne()
    p, allerta, ch = report(s, det, a.soglia, fx)
    r = s.iloc[-1]
    msg = f"{r.data}: indice {r.indice_live:.2f}, canale probabile {ch}"
    print(("ALLERTA  " if allerta else "ok  ") + msg)
    print("Report:", p)
    if allerta:
        notifica("Allerta geopolitica", msg)


if __name__ == "__main__":
    main()
