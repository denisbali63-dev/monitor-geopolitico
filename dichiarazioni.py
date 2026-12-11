"""
DICHIARAZIONI FINANZIARIE IN TEMPO REALE
=========================================================================
Legge ogni 15 minuti, da fonti ufficiali e gratuite, i comunicati e i discorsi che muovono i mercati:

- banche centrali: Federal Reserve, BCE, Bank of England, Bank of Japan e i discorsi di tutti i banchieri centrali
  raccolti dalla BIS (feed RSS ufficiali);
- capi delle grandi aziende legate ai temi geopolitici (Nvidia, TSMC, ASML, AMD, Intel; Aramco, Exxon, Chevron, Eni,
  Shell; Rheinmetall, Lockheed, Leonardo; MP Materials, Lynas, Cameco): titoli dal feed pubblico di Google News;
- sanzioni e misure economiche: OFAC "recent actions" (sanzioni USA) e Consiglio dell'UE (comunicati, comprese le
  sanzioni).

Provati e tolti l'11/12/2026: la pagina dei comunicati del Tesoro USA non contiene l'elenco nel codice HTML e il sito
dell'OPEC rifiuta l'accesso automatico (HTTP 403). Le notizie su OPEC e Tesoro restano nel flusso GDELT.

Per ogni dichiarazione: tono con un dizionario di parole (restrittivo/espansivo per la politica monetaria,
escalation/distensione per sanzioni e misure, piu'/meno offerta per l'OPEC), rilevanza, teatri di crisi e mercati
collegati, e il movimento di quei mercati dopo la pubblicazione (dalle quotazioni salvate ogni 15 minuti).

Limiti dichiarati: il tono si basa su titolo e sommario, non sul testo completo, e su un elenco di parole: e' una prima
lettura, non un'analisi (per le decisioni sui tassi si legge anche il testo ufficiale); OFAC non ha un feed RSS e si legge dalla pagina web (se cambia la pagina,
la fonte risulta "non letta" nella qualita' dei dati); il movimento dei mercati dopo una dichiarazione non dice che
sia stata la dichiarazione a causarlo. Non e' consulenza finanziaria.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import pandas as pd

UA = {"User-Agent": "Mozilla/5.0 (compatible; monitor-geopolitico/1.0; +https://github.com)"}

# tipo: rss (RSS 1.0/2.0 o Atom) oppure html (link estratti dalla pagina con un'espressione regolare)
FONTI = [
    dict(id="fed_comunicati", ente="Federal Reserve", tipo="rss", ambito="monetaria", area="USA",
         url="https://www.federalreserve.gov/feeds/press_all.xml"),
    dict(id="fed_discorsi", ente="Federal Reserve", tipo="rss", ambito="monetaria", area="USA",
         url="https://www.federalreserve.gov/feeds/speeches_and_testimony.xml"),
    dict(id="bce", ente="BCE", tipo="rss", ambito="monetaria", area="Eurozona",
         url="https://www.ecb.europa.eu/rss/press.xml"),
    dict(id="boe_notizie", ente="Bank of England", tipo="rss", ambito="monetaria", area="Regno Unito",
         url="https://www.bankofengland.co.uk/rss/news"),
    dict(id="boe_discorsi", ente="Bank of England", tipo="rss", ambito="monetaria", area="Regno Unito",
         url="https://www.bankofengland.co.uk/rss/speeches"),
    dict(id="boj", ente="Bank of Japan", tipo="rss", ambito="monetaria", area="Giappone",
         url="https://www.boj.or.jp/en/rss/whatsnew.xml"),
    dict(id="bis_discorsi", ente="BIS (banchieri centrali)", tipo="rss", ambito="monetaria", area="Mondo",
         url="https://www.bis.org/doclist/cbspeeches.rss"),
    dict(id="ofac", ente="OFAC", tipo="html", ambito="sanzioni", area="USA",
         url="https://ofac.treasury.gov/recent-actions", base="https://ofac.treasury.gov",
         regex=r'href="(/recent-actions/(\d{8})[^"]*)"[^>]*>(.*?)</a>'),
    dict(id="consiglio_ue", ente="Consiglio UE", tipo="rss", ambito="sanzioni", area="UE",
         url="https://www.consilium.europa.eu/en/rss/pressreleases.ashx"),
]

# Grandi aziende: dichiarazioni dei capi azienda che muovono i mercati, dal feed pubblico di Google News (ultimi 2 giorni)
LEADER = {
    "jensen huang": dict(azienda="Nvidia", tema="semiconduttori", mercati=["NVDA", "SMH", "TSM"], teatro="Taiwan e Asia orientale"),
    "c.c. wei": dict(azienda="TSMC", tema="semiconduttori", mercati=["TSM", "^TWII", "SMH"], teatro="Taiwan e Asia orientale"),
    "lisa su": dict(azienda="AMD", tema="semiconduttori", mercati=["SMH", "NVDA"], teatro="Taiwan e Asia orientale"),
    "christophe fouquet": dict(azienda="ASML", tema="semiconduttori", mercati=["ASML.AS", "SMH"], teatro="Taiwan e Asia orientale"),
    "lip-bu tan": dict(azienda="Intel", tema="semiconduttori", mercati=["SMH"], teatro="Taiwan e Asia orientale"),
    "amin nasser": dict(azienda="Saudi Aramco", tema="petrolio", mercati=["BZ=F", "CL=F", "XLE"], teatro="Medio Oriente e Golfo"),
    "darren woods": dict(azienda="ExxonMobil", tema="petrolio", mercati=["BZ=F", "CL=F", "XLE"], teatro="Medio Oriente e Golfo"),
    "mike wirth": dict(azienda="Chevron", tema="petrolio", mercati=["BZ=F", "CL=F", "XLE"], teatro="Medio Oriente e Golfo"),
    "claudio descalzi": dict(azienda="Eni", tema="petrolio", mercati=["ENI.MI", "BZ=F", "TTF=F"], teatro="Medio Oriente e Golfo"),
    "wael sawan": dict(azienda="Shell", tema="petrolio", mercati=["SHEL.L", "BZ=F", "TTF=F"], teatro="Medio Oriente e Golfo"),
    "armin papperger": dict(azienda="Rheinmetall", tema="difesa", mercati=["RHM.DE", "ITA"], teatro="Russia-Ucraina"),
    "jim taiclet": dict(azienda="Lockheed Martin", tema="difesa", mercati=["LMT", "ITA"], teatro=""),
    "roberto cingolani": dict(azienda="Leonardo", tema="difesa", mercati=["LDO.MI", "ITA"], teatro=""),
    "james litinsky": dict(azienda="MP Materials", tema="terre rare", mercati=["REMX"], teatro="Taiwan e Asia orientale"),
    "amanda lacaze": dict(azienda="Lynas", tema="terre rare", mercati=["REMX"], teatro="Taiwan e Asia orientale"),
    "tim gitzel": dict(azienda="Cameco", tema="uranio", mercati=["URA"], teatro="Russia-Ucraina"),
}
GNEWS = "https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"


def _q(nomi: list[str]) -> str:
    return urllib.parse.quote("(" + " OR ".join(f'"{n}"' for n in nomi) + ") when:2d")


for _id, _temi in (("ceo_chip", ("semiconduttori",)), ("ceo_petrolio", ("petrolio",)), ("ceo_difesa", ("difesa",)),
                   ("ceo_terre_rare_uranio", ("terre rare", "uranio"))):
    FONTI.append(dict(id=_id, ente="Capi azienda (Google News)", tipo="rss", ambito="aziende", area="Mondo",
                      url=GNEWS.format(q=_q([k for k, v in LEADER.items() if v["tema"] in _temi]))))
# parole che rendono geopolitica la dichiarazione di un capo azienda
GEO_AZIENDE = ("china", "chinese", "beijing", "taiwan", "export control", "export restriction", "tariff", "sanction", "war",
               "russia", "ukraine", "iran", "middle east", "hormuz", "red sea", "strait", "trade", "geopolit", "national security",
               "ban", "opec", "supply chain", "rare earth")

# --------------------------------------------------------------------------
# Dizionari (frasi in minuscolo; si cercano in titolo + sommario)
# --------------------------------------------------------------------------
FALCHI = ("raise the target range", "raises the target range", "rate hike", "raise interest rates", "raises interest rates",
          "increase the policy rate", "increases the policy rate", "bank rate increased", "rate increase", "tighten",
          "restrictive", "upside risks to inflation", "inflation remains elevated", "inflation remains high",
          "higher for longer", "raise rates", "hikes", "raise the three key", "decided to raise", "decided to increase")
COLOMBE = ("lower the target range", "lowers the target range", "rate cut", "cut interest rates", "cuts interest rates",
           "reduce the policy rate", "reduces the policy rate", "lower the policy rate", "bank rate reduced",
           "rate reduction", "easing", "accommodative", "downside risks", "support the economy", "lower interest rates",
           "cut rates", "cuts rates", "lower the three key", "decided to lower", "decided to reduce", "decided to cut")
FERMI = ("maintain the target range", "maintains the target range", "bank rate maintained", "unchanged", "keeps rates",
         "leave interest rates", "holds rates", "on hold", "decided to maintain", "decided to keep")
ESCALATION = ("sanction", "designat", "imposes", "impose ", "export control", "restrict", " ban ", "bans ", "prohibit",
              "freez", "tariff", "penalt", "blocks", "crack down", "disrupt", "targets", "counter terrorism", "missile",
              "attack", "military")
DISTENSIONE = ("lift", "remov", "delist", "general license", "waive", "eases", "easing of", "relief", "ceasefire",
               "agreement", "unfreez", "rescind", "terminat", "peace", "de-escalat")
PIU_OFFERTA = ("increase production", "raise production", "boost output", "production increase", "upward adjustment",
               "increase output", "raise output")
MENO_OFFERTA = ("cut production", "production cut", "reduce production", "reduce output", "output cut",
                "voluntary cut", "downward adjustment")
DECISIONI = ("fomc statement", "monetary policy decision", "monetary policy decisions", "bank rate", "statement on monetary policy",
             "policy rate", "interest rate decision", "monetary policy statement", "monetary policy summary",
             "changes in the policy", "federal funds rate", "ministerial meeting", "opec+ meeting", "production adjustment")
VERTICI = ("warsh", "powell", "jefferson", "lagarde", "lane", "schnabel", "bailey", "ueda", "himino", "uchida",
           "bessent", "governing council", "minutes of the federal open market", "account of the monetary policy")

# paesi e mercati collegati alle misure (in aggiunta ai teatri di gdelt_realtime.TEATRI)
PAESI_MERCATI = {
    "russia": ["TTF=F", "BZ=F", "ZW=F", "^STOXX50E"], "iran": ["BZ=F", "^OVX", "GC=F"], "venezuela": ["CL=F", "BZ=F"],
    "china": ["FXI", "^HSI", "HG=F", "USDCNY=X"], "chinese": ["FXI", "^HSI", "HG=F", "USDCNY=X"],
    "north korea": ["^KS11"], "dprk": ["^KS11"], "syria": ["BZ=F"], "houthi": ["BZ=F", "MAERSK-B.CO", "ZIM"],
    "belarus": ["^STOXX50E"], "cuba": [], "hong kong": ["^HSI"], "israel": ["TA35.TA", "BZ=F"],
}
MERCATI_ENTE = {
    "Federal Reserve": ["^TNX", "^GSPC", "EURUSD=X", "GC=F"], "BCE": ["EURUSD=X", "^STOXX50E", "FTSEMIB.MI"],
    "Bank of England": ["^FTSE"], "Bank of Japan": ["JPY=X", "^N225"], "OPEC": ["BZ=F", "CL=F", "XLE", "^OVX"],
}
# discorsi raccolti dalla BIS: la banca si riconosce dal sommario
BANCHE_BIS = {"federal reserve": "Federal Reserve", "european central bank": "BCE", "ecb": "BCE",
              "bank of japan": "Bank of Japan", "bank of england": "Bank of England", "bundesbank": "BCE",
              "bank of france": "BCE", "bank of italy": "BCE", "banca d'italia": "BCE", "bank of spain": "BCE"}


def _get(url: str, timeout: int = 25) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def _pulisci(s: str | None) -> str:
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    return re.sub(r"\s+", " ", s).strip()


def _data(s: str | None) -> datetime | None:
    if not s:
        return None
    s = s.strip()
    try:
        d = parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError):
        try:
            d = pd.Timestamp(s).to_pydatetime()
        except (ValueError, TypeError):
            return None
    if d is None:
        return None
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)


def _locale(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def leggi_rss(testo: bytes) -> list[dict]:
    """RSS 2.0, RSS 1.0 (RDF, BIS e BoJ) e Atom, senza badare ai namespace."""
    root = ET.fromstring(testo)
    out = []
    for el in root.iter():
        if _locale(el.tag) not in ("item", "entry"):
            continue
        d: dict = {"categorie": []}
        for c in el:
            t = _locale(c.tag)
            if t == "title":
                d["titolo"] = _pulisci(c.text)
            elif t == "link":
                d["link"] = (c.text or "").strip() or c.attrib.get("href", "")
            elif t in ("pubdate", "date", "updated", "published", "issued") and not d.get("data"):
                d["data"] = _data(c.text)
            elif t in ("description", "summary", "content") and not d.get("sommario"):
                d["sommario"] = _pulisci(c.text)[:400]
            elif t == "category":
                d["categorie"].append(_pulisci(c.text))
        if not d.get("link"):
            d["link"] = el.attrib.get("{http://www.w3.org/1999/02/22-rdf-syntax-ns#}about", "")
        if d.get("titolo") and d.get("link"):
            out.append(d)
    return out


def leggi_html(testo: bytes, f: dict) -> list[dict]:
    pagina = testo.decode("utf-8", "replace")
    out, visti = [], set()
    for m in re.finditer(f["regex"], pagina, flags=re.I | re.S):
        href, titolo = m.group(1), _pulisci(m.group(m.lastindex))
        if len(titolo) < 15 or href in visti:  # salta link di menu e "Read more"
            continue
        visti.add(href)
        link = href if href.startswith("http") else f["base"] + "/" + href.lstrip("/")
        data = None
        if m.lastindex and m.lastindex >= 3:
            g2 = m.group(2)
            for fmt in ("%Y%m%d", "%d-%B-%Y", "%d-%b-%Y"):
                try:
                    data = datetime.strptime(g2, fmt).replace(tzinfo=timezone.utc)
                    break
                except ValueError:
                    continue
        out.append(dict(titolo=titolo, link=link, data=data, sommario="", categorie=[]))
    return out[:40]


def _trova(testo: str, parole) -> list[str]:
    return [p for p in parole if p in testo]


def classifica(d: dict, f: dict, teatri: dict) -> dict:
    """Tono, rilevanza, teatri e mercati collegati di una dichiarazione."""
    testo = " " + (d.get("titolo", "") + " " + d.get("sommario", "") + " " + " ".join(d.get("categorie", []))).lower() + " "
    ente = f["ente"]
    if f["id"] == "bis_discorsi":  # la BIS raccoglie i discorsi di tutte le banche centrali
        ente = next((v for k, v in BANCHE_BIS.items() if k in testo), ente)
    if f["ambito"] == "monetaria":
        fa, co, fe = _trova(testo, FALCHI), _trova(testo, COLOMBE), _trova(testo, FERMI)
        tono = "restrittivo" if len(fa) > len(co) else "espansivo" if len(co) > len(fa) else "fermo" if fe else "n.d."
        parole = fa + co + fe
    elif f["ambito"] == "energia":
        pi, me = _trova(testo, PIU_OFFERTA), _trova(testo, MENO_OFFERTA)
        tono = "piu' offerta" if len(pi) > len(me) else "meno offerta" if len(me) > len(pi) else "n.d."
        parole = pi + me
    elif f["ambito"] == "aziende":
        es, di = _trova(testo, ESCALATION), _trova(testo, DISTENSIONE)
        tono = "escalation" if len(es) > len(di) else "distensione" if len(di) > len(es) else "n.d."
        parole = es + di
    else:
        es, di = _trova(testo, ESCALATION), _trova(testo, DISTENSIONE)
        tono = "escalation" if len(es) > len(di) else "distensione" if len(di) > len(es) else "n.d."
        parole = es + di
    tea = [k for k, t in teatri.items() if any(p in testo for p in t["parole"])]
    paesi = [p for p in PAESI_MERCATI if p in testo]
    merc: list[str] = list(MERCATI_ENTE.get(ente, []))
    for t in tea:
        merc += teatri[t]["mercati"][:3]
    for p in paesi:
        merc += PAESI_MERCATI[p]
    merc = list(dict.fromkeys(merc))[:6]
    temi = ""
    if f["ambito"] == "aziende":
        chi = [k for k in LEADER if k in testo]
        geo = _trova(testo, GEO_AZIENDE)
        if chi:
            L_ = LEADER[chi[0]]
            ente = f"{L_['azienda']} ({chi[0].title()})"
            temi = L_["tema"]
            merc = list(dict.fromkeys(L_["mercati"] + merc))[:6]
            if geo and L_["teatro"] and L_["teatro"] not in tea:
                tea.append(L_["teatro"])
        ril = "alta" if chi and geo else "media" if chi else "bassa"
        return dict(ente=ente, tono=tono, parole_chiave=", ".join((parole + geo)[:4]), rilevanza=ril, decisione=False,
                    teatri="; ".join(tea), paesi=", ".join(paesi), mercati=" ".join(merc), temi=temi)
    decisione = bool(_trova(testo, DECISIONI))
    if decisione or (f["ambito"] == "sanzioni" and tono != "n.d." and (tea or paesi)):
        ril = "alta"
    elif _trova(testo, VERTICI) or (f["ambito"] == "sanzioni" and tono != "n.d."):
        ril = "media"
    else:
        ril = "bassa"
    return dict(ente=ente, tono=tono, parole_chiave=", ".join(parole[:4]), rilevanza=ril, decisione=decisione,
                teatri="; ".join(tea), paesi=", ".join(paesi), mercati=" ".join(merc), temi=temi)


def tono_dal_testo(T: pd.DataFrame, max_letture: int = 4) -> pd.DataFrame:
    """Per le decisioni (tassi, OPEC) il titolo spesso non dice la direzione ("Federal Reserve issues FOMC statement"):
    si legge la pagina ufficiale e si applica lo stesso dizionario ai primi 6000 caratteri del testo."""
    T = T.copy()
    if "testo_letto" not in T:
        T["testo_letto"] = False
    T["testo_letto"] = T["testo_letto"].fillna(False).astype(str).str.lower().eq("true")
    dec = T["decisione"].astype(str).str.lower().eq("true")
    da_leggere = T[dec & T["tono"].eq("n.d.") & ~T["testo_letto"] & T["ambito"].isin(["monetaria", "energia"])].head(max_letture)
    for i, r in da_leggere.iterrows():
        T.at[i, "testo_letto"] = True
        try:
            pagina = _get(str(r["link"])).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            continue
        pagina = re.sub(r"<(script|style|nav|header|footer)[^>]*>.*?</\1>", " ", pagina, flags=re.S | re.I)
        testo = " " + _pulisci(pagina).lower()[:6000] + " "
        if r["ambito"] == "monetaria":
            fa, co, fe = _trova(testo, FALCHI), _trova(testo, COLOMBE), _trova(testo, FERMI)
            # la decisione vera e' una frase sola: conta prima "fermo" se c'e' una frase di mantenimento
            tono = "fermo" if fe and not (fa or co) else "restrittivo" if len(fa) > len(co) else "espansivo" if len(co) > len(fa) \
                else "fermo" if fe else "n.d."
            parole = fa + co + fe
        else:
            pi, me = _trova(testo, PIU_OFFERTA), _trova(testo, MENO_OFFERTA)
            tono = "piu' offerta" if len(pi) > len(me) else "meno offerta" if len(me) > len(pi) else "n.d."
            parole = pi + me
        T.at[i, "tono"] = tono
        T.at[i, "parole_chiave"] = ", ".join(parole[:4]) + " (dal testo)"
    return T


def _una_fonte(f: dict) -> tuple[dict, list[dict], str | None]:
    err = None
    try:
        b = _get(f["url"])
        el = leggi_rss(b) if f["tipo"] == "rss" else leggi_html(b, f)
        if "news.google.com" in f["url"]:
            for d in el:
                m = re.match(r"^(.*\S)\s+-\s+([^-]+)$", d["titolo"])
                if m:
                    d["titolo"], d["sommario"] = m.group(1), "testata: " + m.group(2)
        if el:
            return f, el, None
        err = "nessuna voce trovata"
        if f["tipo"] == "html":  # per capire cosa e' cambiato nella pagina
            err += f" ({len(b)} byte; link simili: " + ", ".join(sorted(set(re.findall(
                r'href="([^"]*(?:press-releases|recent-actions|pr-detail)[^"]*)"', b.decode("utf-8", "replace"))))[:5]) + ")"
    except Exception as ex:  # noqa: BLE001
        err = str(ex)[:120]
    return f, [], err


def aggiorna(path: Path, teatri: dict, giorni: int = 30, fonti: list[dict] | None = None) -> tuple[pd.DataFrame, list[dict], dict]:
    """Legge tutte le fonti, aggiunge le voci nuove al file e restituisce (tutte, nuove, stato delle fonti).
    'visto' e' il momento in cui il monitor ha visto la voce per la prima volta: per le fonti senza ora di
    pubblicazione e' l'ora di riferimento."""
    adesso = datetime.now(timezone.utc)
    vecchio = pd.read_csv(path) if path.exists() else pd.DataFrame()
    if not vecchio.empty:  # voci di fonti non piu' usate
        vecchio = vecchio[vecchio["fonte"].isin([f["id"] for f in (fonti or FONTI)])]
    noti = set(vecchio["id"]) if not vecchio.empty else set()
    if not vecchio.empty and "ambito" in vecchio:  # doppioni gia' salvati (prima della regola sotto)
        k_ = vecchio["titolo"].astype(str).str.lower().str.replace(r"\W", "", regex=True)
        vecchio = vecchio[~((vecchio["ambito"] == "aziende") & k_.duplicated())]
    # Google News ripete lo stesso articolo con link diversi: per i capi azienda conta anche il titolo
    titoli_noti = set(vecchio.loc[vecchio["ambito"] == "aziende", "titolo"].astype(str).str.lower().str.replace(r"\W", "", regex=True)) \
        if not vecchio.empty and "ambito" in vecchio else set()
    primo_giro = vecchio.empty
    righe, stato = [], {}
    with ThreadPoolExecutor(6) as ex:
        for f, el, err in ex.map(_una_fonte, fonti or FONTI):
            stato[f["id"]] = dict(ente=f["ente"], url=f["url"], voci=len(el), errore=err, ora=adesso.isoformat(timespec="minutes"))
            for d in el:
                i = hashlib.sha1(d["link"].encode()).hexdigest()[:16]
                tk = re.sub(r"\W", "", d["titolo"].lower())
                if i in noti or (f["ambito"] == "aziende" and tk in titoli_noti):
                    continue
                noti.add(i)
                if f["ambito"] == "aziende":
                    titoli_noti.add(tk)
                pub = d.get("data")
                # data solo giorno (OFAC, OPEC, BIS) o mancante: si usa l'ora in cui e' stata vista, se e' dello stesso giorno
                if pub is None or (pub.hour == 0 and pub.minute == 0 and pub.date() == adesso.date()):
                    pub_eff = adesso if pub is None or not primo_giro else pub
                else:
                    pub_eff = pub
                c = classifica(d, f, teatri)
                righe.append(dict(id=i, fonte=f["id"], ambito=f["ambito"], area=f["area"], titolo=d["titolo"][:300],
                                  link=d["link"], sommario=d.get("sommario", "")[:300],
                                  pubblicato=pub_eff.isoformat(timespec="minutes"), solo_giorno=pub is None or
                                  (pub.hour == 0 and pub.minute == 0), visto=adesso.isoformat(timespec="minutes"),
                                  nuovo=not primo_giro, **c))
    nuove = pd.DataFrame(righe)
    tutte = pd.concat([vecchio, nuove], ignore_index=True)
    if not tutte.empty:
        tutte = tono_dal_testo(tutte)
        tono_nuove = dict(zip(tutte["id"], tutte["tono"]))
        for r in righe:  # l'avviso deve riportare il tono letto nel testo
            r["tono"] = tono_nuove.get(r["id"], r["tono"])
    if not tutte.empty:
        lim = (adesso - timedelta(days=giorni)).isoformat(timespec="minutes")
        tutte = tutte[tutte["pubblicato"] >= lim].sort_values("pubblicato", ascending=False).head(2000)
        tutte.to_csv(path, index=False)
    # da segnalare: solo voci nuove (non al primo giro), recenti e rilevanti
    lim2 = (adesso - timedelta(hours=6)).isoformat(timespec="minutes")
    da_segnalare = [r for r in righe if r["nuovo"] and r["rilevanza"] == "alta" and r["pubblicato"] >= lim2]
    return tutte, da_segnalare, stato


def reazioni(D: pd.DataFrame, merc_st: pd.DataFrame, nomi: dict, giorni: int = 7) -> pd.DataFrame:
    """Movimento dei mercati collegati dopo la pubblicazione: dall'ultima quotazione salvata prima della
    dichiarazione alla prima almeno 60 minuti dopo ('dopo 1 ora') e all'ultima disponibile ('da allora').
    Le quotazioni sono salvate ogni 15 minuti e Yahoo ha circa 15 minuti di ritardo; un mercato chiuso non si muove."""
    if D.empty or merc_st.empty:
        return D
    D = D.copy()
    m = merc_st.copy()
    m["t"] = pd.to_datetime(m["ora"], utc=True)
    piv = m.pivot_table(index="t", columns="simbolo", values="prezzo").sort_index().ffill()
    lim = datetime.now(timezone.utc) - timedelta(days=giorni)
    r1, ra = [], []
    for _, r in D.iterrows():
        t0 = pd.Timestamp(r["pubblicato"])
        t0 = t0.tz_localize("UTC") if t0.tzinfo is None else t0
        sims = [s for s in str(r.get("mercati") or "").split() if s in piv.columns][:4]
        # data senza ora e voce gia' presente al primo giro: l'ora vera non si conosce, niente reazione
        senza_ora = str(r.get("solo_giorno")).lower() == "true" and str(r.get("nuovo")).lower() != "true"
        if t0 < lim or not sims or senza_ora:
            r1.append("")
            ra.append("")
            continue
        prima = piv[piv.index <= t0]
        dopo = piv[piv.index >= t0 + pd.Timedelta(minutes=60)]
        if prima.empty or (t0 - prima.index[-1]) > pd.Timedelta(minutes=45):
            r1.append("")
            ra.append("")
            continue
        p0 = prima.iloc[-1]

        def var(riga) -> str:
            out = []
            for s_ in sims:
                a, b = p0.get(s_), riga.get(s_)
                if pd.isna(a) or pd.isna(b) or a == 0:
                    continue
                v = (b - a) if s_ == "^TNX" else (b / a - 1) * 100
                out.append(f"{nomi.get(s_, s_)} {v:+.2f}{' punti' if s_ == '^TNX' else '%'}")
            return ", ".join(out)

        r1.append(var(dopo.iloc[0]) if not dopo.empty else "")
        ra.append(var(piv.iloc[-1]) if piv.index[-1] >= t0 + pd.Timedelta(minutes=15) else "")
    D["dopo_1_ora"] = r1
    D["da_allora"] = ra
    return D


def testo_avviso(r: dict, nomi: dict | None = None) -> str:
    merc = ", ".join((nomi or {}).get(x, x) for x in str(r.get("mercati") or "").split())
    return (f"{r['ente']}: {r['titolo'][:160]}\ntono {r['tono']}" + (f", teatri: {r['teatri']}" if r.get("teatri") else "")
            + (f", mercati collegati: {merc}" if merc else "") + f"\n{r['link']}")


def stato_fonti_json(stato: dict) -> str:
    return json.dumps(stato, indent=1)
