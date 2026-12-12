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
import re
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
                         f"del solito ({_pct(d)} in 5 sedute, " + ("differenza solida)" if abs(t5["t"]) >= 3 else "indizio debole)"))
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
        tens = (f"{'🟢 meglio' if d > 0 else '🔴 peggio'} del solito ({_pct(d)}, {t5['n']} casi)" if abs(t5["t"]) >= 3
                else f"🟡 forse {'meglio' if d > 0 else 'peggio'} del solito, indizio debole ({_pct(d)}, {t5['n']} casi)"
                if abs(t5["t"]) >= 2
                else f"⚪ nessuna differenza chiara ({t5['n']} casi)")
    else:
        tens = "⚪ dati insufficienti"
    return {"episodi del teatro": f"salito {_volte(int((v > 0).sum()))} su {len(v)}" if len(v) else "nessun episodio con dati",
            "mediana in 10 sedute": _pct(float(np.median(v))) if len(v) else "",
            "caso peggiore": _pct(float(min(x["minimo"] for x in sc))) if sc else "",
            "giorni di tensione dal 2022 (5 sedute)": tens}


# --------------------------------------------------------------------------
# Notizie della stessa storia: una storia ripresa da piu' testate conta una volta
# (idea ripresa da bpy13/stock-advisor, licenza MIT, che unisce i titoli di una stessa storia; qui con le parole del
# titolo invece di un modello linguistico, per restare leggeri e gratuiti)
# --------------------------------------------------------------------------
_VUOTE = set(("the a an of in on at to for and or with by from as is are was were be been after over into amid says "
              "said say new its his her their this that will has have more than about who what why how not but may "
              "could would can also out up off just").split())


def _radici(testo: str) -> set[str]:
    """Parole significative del titolo ridotte alle prime 5 lettere (kills/killed, centre/center diventano uguali)."""
    out = set()
    for w in re.findall(r"[a-z]+", str(testo).lower()):
        if len(w) < 3 or w in _VUOTE:
            continue
        for suf in ("ing", "ed", "es", "s"):  # killed/kills/killing -> kill, bombing -> bomb
            if w.endswith(suf) and len(w) - len(suf) >= 4:
                w = w[: -len(suf)]
                break
        out.add(w[:5])
    return out


def stessa_storia(a: str, b: str, luogo_a: str = "", luogo_b: str = "") -> bool:
    ra, rb = _radici(a), _radici(b)
    if not ra or not rb:
        return False
    comuni = ra & rb
    if len(comuni) >= 3 and len(comuni) / min(len(ra), len(rb)) >= 0.5:
        return True
    # stesso luogo preciso (citta', non solo il paese): 3 parole in comune bastano anche se i titoli sono lunghi,
    # senza contare quelle del nome del luogo
    if luogo_a and luogo_a == luogo_b and "," in luogo_a:
        return len(comuni - _radici(luogo_a)) >= 3
    return False


def storie(f):
    """Aggiunge la colonna '_storia' (numero della storia) a un DataFrame di notizie con 'titolo' (e 'luogo').
    Le notizie vanno passate gia' ordinate dalla piu' importante: la prima di ogni storia ne e' la rappresentante."""
    tit = f["titolo"].fillna("").astype(str).tolist() if "titolo" in f else [""] * len(f)
    url = f["url"].fillna("").astype(str).tolist() if "url" in f else [""] * len(f)
    luo = f["luogo"].fillna("").astype(str).tolist() if "luogo" in f else [""] * len(f)
    rapp, ids = [], []
    for i in range(len(f)):
        t_i = tit[i] or url[i].rstrip("/").split("/")[-1].replace("-", " ")
        for k, j in enumerate(rapp):
            t_j = tit[j] or url[j].rstrip("/").split("/")[-1].replace("-", " ")
            if stessa_storia(t_i, t_j, luo[i], luo[j]):
                ids.append(k)
                break
        else:
            rapp.append(i)
            ids.append(len(rapp) - 1)
    return f.assign(_storia=ids)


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
    f = storie(f).drop_duplicates("_storia")  # una riga per storia
    return [dict(titolo=str(r["titolo"]) if isinstance(r["titolo"], str) and r["titolo"] else str(r["url"])[:100],
                 url=r["url"], impatto=r["impatto"]) for _, r in f.head(n).iterrows()]


