"""
ALLERTE PER TEATRO CON "COSA E' SUCCESSO IN PASSATO" E REGOLE PERSONALI
=========================================================================
Quando le notizie di un teatro di crisi sono molto sopra la norma, il monitor manda un messaggio in parole semplici:

1. cosa e' successo: teatro, quanto e' fuori dal normale, le notizie principali;
2. cosa hanno fatto in passato le coperture classiche (oro, Treasury, franco svizzero, dollaro, difesa, energia, borse)
   negli episodi storici dello stesso teatro e nei giorni di tensione del teatro dal 2022;
3. solo su Telegram (canale privato): i titoli del portafoglio personale esposti a quel teatro, il loro comportamento
   passato e le regole scritte dall'utente (segreti PORTAFOGLIO e REGOLE di GitHub Actions).

Non e' consulenza finanziaria: il monitor non decide e non suggerisce operazioni. Riporta dati passati e applica le
regole che l'utente stesso ha scritto. I dati personali non finiscono mai nell'issue di GitHub, che e' pubblica.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

# coperture classiche e mercati di confronto: simbolo Yahoo -> (nome, nota su come leggerlo)
COPERTURE = {
    "GC=F": ("Oro", ""),
    "IEF": ("Treasury USA 7-10 anni", ""),
    "EURCHF=X": ("EUR/CHF", "in calo = franco svizzero piu' forte"),
    "EURUSD=X": ("EUR/USD", "in calo = dollaro piu' forte"),
    "ITA": ("Difesa USA", ""),
    "XLE": ("Energia USA", ""),
    "BZ=F": ("Petrolio Brent", ""),
    "^STOXX50E": ("Euro Stoxx 50", ""),
    "^GSPC": ("S&P 500", ""),
}
SOGLIA_Z = 2.5          # teatro molto sopra la norma nell'ultima ora
SOGLIA_Z_RESTO = 3.0    # il "Resto del mondo" e' piu' rumoroso
MIN_NOTIZIE = 5         # con meno notizie lo z e' poco affidabile
PAUSA_ORE = 6           # un teatro non si ripete prima di 6 ore
AVVERTENZA = ("Prove deboli: nel backtest, entrare la mattina dopo un'allerta non ha dato vantaggi significativi, e gli "
              "episodi storici sono pochi e diversi tra loro. Sono dati passati, non indicazioni operative.")


def _volte(n: int) -> str:
    return "1 volta" if n == 1 else f"{n} volte"


def _pct(v: float) -> str:
    return f"{v:+.1f}%".replace(".", ",")


def teatri_in_allerta(g: dict, stato_path: Path, resto: str = "Resto del mondo") -> list[str]:
    """Teatri sopra soglia e non avvisati nelle ultime PAUSA_ORE ore (lo stato si salva in stato_path)."""
    adesso = datetime.now(timezone.utc)
    try:
        ultimi = json.loads(stato_path.read_text()) if stato_path.exists() else {}
    except ValueError:
        ultimi = {}
    out = []
    for k, v in (g.get("teatri") or {}).items():
        z, n = v.get("z"), v.get("n", 0)
        if z is None or (isinstance(z, float) and math.isnan(z)) or n < MIN_NOTIZIE:
            continue
        if z < (SOGLIA_Z_RESTO if k == resto else SOGLIA_Z):
            continue
        t = ultimi.get(k)
        if t and adesso - datetime.fromisoformat(t) < timedelta(hours=PAUSA_ORE):
            continue
        out.append(k)
        ultimi[k] = adesso.isoformat(timespec="minutes")
    stato_path.write_text(json.dumps(ultimi, indent=1))
    return out


def frase_storia(r: dict, teatro: str) -> str | None:
    """Comportamento passato di un titolo (risultato di portafoglio.analisi) per un teatro, in una frase."""
    sc = [x for x in (r.get("scenari") or {}).values() if x.get("teatro") == teatro]
    parti = []
    if sc:
        v = np.array([x["sedute_10"] for x in sc])
        parti.append(f"negli episodi storici del teatro e' salito {_volte(int((v > 0).sum()))} su {len(v)} "
                     f"(mediana {_pct(float(np.median(v)))} in 10 sedute, peggiore {_pct(float(min(x['minimo'] for x in sc)))})")
    t5 = ((r.get("teatri") or {}).get(teatro) or {}).get("reazione_5") or {}
    if t5.get("n", 0) >= 5 and t5.get("t") is not None and not math.isnan(t5["t"]):
        d = t5["media_allerte"] - t5["media_normale"]
        if abs(t5["t"]) >= 2:
            parti.append(f"nei {t5['n']} giorni di tensione del teatro dal 2022 ha fatto {'meglio' if d > 0 else 'peggio'} "
                         f"del solito ({_pct(d)} in 5 sedute, differenza solida)")
        else:
            parti.append(f"nei {t5['n']} giorni di tensione del teatro dal 2022 nessuna differenza chiara")
    return "; ".join(parti) if parti else None


def testo_pubblico(teatro: str, info: dict, notizie: list[dict], coperture: dict) -> str:
    """Parte del messaggio senza dati personali (va anche nell'issue pubblica)."""
    z = info.get("z")
    if z is None or (isinstance(z, float) and math.isnan(z)):
        stato = "senza un confronto affidabile con la norma"
    else:
        parola = "nella norma" if z < 1 else "sopra la norma" if z < 2 else "molto sopra la norma"
        stato = f"{parola} ({z:.1f} volte la variabilita' normale rispetto alla media)".replace(".", ",", 1)
    righe = [f"ALLERTA {teatro.upper()}",
             f"Notizie su questo teatro nell'ultima ora: {info.get('n', 0)}, {stato}."]
    if notizie:
        righe.append("Notizie principali:")
        righe += [f"- {n_['titolo'][:140]} {n_['url']}" for n_ in notizie[:3]]
    cop = []
    for s_, (nome, nota) in COPERTURE.items():
        r = coperture.get(s_)
        if not r:
            continue
        f = frase_storia(r, teatro)
        if f:
            cop.append(f"- {nome}{' (' + nota + ')' if nota else ''}: {f}.")
    if cop:
        righe.append("Cosa hanno fatto in passato coperture e borse:")
        righe += cop
    righe.append(AVVERTENZA)
    return "\n".join(righe)


def leggi_regole(testo: str) -> list[tuple[str, str]]:
    """Una regola per riga: 'Teatro | testo del promemoria'. Teatro '*' = qualsiasi allerta."""
    out = []
    for r in (testo or "").splitlines():
        if "|" in r and not r.strip().startswith("#"):
            t, x = r.split("|", 1)
            out.append((t.strip(), x.strip()))
    return out


def regole_per(teatro: str, regole: list[tuple[str, str]]) -> list[str]:
    return [x for t, x in regole if t == "*" or t.lower() in teatro.lower() or teatro.lower() in t.lower()]


def testo_personale(teatro: str, analisi_pf: list[dict], regole: list[tuple[str, str]]) -> str:
    """Parte privata (solo Telegram): titoli esposti e loro storia, regole dell'utente."""
    righe = []
    esposti = [r for r in analisi_pf if any(t["teatro"] in (teatro, "tutti i teatri") for t in r.get("temi", []))]
    diretti = [r for r in esposti if any(t["teatro"] == teatro for t in r.get("temi", []))]
    if diretti:
        righe.append("Suoi titoli esposti direttamente a questo teatro:")
        for r in diretti:
            f = frase_storia(r, teatro)
            righe.append(f"- {r.get('nome') or r['simbolo']}: " + (f + "." if f else "storia insufficiente."))
    indiretti = [r for r in esposti if r not in diretti]
    if indiretti:
        righe.append("Esposti al rischio generale: " + ", ".join(r.get("nome") or r["simbolo"] for r in indiretti) + ".")
    if not esposti and analisi_pf:
        righe.append("Nessuno dei suoi titoli risulta esposto direttamente a questo teatro (in base al nome).")
    rg = regole_per(teatro, regole)
    if rg:
        righe.append("Le sue regole per questo caso:")
        righe += [f"- {x}" for x in rg]
    return "\n".join(righe)


def riga_storia(r: dict, teatro: str) -> dict:
    """Gli stessi dati di frase_storia() in colonne, per la tabella della piattaforma."""
    sc = [x for x in (r.get("scenari") or {}).values() if x.get("teatro") == teatro]
    v = np.array([x["sedute_10"] for x in sc]) if sc else np.array([])
    t5 = ((r.get("teatri") or {}).get(teatro) or {}).get("reazione_5") or {}
    if t5.get("n", 0) >= 5 and t5.get("t") is not None and not math.isnan(t5["t"]):
        d = t5["media_allerte"] - t5["media_normale"]
        tens = (f"{'🟢 meglio' if d > 0 else '🔴 peggio'} del solito ({_pct(d)}, {t5['n']} casi)" if abs(t5["t"]) >= 2
                else f"⚪ nessuna differenza chiara ({t5['n']} casi)")
    else:
        tens = "⚪ dati insufficienti"
    return {"episodi del teatro": f"salito {_volte(int((v > 0).sum()))} su {len(v)}" if len(v) else "nessun episodio con dati",
            "mediana in 10 sedute": _pct(float(np.median(v))) if len(v) else "",
            "caso peggiore": _pct(float(min(x["minimo"] for x in sc))) if sc else "",
            "giorni di tensione dal 2022 (5 sedute)": tens}


def notizie_teatro(feed, teatro: str, ore: float = 1.0, n: int = 3) -> list[dict]:
    """Notizie principali del teatro nelle ultime `ore` dal feed (piu' testate e piu' impatto prima)."""
    import pandas as pd
    if feed is None or feed.empty or "teatri" not in feed:
        return []
    f = feed[feed["teatri"].fillna("").astype(str).str.contains(teatro, regex=False)].copy()
    if f.empty:
        return []
    t = pd.to_datetime(f["ts"].astype(str), format="%Y%m%d%H%M%S", utc=True, errors="coerce")
    f = f[t >= t.max() - pd.Timedelta(hours=ore)]
    if "internazionale" in f and f["internazionale"].fillna(True).astype(bool).sum() >= 1:
        f = f[f["internazionale"].fillna(True).astype(bool)]
    f = f.assign(_t=f["testate"].fillna(1) if "testate" in f else 1).sort_values(["_t", "impatto"], ascending=False)
    return [dict(titolo=str(r["titolo"]) if isinstance(r["titolo"], str) and r["titolo"] else str(r["url"])[:100],
                 url=r["url"], impatto=r["impatto"]) for _, r in f.head(n).iterrows()]
