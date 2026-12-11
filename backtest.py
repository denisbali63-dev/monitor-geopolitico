"""
BACKTEST FUORI CAMPIONE dell'indice GDELT della tesi (miglioramenti 5 e 6)
=========================================================================
Usa dataset_completo.csv (indice GDELT giornaliero 2015-2025 + GPR + rendimenti).

1. Allerte: soglia k-sigma stimata SOLO sul periodo di stima (default fino al
   31/12/2020); le allerte del periodo di verifica (2021-2025) sono quindi fuori
   campione. Per ogni allerta: CAR (-5,+5) con modello a media costante.
   Confronto con giorni qualsiasi del periodo di verifica (quota di CAR negativi).
2. Indice composito: regressione OLS (Newey-West) del rendimento dei 5 giorni
   successivi su z(GDELT), z(GPR ACT) e z(variazione VIX), stimata sul periodo di
   stima e valutata fuori campione (R² OOS alla Campbell-Thompson, rendimento medio
   quando il composito e' nel decile piu' alto). I pesi vengono salvati in
   gdelt_live_dati/pesi_composito.json e usati dal monitor in tempo reale.
3. Walk-forward: soglia e pesi ristimati ogni anno usando solo gli anni precedenti.

Uso:
    python3 backtest.py ~/Tesi/dati/dataset_completo.csv
    python3 backtest.py dataset_completo.csv --split 2021-01-01 --mercato stoxx50_ret --k 2

Il risultato puo' anche essere negativo: e' esattamente l'informazione che serve.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm

OUT = Path(__file__).resolve().parent / "gdelt_live_dati"


def carica(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    dc = next((c for c in df.columns if c.lower() in ("data", "date")), df.columns[0])
    df.index = pd.to_datetime(df[dc])
    return df.drop(columns=[dc]).apply(pd.to_numeric, errors="coerce").sort_index()


def colonna(df: pd.DataFrame, *pat: str) -> str | None:
    return next((c for c in df.columns if all(p in c.lower() for p in pat)), None)


def declustera(date_idx: pd.DatetimeIndex, pos: np.ndarray, gap: int) -> list[int]:
    keep, last = [], -10**9
    for p in pos:
        if p - last >= gap:
            keep.append(p)
            last = p
    return keep


def car(r: np.ndarray, p: int, pre=5, post=5, est=250, gap=11) -> float | None:
    if p - gap - est < 0 or p + post >= len(r):
        return None
    mu = np.nanmean(r[p - gap - est: p - gap])
    w = r[p - pre: p + post + 1]
    return float(np.nansum(w - mu)) if np.isfinite(w).sum() >= pre + post else None


def tstat(x: np.ndarray) -> float:
    x = x[np.isfinite(x)]
    return float(x.mean() / (x.std(ddof=1) / np.sqrt(len(x)))) if len(x) > 1 else float("nan")


def backtest_allerte(df, idx_c, ok_c, mkt, split, k):
    s = df[idx_c].where(df[ok_c] == 1) if ok_c else df[idx_c]
    train = s[s.index < split].dropna()
    thr = train.mean() + k * train.std()
    r = df[mkt].values
    pos_all = np.flatnonzero((s > thr).values)
    pos = declustera(df.index, pos_all, 11)
    rows = []
    for p in pos:
        c = car(r, p)
        if c is not None:
            rows.append(dict(data=df.index[p].date().isoformat(), indice=float(s.iloc[p]), CAR=c,
                             periodo="verifica" if df.index[p] >= split else "stima"))
    ev = pd.DataFrame(rows)
    # confronto: tutti i giorni del periodo di verifica come pseudo-eventi
    test_pos = np.flatnonzero(df.index >= split)
    base = np.array([c for p in test_pos[::3] if (c := car(r, p)) is not None])
    res = dict(soglia=float(thr), media_stima=float(train.mean()), sd_stima=float(train.std()))
    for per in ("stima", "verifica"):
        e = ev[ev["periodo"] == per]["CAR"].values if not ev.empty else np.array([])
        res[per] = dict(N=int(len(e)), CAR_medio=float(np.mean(e)) if len(e) else None,
                        t=tstat(e) if len(e) > 1 else None,
                        quota_CAR_negativi=float((e < 0).mean()) if len(e) else None)
    res["verifica_giorni_qualsiasi"] = dict(N=int(len(base)), CAR_medio=float(base.mean()),
                                           quota_CAR_negativi=float((base < 0).mean()))
    return res, ev


def backtest_composito(df, idx_c, ok_c, act_c, vix_c, mkt, split, h=5):
    X = pd.DataFrame(index=df.index)
    X["gdelt"] = df[idx_c].where(df[ok_c] == 1) if ok_c else df[idx_c]
    if act_c:
        X["gpr_act"] = df[act_c]
    if vix_c:
        X["vix"] = df[vix_c]
    y = df[mkt][::-1].rolling(h, min_periods=h).sum()[::-1].shift(-1).rename("fwd")  # t+1..t+h
    d = pd.concat([X, y], axis=1).dropna()
    tr, te = d[d.index < split], d[d.index >= split]
    mu, sd = tr[X.columns].mean(), tr[X.columns].std()
    Z = lambda q: (q[X.columns] - mu) / sd  # noqa: E731
    m = sm.OLS(tr["fwd"], sm.add_constant(Z(tr))).fit(cov_type="HAC", cov_kwds={"maxlags": h})
    pred = m.predict(sm.add_constant(Z(te), has_constant="add"))
    r2_oos = 1 - ((te["fwd"] - pred) ** 2).sum() / ((te["fwd"] - tr["fwd"].mean()) ** 2).sum()
    beta = m.params.drop("const")
    pesi = (-beta / beta.abs().sum()).to_dict()  # composito alto = rendimento atteso piu' basso
    comp_tr = (Z(tr) * pd.Series(pesi)).sum(axis=1)
    comp_te = (Z(te) * pd.Series(pesi)).sum(axis=1)
    cut = comp_tr.quantile(0.9)
    alto = te["fwd"][comp_te > cut]
    res = dict(
        orizzonte_giorni=h, N_stima=int(len(tr)), N_verifica=int(len(te)),
        beta={k: float(v) for k, v in m.params.items()}, p_value={k: float(v) for k, v in m.pvalues.items()},
        R2_stima=float(m.rsquared), R2_fuori_campione=float(r2_oos),
        rend_medio_verifica=float(te["fwd"].mean()),
        rend_medio_decile_alto=float(alto.mean()) if len(alto) else None, N_decile_alto=int(len(alto)),
        pesi=pesi, medie=mu.to_dict(), dev_std=sd.to_dict(), soglia_decile=float(cut),
    )
    return res


def walk_forward(df, idx_c, ok_c, act_c, vix_c, mkt, primo_anno, k=2.0, h=5):
    """Walk-forward: per ogni anno si stimano soglia e pesi su TUTTI gli anni precedenti
    (finestra espansiva) e si valuta solo quell'anno. Piu' severo di un unico taglio.
    Idea ripresa da SecondOrderEdge/Iran_Conflict_Dashboard e JeelPatel128/Gold-Regime-Risk-Engine."""
    righe, pred_all, y_all, ybar_all = [], [], [], []
    for anno in range(primo_anno, df.index.max().year + 1):
        ini, fin = pd.Timestamp(f"{anno}-01-01"), pd.Timestamp(f"{anno + 1}-01-01")
        sub = df[df.index < fin]
        r1, ev = backtest_allerte(sub, idx_c, ok_c, mkt, ini, k)
        r2 = backtest_composito(sub, idx_c, ok_c, act_c, vix_c, mkt, ini, h)
        # previsioni dell'anno, per l'R² fuori campione complessivo
        X = pd.DataFrame(index=sub.index)
        X["gdelt"] = sub[idx_c].where(sub[ok_c] == 1) if ok_c else sub[idx_c]
        if act_c:
            X["gpr_act"] = sub[act_c]
        if vix_c:
            X["vix"] = sub[vix_c]
        y = sub[mkt][::-1].rolling(h, min_periods=h).sum()[::-1].shift(-1)
        d = pd.concat([X, y.rename("fwd")], axis=1).dropna()
        te = d[d.index >= ini]
        Z = (te[X.columns] - pd.Series(r2["medie"])) / pd.Series(r2["dev_std"])
        b = r2["beta"]
        pred = b["const"] + sum(b[c] * Z[c] for c in X.columns)
        pred_all.append(pred)
        y_all.append(te["fwd"])
        ybar_all.append(pd.Series(d[d.index < ini]["fwd"].mean(), index=te.index))
        v = r1["verifica"]
        righe.append(dict(anno=anno, soglia=round(r1["soglia"], 2), allerte=v["N"],
                          CAR_medio=None if v["CAR_medio"] is None else round(v["CAR_medio"], 2),
                          CAR_negativi=None if v["quota_CAR_negativi"] is None else round(v["quota_CAR_negativi"], 2)))
    P, Y, B = pd.concat(pred_all), pd.concat(y_all), pd.concat(ybar_all)
    r2_oos = 1 - ((Y - P) ** 2).sum() / ((Y - B) ** 2).sum()
    return pd.DataFrame(righe), float(r2_oos)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset")
    ap.add_argument("--split", default="2021-01-01")
    ap.add_argument("--mercato", default=None, help="colonna dei rendimenti (default stoxx50_ret)")
    ap.add_argument("--k", type=float, default=2.0)
    a = ap.parse_args()
    df = carica(a.dataset)
    split = pd.Timestamp(a.split)
    idx_c = colonna(df, "corrett") or colonna(df, "indice")
    ok_c = colonna(df, "affid")
    act_c = colonna(df, "act")
    vix_c = next((c for c in df.columns if c.lower() == "vix"), None) or colonna(df, "vix")
    mkt = a.mercato or colonna(df, "stoxx") or colonna(df, "ret")
    print(f"Indice: {idx_c} | affidabile: {ok_c} | GPR ACT: {act_c} | VIX: {vix_c} | mercato: {mkt} | split: {a.split}\n")

    tot_c = colonna(df, "totali")
    if tot_c:
        yr = df.groupby(df.index.year)
        diag = pd.DataFrame({"eventi_medi": yr[tot_c].mean().round(0), "indice_medio": yr[idx_c].mean().round(3)})
        if ok_c:
            diag["%_non_affidabili"] = ((1 - yr[ok_c].mean()) * 100).round(1)
        print("DIAGNOSTICA PER ANNO (il volume GDELT cala di circa meta' tra 2016 e 2022: indice e filtro non dovrebbero avere un trend)")
        print(diag.to_string(), "\n")

    r1, ev = backtest_allerte(df, idx_c, ok_c, mkt, split, a.k)
    print(f"ALLERTE (soglia {a.k:g} sigma stimata sul periodo di stima = {r1['soglia']:.2f})")
    for per in ("stima", "verifica"):
        x = r1[per]
        if x["N"]:
            print(f"  {per:9s} N={x['N']:3d}  CAR medio {x['CAR_medio']:+.2f}%  t {x['t'] if x['t'] is None else round(x['t'], 2)}  "
                  f"CAR negativi {x['quota_CAR_negativi'] * 100:.0f}%")
        else:
            print(f"  {per:9s} nessuna allerta")
    b = r1["verifica_giorni_qualsiasi"]
    print(f"  confronto: giorni qualsiasi del periodo di verifica  CAR medio {b['CAR_medio']:+.2f}%  "
          f"CAR negativi {b['quota_CAR_negativi'] * 100:.0f}%\n")

    r2 = backtest_composito(df, idx_c, ok_c, act_c, vix_c, mkt, split)
    print(f"INDICE COMPOSITO (rendimento {mkt} nei {r2['orizzonte_giorni']} giorni successivi)")
    for k_, v in r2["beta"].items():
        print(f"  beta {k_:8s} {v:+.4f}  p {r2['p_value'][k_]:.3f}")
    print(f"  R² stima {r2['R2_stima']:.4f} | R² fuori campione {r2['R2_fuori_campione']:+.4f} "
          f"(positivo = batte la media storica)")
    if r2["rend_medio_decile_alto"] is not None:
        print(f"  verifica: rendimento medio {r2['rend_medio_verifica']:+.3f}% vs {r2['rend_medio_decile_alto']:+.3f}% "
              f"quando il composito e' nel decile piu' alto (N={r2['N_decile_alto']})")
    print("  pesi:", {k_: round(v, 3) for k_, v in r2["pesi"].items()})

    tab_wf, r2_wf = walk_forward(df, idx_c, ok_c, act_c, vix_c, mkt, split.year, a.k)
    print("\nWALK-FORWARD (soglia e pesi ristimati ogni anno sugli anni precedenti)")
    print(tab_wf.to_string(index=False))
    print(f"  R² fuori campione complessivo del composito: {r2_wf:+.4f}")
    r2["R2_walk_forward"] = r2_wf

    OUT.mkdir(exist_ok=True)
    tab_wf.to_csv(OUT / "backtest_walk_forward.csv", index=False)
    (OUT / "pesi_composito.json").write_text(json.dumps(r2, indent=1))
    (OUT / "backtest_risultati.json").write_text(json.dumps(dict(allerte=r1, composito=r2), indent=1))
    ev.to_csv(OUT / "backtest_allerte.csv", index=False)
    print(f"\nSalvati: {OUT / 'backtest_risultati.json'}, {OUT / 'backtest_allerte.csv'}, {OUT / 'pesi_composito.json'}")


if __name__ == "__main__":
    main()