# --------------------------------------------------------------------------
# Allerte per singolo titolo: un evento che tocca uno dei titoli in portafoglio
# --------------------------------------------------------------------------
# parole nel nome del titolo -> mercati di riferimento (letti ogni 15 minuti), parole delle notizie, temi dei CEO
PROFILI = [
    (("semiconductor", "chip"), dict(proxy=["SMH", "NVDA", "TSM", "ASML.AS"], soglia=2.0,
                                     notizie=("semiconductor", "chipmaker", "nvidia", "tsmc", "asml", "export control", "chip "),
                                     ceo=("semiconduttori",))),
    (("rare earth", "strategic metal"), dict(proxy=["REMX"], soglia=2.0,
                                             notizie=("rare earth", "gallium", "germanium", "critical mineral", "antimony"),
                                             ceo=("terre rare",))),
    (("uranium", "nuclear"), dict(proxy=["URA"], soglia=2.0, notizie=("uranium", "nuclear plant", "enrichment", "rosatom"),
                                  ceo=("uranio",))),
    (("energy storage", "lithium", "batter"), dict(proxy=["HG=F"], soglia=2.0, notizie=("lithium", "battery", "graphite", "cobalt"),
                                                   ceo=())),
    (("defence", "defense", "aerospace"), dict(proxy=["ITA", "RHM.DE"], soglia=2.0,
                                               notizie=("defence spending", "defense spending", "defense budget", "arms deal"),
                                               ceo=("difesa",))),
    (("far east", "asia", "china", "hong kong", "korea", "taiwan"), dict(proxy=["FXI", "^HSI", "^TWII", "^KS11"], soglia=2.0,
                                                                          notizie=("taiwan strait", "beijing", "tariff"), ceo=())),
    (("japan",), dict(proxy=["^N225"], soglia=2.0, notizie=(), ceo=())),
    (("europe", "euro stoxx", "emu"), dict(proxy=["^STOXX50E", "^STOXX"], soglia=2.0, notizie=(), ceo=())),
    (("s&p 500", "russell", "growth", "nasdaq"), dict(proxy=["^GSPC"], soglia=2.0, notizie=(), ceo=())),
    (("high yield",), dict(proxy=["HYG"], soglia=1.0, notizie=(), ceo=())),
    (("em bond", "emerging", "em "), dict(proxy=["EMB", "EEM"], soglia=1.0, notizie=(), ceo=())),
    (("energy", "oil", "petroleum"), dict(proxy=["XLE", "BZ=F"], soglia=2.5, notizie=("opec", "oil supply"), ceo=("petrolio",))),
]
SENSIBILI_TASSI = ("bond", "yield", "property", "real estate", "growth", "development bank")


def profilo(nome: str) -> dict:
    """Profilo di un titolo dal nome: mercati di riferimento, parole delle notizie, temi dei CEO, sensibilita' ai tassi."""
    t = " " + (nome or "").lower() + " "
    out = dict(proxy=[], soglia=2.0, notizie=[], ceo=[], tassi=any(p in t for p in SENSIBILI_TASSI))
    for parole, p in PROFILI:
        trovate = [x for x in parole if x in t]
        if trovate:
            out["proxy"] += p["proxy"]
            out["soglia"] = min(out["soglia"], p["soglia"])
            out["notizie"] += list(p["notizie"])
            out["ceo"] += list(p["ceo"])
            for x in trovate:  # "energy storage" non deve contare anche come "energy"
                t = t.replace(x, " ")
    return out


def valuta_titoli(voci: list[dict], g: dict, mercati: list[dict], feed=None, dich=None, misure: dict | None = None) -> list[dict]:
    """Per ogni titolo (dict con nome, ticker, valore) i segnali di rischio di adesso, in parole, e un livello.
    Punti: teatro del titolo molto sopra la norma (2-3, conta il piu' teso), dichiarazione rilevante che lo tocca (2), mercato di
    riferimento in forte calo oggi (2-3), molte notizie sul suo tema nell'ultima ora (1-2), decisione restrittiva sui
    tassi per i titoli sensibili ai tassi (2), allerta generale confermata per i titoli esposti al rischio generale (2).
    Livello: alto da 4 punti, attenzione da 2. Regole di lavoro trasparenti, non un modello di previsione.
    misure (facoltative, da portafoglio.misure): teatri a cui il titolo e' esposto secondo i dati (oltre a quelli del
    nome) e volatilita' abituale dei mercati di riferimento, per giudicare un calo rispetto a un giorno normale."""
    import pandas as pd
    from portafoglio import temi as temi_nome
    by = {x["simbolo"]: x for x in mercati or []}
    tot = sum(v.get("valore") or 0 for v in voci)
    nomi_m = {x["simbolo"]: x.get("nome", x["simbolo"]) for x in mercati or []}
    f_ora = pd.DataFrame()
    if feed is not None and not feed.empty:
        t = pd.to_datetime(feed["ts"].astype(str), format="%Y%m%d%H%M%S", utc=True, errors="coerce")
        f_ora = feed[t >= t.max() - pd.Timedelta(hours=1)]
        if "internazionale" in f_ora:
            f_ora = f_ora[f_ora["internazionale"].fillna(True).astype(bool)]
    D = pd.DataFrame()
    if dich is not None and not dich.empty:
        lim = (pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=24)).isoformat(timespec="minutes")
        D = dich[(dich["pubblicato"].astype(str) >= lim[:16]) & (dich["rilevanza"] == "alta")].copy()
        for c_ in ("teatri", "temi", "tono", "ambito"):
            D[c_] = D[c_].fillna("").astype(str) if c_ in D else ""
    n_storie = {}  # storie diverse per teatro nell'ultima ora (calcolate una volta sola)

    def storie_teatro(k: str) -> int | None:
        if k not in n_storie:
            n_storie[k] = None
            if not f_ora.empty and "teatri" in f_ora:
                ft = f_ora[f_ora["teatri"].fillna("").astype(str).str.contains(k, regex=False)]
                if len(ft):
                    n_storie[k] = int(storie(ft.sort_values("impatto", ascending=False))["_storia"].nunique())
        return n_storie[k]

    out = []
    for v in voci:
        nome = v.get("nome") or v.get("ticker") or ""
        tm = temi_nome(nome)
        esp = ((misure or {}).get("esposizioni") or {}).get(nome) or {}
        dati = {k for k, x in esp.items() if x.get("esposto")}
        teatri = sorted(({x["teatro"] for x in tm} | dati) & set(g.get("teatri") or {}))
        generale = any(x["teatro"] == "tutti i teatri" for x in tm)
        pr = profilo(nome)
        punti, motivi, link, testi = 0, [], [], []
        # 1. teatri del titolo
        p_teatri = 0  # conta il teatro piu' teso, non la somma: le sole notizie non bastano per il livello alto
        for k in teatri:
            z = (g["teatri"][k] or {}).get("z")
            if isinstance(z, (int, float)) and not math.isnan(z) and z >= 2:
                p_teatri = max(p_teatri, 3 if z >= 3 else 2)
                ns = storie_teatro(k)
                motivi.append(f"notizie su {k} molto sopra la norma ({g['teatri'][k].get('n', 0)} nell'ultima ora"
                              + (f"; tra i titoli principali, {ns} {'storia' if ns == 1 else 'storie diverse'})" if ns else ")")
                              + (f"; dai dati, quando questa crisi peggiora il titolo di solito fa {_pct(esp[k]['mossa'])} "
                                 "a settimana" if k in dati else ""))
        punti += p_teatri
        if p_teatri:
            testi += [x["titolo"] for k in teatri for x in notizie_teatro(feed, k, ore=1, n=5)]
        if generale and not teatri and str(g.get("_stato", "")) == "CONFERMATA":
            punti += 2
            motivi.append("allerta geopolitica generale confermata dai mercati")
        # 2. mercati di riferimento
        mov = [(s_, by[s_]["var_giorno"]) for s_ in pr["proxy"] if s_ in by and isinstance(by[s_].get("var_giorno"), (int, float))
               and not math.isnan(by[s_]["var_giorno"])]
        vol = (misure or {}).get("vol") or {}
        if mov and any(s_ in vol and vol[s_] for s_, _ in mov):
            # calo misurato in "giorni normali": la variazione divisa per la volatilita' abituale del mercato
            s_, m_, z_ = min(((s_, m_, m_ / vol[s_]) for s_, m_ in mov if vol.get(s_)), key=lambda x: x[2])
            if z_ <= -2:
                punti += 3 if z_ <= -3 else 2
                volte = f"{abs(z_):.1f}".replace(".", ",")
                motivi.append(f"{nomi_m.get(s_, s_)} {_pct(m_)} oggi, circa {volte} volte un giorno normale "
                              "(mercato di riferimento)")
        elif mov:
            s_, m_ = min(mov, key=lambda x: x[1])
            if m_ <= -2 * pr["soglia"]:
                punti += 3
            elif m_ <= -pr["soglia"]:
                punti += 2
            if m_ <= -pr["soglia"]:
                motivi.append(f"{nomi_m.get(s_, s_)} {_pct(m_)} oggi (mercato di riferimento)")
        # 3. dichiarazioni rilevanti che lo toccano
        if not D.empty:
            tocca = D[(D["teatri"].apply(lambda s: any(k in s for k in teatri)) & D["tono"].isin(["escalation", "meno offerta"]))
                      | (D["temi"].isin(pr["ceo"]) & (D["tono"] != "distensione"))
                      | (pr["tassi"] & (D["ambito"] == "monetaria") & (D["tono"] == "restrittivo"))]
            if not tocca.empty:
                r = tocca.sort_values("pubblicato", ascending=False).iloc[0]
                punti += 2
                motivi.append(f"{r['ente']}: {str(r['titolo'])[:110]}" + (f" (tono {r['tono']})" if r["tono"] not in ("", "n.d.") else ""))
                link.append(str(r["link"]))
                testi.append(str(r["titolo"]))
        # 4. notizie sul suo tema nell'ultima ora
        if pr["notizie"] and not f_ora.empty:
            testo = f_ora["titolo"].fillna("").astype(str).str.lower() + " " + f_ora["url"].astype(str).str.lower()
            hit = f_ora[testo.apply(lambda s: any(p in s for p in pr["notizie"]))]
            if len(hit) >= 3:  # si contano le storie diverse, non le testate che riprendono la stessa
                hit = storie(hit.sort_values("impatto", ascending=False)).drop_duplicates("_storia")
            if len(hit) >= 3:
                punti += 2 if len(hit) >= 10 else 1
                motivi.append(f"{len(hit)} storie geopolitiche diverse sul suo tema nell'ultima ora")
                link += hit["url"].head(2).tolist()
                testi += hit["titolo"].fillna("").astype(str).head(5).tolist()
        livello = "alto" if punti >= 4 else "attenzione" if punti >= 2 else "normale"
        out.append(dict(nome=nome, ticker=v.get("ticker", ""), peso=100 * (v.get("valore") or 0) / tot if tot else None,
                        punti=punti, livello=livello, motivi=motivi, link=link, teatri=teatri, generale=generale,
                        notizie=testi, esposizioni=esp))
    return sorted(out, key=lambda x: -x["punti"])


def regole_titolo(t: dict, regole: list[tuple[str, str]]) -> list[str]:
    """Regole che valgono per un titolo: chiave = ticker, parte del nome, uno dei suoi teatri, oppure '*'."""
    out = []
    for chiave, x in regole:
        c = chiave.lower().strip()
        if c == "*" or (t.get("ticker") and c == t["ticker"].lower()) or (len(c) >= 4 and c in t["nome"].lower()) \
                or any(c in k.lower() or k.lower() in c for k in t["teatri"]):
            out.append(x)
    return list(dict.fromkeys(out))


def testo_titolo(t: dict, storia: str | None, regole: list[str], simile: str | None = None) -> str:
    righe = [f"POSSIBILE IMPATTO SU {t['nome'].upper()}" + (f" ({t['peso']:.1f}% del portafoglio)".replace(".", ",", 1)
                                                             if t.get("peso") else ""),
             "Perche':"] + [f"- {m}" for m in t["motivi"]] + [f"  {u}" for u in t["link"][:2]]
    if storia:
        righe.append(f"In passato: {storia}.")
    if simile:
        righe.append(f"Episodio simile: {simile}.")
    if regole:
        righe.append("Azioni che ha deciso lei per questo caso (sue regole):")
        righe += [f"- {x}" for x in regole]
    else:
        righe.append("Nessuna sua regola per questo titolo: se vuole, la scriva nelle regole o ne parli con il suo consulente.")
    righe.append(AVVERTENZA)
    return "\n".join(righe)


def titoli_da_avvisare(valutati: list[dict], stato_path: Path) -> list[dict]:
    """Titoli a livello alto non avvisati nelle ultime PAUSA_ORE ore. Nel file di stato solo un'impronta del nome:
    il ramo dei dati e' pubblico."""
    import hashlib
    adesso = datetime.now(timezone.utc)
    try:
        ultimi = json.loads(stato_path.read_text()) if stato_path.exists() else {}
    except ValueError:
        ultimi = {}
    out = []
    for t in valutati:
        if t["livello"] != "alto":
            continue
        h = hashlib.sha256(("monitor:" + t["nome"]).encode()).hexdigest()[:12]
        if h in ultimi and adesso - datetime.fromisoformat(ultimi[h]) < timedelta(hours=PAUSA_ORE):
            continue
        ultimi[h] = adesso.isoformat(timespec="minutes")
        out.append(t)
    stato_path.write_text(json.dumps(ultimi))
    return out


def frase_globale(r: dict) -> str | None:
    """Comportamento di un titolo nei giorni di allerta globale del backtest, in una frase."""
    a5 = ((r.get("allerte_globali") or {}).get("reazione_5")) or {}
    if a5.get("n", 0) < 5 or a5.get("t") is None or math.isnan(a5["t"]):
        return None
    d = a5["media_allerte"] - a5["media_normale"]
    if abs(a5["t"]) >= 2:
        return (f"nelle {a5['n']} allerte globali dal 2022 ha fatto {'meglio' if d > 0 else 'peggio'} del solito ({_pct(d)} "
                f"in 5 sedute, " + ("differenza solida)" if abs(a5["t"]) >= 3 else "indizio debole)"))
    return f"nelle {a5['n']} allerte globali dal 2022 nessuna differenza chiara rispetto a un giorno qualsiasi"


def testo_piu_titoli(titoli: list[dict], storie: dict, regole: list[tuple[str, str]], simili: dict | None = None) -> str:
    """Un solo messaggio quando piu' titoli sono toccati nello stesso momento (niente raffica di messaggi)."""
    righe = [f"POSSIBILE IMPATTO SU {len(titoli)} TITOLI DEL SUO PORTAFOGLIO"]
    for t in titoli:
        righe.append("")
        righe.append(f"{t['nome']}" + (f" ({t['peso']:.1f}% del portafoglio)".replace(".", ",", 1) if t.get("peso") else ""))
        righe += [f"- {m}" for m in t["motivi"]]
        if storie.get(t["nome"]):
            righe.append(f"- In passato: {storie[t['nome']]}.")
        if (simili or {}).get(t["nome"]):
            righe.append(f"- Episodio simile: {simili[t['nome']]}.")
        rr = regole_titolo(t, regole)
        righe.append("- Sue regole: " + ("; ".join(rr) if rr else "nessuna per questo titolo"))
    link = list(dict.fromkeys(u for t in titoli for u in t["link"]))[:3]
    if link:
        righe += [""] + link
    righe += ["", AVVERTENZA]
    return "\n".join(righe)


# --------------------------------------------------------------------------
# Episodio passato piu' simile alle notizie di adesso (idea ripresa da bpy13/stock-advisor, licenza MIT, che cerca le
# notizie passate simili per significato; qui si confrontano le parole dei titoli con quelle degli episodi storici)
# --------------------------------------------------------------------------
PAROLE_SCENARI = {
    "Iraq invade il Kuwait (1990)": "iraq kuwait invasion invade saddam oil gulf annex",
    "11 settembre (2001)": "terror attack hijack plane towers new york pentagon qaeda",
    "Invasione dell'Iraq (2003)": "iraq invasion baghdad saddam ground war coalition troops",
    "Attentati di Madrid (2004)": "terror bomb train madrid spain blast commuter",
    "Attentati di Londra (2005)": "terror bomb london subway underground bus blast",
    "Guerra in Libia (2011)": "libya gaddafi civil war oil output rebels tripoli",
    "Crimea (2014)": "crimea russia annex peninsula troops ukraine referendum sevastopol",
    "Abbattimento del volo MH17 (2014)": "plane shot down airliner missile donbas ukraine passenger",
    "Attentati di Parigi (2015)": "terror attack paris gunmen shooting islamic state france",
    "Brexit (2016)": "brexit referendum britain leave european union vote",
    "Tentato golpe in Turchia (2016)": "turkey coup military erdogan ankara istanbul",
    "Corea del Nord, 'fuoco e furia' (2017)": "north korea missile pyongyang threat guam kim",
    "Corea del Nord, test della bomba H (2017)": "north korea nuclear test hydrogen bomb pyongyang kim",
    "Dazi USA-Cina, inizio della guerra commerciale (2018)": "tariff china trade war import duties beijing",
    "Dazi USA-Cina, rottura dei negoziati (2019)": "tariff china trade talks collapse duties beijing",
    "Attacco agli impianti sauditi di Abqaiq (2019)": "saudi oil facility attack drone aramco abqaiq houthi",
    "Uccisione di Soleimani (2020)": "iran general killed strike soleimani baghdad commander assassinat",
    "Caduta di Kabul (2021)": "afghanistan taliban kabul fall evacuation withdrawal",
    "Invasione dell'Ucraina (2022)": "russia invasion ukraine troops kyiv putin war offensive",
    "Esercitazioni attorno a Taiwan (agosto 2022)": "taiwan china military drill exercise strait pelosi",
    "Esercitazioni 'Joint Sword' attorno a Taiwan (2023)": "taiwan china military drill exercise strait blockade",
    "Ammutinamento della Wagner (2023)": "wagner mutiny prigozhin rebellion moscow russia coup",
    "Attacco del 7 ottobre in Israele (2023)": "hamas israel attack gaza hostages rockets war",
    "Mar Rosso, stop delle grandi compagnie (dicembre 2023)": "red sea shipping houthi ships attack container maersk divert",
    "Raid USA-UK sugli Houthi (2024)": "houthi strike yemen airstrike red sea",
    "Primo attacco diretto dell'Iran a Israele (aprile 2024)": "iran israel drone missile attack direct",
    "Missili iraniani su Israele (ottobre 2024)": "iran israel ballistic missile attack barrage",
    "Dazi del 'Liberation Day' (2025)": "tariff trump reciprocal duties trade import",
    "India-Pakistan, operazione Sindoor (2025)": "india pakistan strike kashmir military missile",
    "Guerra Israele-Iran (giugno 2025)": "israel iran strike war nuclear missile",
    "Raid USA sui siti nucleari iraniani (2025)": "iran nuclear site strike bomb fordow enrichment",
    "Cattura di Maduro in Venezuela (2026)": "venezuela maduro capture caracas military operation",
    "Hormuz quasi chiuso (marzo 2026)": "hormuz strait tanker shipping close iran oil blockade",
}


def scenari_simili(testi: list[str], teatri: list[str], n: int = 1) -> list[tuple[str, int]]:
    """Episodi storici con piu' parole in comune con i titoli delle notizie di adesso (almeno 2 parole e 3 punti: lo
    stesso teatro vale un punto in piu'). Restituisce [(nome episodio, punti)]."""
    from storico import SCENARI
    R = set().union(*[_radici(x) for x in testi]) if testi else set()
    out = []
    for nome, parole in PAROLE_SCENARI.items():
        comuni = R & _radici(parole)
        punti = len(comuni) + (1 if SCENARI.get(nome, {}).get("teatro") in teatri else 0)
        if len(comuni) >= 2 and punti >= 3:
            out.append((nome, punti))
    return sorted(out, key=lambda x: -x[1])[:n]


def frase_simile(t: dict, analisi: dict | None) -> str | None:
    """'Episodio passato piu' simile: X; il titolo fece Y in 10 sedute (peggiore Z)'."""
    sim = scenari_simili(t.get("notizie") or [], t.get("teatri") or [], n=3)
    if not sim:
        return None
    sc = (analisi or {}).get("scenari") or {}
    for nome, _ in sim:  # il primo episodio per cui il titolo esisteva gia'
        if nome in sc:
            x = sc[nome]
            return (f"l'episodio passato piu' simile alle notizie di adesso e' {nome}: dopo, il titolo fece "
                    f"{_pct(x['sedute_10'])} in 10 sedute (punto peggiore {_pct(x['minimo'])}). Un solo episodio: "
                    "e' un esempio, non una previsione")
    if analisi is None:
        return f"l'episodio passato piu' simile alle notizie di adesso e' {sim[0][0]}"
    return f"l'episodio passato piu' simile alle notizie di adesso e' {sim[0][0]}, ma il titolo allora non esisteva ancora"
