#!/usr/bin/env python3
"""
AI-TEAMET – flere AI-agenter som jobber sammen om aksjene (KUN PAPER TRADING, lekepenger).

Team-møte hver dag børsen har vært åpen:
  1. FILTERET (kode)         velger 30–60 solide aksjer fra Oslo og USA          – gratis
  2. PRISBOTEN (kode)        score −5…+5 for momentum og trend                    – gratis
  3. RISIKOBOTEN (kode)      score −5…+5 for hvor lite aksjen faller            – gratis
  4. NYHETSBOTEN (AI, Haiku) leser siste ukes overskrifter for hver aksje,
                             også rapporter, utbytte og oppkjøp → score og kort oppsummering
  5. ANALYTIKEREN (AI, Sonnet) i to steg:
       a) BLINDANALYSE: egen vurdering ut fra kurs, nyheter, verdsettelse, innsidehandel og kalender,
          UTEN å se hva meglerhusenes analytikere mener → KJØP / HOLD / SELG med begrunnelse
       b) SAMMENLIGNING: ser først NÅ analytikernes kursmål og graderinger, sier enig/uenig og hvorfor.
          Endrer bare egen vurdering hvis analytikerne peker på et konkret faktum teamet overså.
       Begge vurderingene logges i ai_analytiker_sjekk.csv, så vi senere kan se hvem som hadde rett.
  6. FORVALTEREN (AI, Sonnet) ser hele porteføljen → hvilke aksjer, hvor mye, hvor mye kontanter
  7. RISIKOSJEFEN (kode, IKKE AI) kan overstyre AI-en med faste regler:
       maks 10 aksjer, maks 10 % per aksje, maks 2 per bransje, bare aksjer fra filteret,
       maks 50 % i aksjer når verdensindeksen faller eller porteføljen har falt 15 % fra toppen,
       maks 3 salg og 3 nye kjøp per dag (så teamet ikke spiser opp pengene i kurtasje).
Alle handler koster kurtasje + valutaveksling + spread (se handelskostnad i multibot.py).

Ved siden av går REGEL-TEAMET (samme boter, men uten AI), så du ser om AI-en faktisk hjelper.
Begge starter med 300 000 kr og sammenlignes med OSEBX og KLP AksjeGlobal.

Kjøres automatisk hver ukedag kl. 17.45 (se slaa_paa_daglig.command).
  python3 ai_team.py            vanlig kjøring
  python3 ai_team.py --mote     tving team-møte nå
Utgiftsgrense: stopper all AI hvis månedens kostnad passerer MAKS_KR_PER_MND.
API-nøkkel: lim den inn i fila api_nokkel.txt i denne mappa (del den aldri med noen).
"""
from __future__ import annotations

import csv
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime
from pathlib import Path
from urllib.request import Request, urlopen

import multibot as mb
import nettside
import referent
import teamdata as td
import backtest
import varsel

# ============================================================ INNSTILLINGER
MAKS_KR_PER_MND = 100.0         # utgiftsgrense for AI (ca. 2 kr per møte)
USD_NOK_ANSLAG = 11.0           # brukes bare til å regne AI-kostnad i kroner (litt høyt med vilje)
MODELL_NYHET = "claude-haiku-5-5"
MODELL_SMART = "claude-sonnet-5-5"
PRIS_PER_MTOK = {               # dollar per million tokens (inn, ut) – satt litt høyt med vilje, så grensen er trygg
    MODELL_NYHET: (1.0, 5.0),
    MODELL_SMART: (3.0, 15.0),
}
MAKS_BYTTER_PER_DAG = 3         # risikosjefen: maks 3 salg og 3 nye kjøp per dag (stopper unødvendig handel)
NODBREMS_FALL = -0.15
HVILE_DAGER = 5                 # en aksje vi nettopp har handlet, får stå i ro i 5 børsdager
KJOP_MARGIN = 0.15              # «kjøp under»-kurs: minst 15 % oppside til analytikernes snitt-kursmål
ANBEFALING = {"strong_buy": "Sterkt kjøp", "buy": "Kjøp", "hold": "Hold", "underperform": "Svakere enn markedet",
              "sell": "Selg", "none": "–"}
AKSJER_PER_NYHETSKALL = 10

MAPPE = mb.MAPPE
TILSTAND = MAPPE / "ai_tilstand.json"
KOSTNAD = MAPPE / "ai_kostnad.json"
LOGG = MAPPE / "ai_beslutninger.csv"
VERDI = MAPPE / "ai_verdi.csv"
RAPPORT = MAPPE / "ai_rapport.txt"
MOTEREFERAT = MAPPE / "moter"
SAKER = MAPPE / "saker.json"   # siste sak for hver aksje teamet eier
HANDLER = MAPPE / "ai_handler.json"   # «dagens kort»: hva AI-teamet kjøpte/solgte, hvor mange og til hvilken pris
FAKE = mb.FAKE


# ============================================================ AI
def api_nokkel():
    k = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    f = MAPPE / "api_nokkel.txt"
    if not k and f.exists():
        k = f.read_text().strip()
    return k


def maanedens_kostnad():
    if KOSTNAD.exists():
        d = json.loads(KOSTNAD.read_text())
        return d.get(date.today().strftime("%Y-%m"), 0.0)
    return 0.0


def legg_til_kostnad(kr):
    d = json.loads(KOSTNAD.read_text()) if KOSTNAD.exists() else {}
    m = date.today().strftime("%Y-%m")
    d[m] = round(d.get(m, 0.0) + kr, 4)
    KOSTNAD.write_text(json.dumps(d, indent=1))


class Budsjett(Exception):
    pass


def spor_ai(modell, system, tekst, maks_ut=2000):
    """Sender én melding til Claude og returnerer svaret som JSON."""
    if FAKE:
        return None  # håndteres av falske agenter
    if maanedens_kostnad() >= MAKS_KR_PER_MND:
        raise Budsjett(f"Utgiftsgrensen på {MAKS_KR_PER_MND:.0f} kr denne måneden er nådd.")
    body = json.dumps({
        "model": modell, "max_tokens": maks_ut, "system": system,
        "messages": [{"role": "user", "content": tekst}],
    }).encode()
    req = Request("https://api.anthropic.com/v1/messages", data=body, headers={
        "x-api-key": api_nokkel(), "anthropic-version": "2023-06-01", "content-type": "application/json"})
    for forsok in range(3):
        try:
            with urlopen(req, timeout=120, context=mb.SSL) as r:
                svar = json.loads(r.read().decode())
            break
        except Exception as e:
            feil = e
            time.sleep(5 * (forsok + 1))
    else:
        raise RuntimeError(f"AI-kallet feilet: {feil}")
    inn, ut = svar["usage"]["input_tokens"], svar["usage"]["output_tokens"]
    pi, pu = PRIS_PER_MTOK[modell]
    legg_til_kostnad((inn * pi + ut * pu) / 1e6 * USD_NOK_ANSLAG)
    tekst_svar = "".join(b.get("text", "") for b in svar["content"])
    m = re.search(r"\{.*\}", tekst_svar, re.S)
    try:
        return json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        print(f"    (uleselig svar fra {modell}, stop={svar.get('stop_reason')}, {ut} tokens)")
        (MAPPE / "logg").mkdir(exist_ok=True)
        with open(MAPPE / "logg" / "ai_feil.txt", "a", encoding="utf-8") as f:
            f.write(f"\n=== {datetime.now():%Y-%m-%d %H:%M} {modell} stop={svar.get('stop_reason')} ===\n{tekst_svar[:4000]}\n")
        return {}


# ============================================================ NYHETER
def overskrifter(ticker, dager=7):
    if FAKE:
        return [f"{ticker} legger fram kvartalsrapport"] if hash(ticker) % 3 == 0 else []
    url = f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={ticker}&region=US&lang=en-US"
    try:
        with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=15, context=mb.SSL) as r:
            rot = ET.fromstring(r.read())
    except Exception:
        return []
    ut = []
    for item in rot.iter("item"):
        tittel = (item.findtext("title") or "").strip()
        dato = item.findtext("pubDate") or ""
        try:
            d = datetime.strptime(dato[:25], "%a, %d %b %Y %H:%M:%S").date()
            if (date.today() - d).days > dager:
                continue
        except ValueError:
            pass
        if tittel:
            ut.append(tittel)
    return ut[:8]


# ============================================================ AGENTENE
SYSTEM_NYHET = (
    "Du er NYHETSBOTEN i et lite AI-aksjeteam som paper-trader. Du får overskrifter fra siste uke "
    "for noen aksjer, og teamets NOTATBOK: viktige saker fra før som ikke er avgjort ennå (med id). "
    "For hver aksje: gi en score fra -5 (svært negative nyheter) til +5 (svært positive), "
    "0 hvis ingen nyheter eller bare støy. Se spesielt etter kvartalsrapporter, utbytte, oppkjøp, "
    "søksmål, ledelsesbytte, nye kontrakter, produkttester/godkjenninger og INNSIDEHANDEL "
    "(«mandatory notification of trade», «meldepliktig handel», «primary insider» = ledelsen kjøper eller selger egne aksjer; "
    "kjøp er ofte et godt tegn). Vær nøktern: overskrifter er ofte overdrevne. "
    "HUKOMMELSE: Hvis en nyhet er viktig også om flere uker (f.eks. en test feilet og ny test kommer senere, en dom ventes, "
    "en stor kontrakt skal avgjøres, ledelsen kjøpte aksjer), skriv et kort nytt_notat og sett folg_opp til datoen saken "
    "ventes avgjort hvis den står i nyheten (ellers null). Hvis en nyhet avgjør et notat i notatboka, legg notatets id i lukk. "
    "Ikke lag notat for vanlig støy, og ikke gjenta et notat som allerede står i notatboka. "
    'Svar KUN med JSON: {"TICKER": {"score": tall, "kort": "maks 20 ord på norsk", '
    '"nytt_notat": "maks 25 ord eller null", "folg_opp": "ÅÅÅÅ-MM-DD eller null", "lukk": [id, ...]}}'
)
SYSTEM_ANALYTIKER = (
    "Du er ANALYTIKEREN i et lite AI-aksjeteam som paper-trader med lekepenger, med horisont uker til måneder. "
    "Dette er steg 1, BLINDANALYSE: du skal gjøre din EGEN research og ser med vilje IKKE hva meglerhusenes analytikere mener "
    "(kursmål og anbefalinger får du først etterpå). Ikke gjett på hva de mener, og ikke bruk det du tror de mener. "
    "Du får rapporter fra prisboten (momentum og trend), risikoboten (hvor lite aksjen faller på dårlige dager) og "
    "nyhetsboten for hver aksje, alle på skala -5 til +5. I tillegg: innsidehandel, kalender (kvartalsrapport/utbytte de neste "
    "3 ukene), VERDSETTELSE (P/E mot bransjen, gjeld, lønnsomhet, vekst – en aksje kan ha steget fordi den har blitt for dyr), "
    "teamets NOTATBOK (viktige saker fra før som ikke er avgjort), MARKEDSBOTEN (olje, renter, dollar, uro) "
    "og LÆRDOMMER fra læringsboten om hva som har gått bra og dårlig for teamet før. Vurder alt samlet og kom fram til ditt eget syn. "
    "Momentum er hovedsignalet, men nyheter, notater, verdsettelse og innsidekjøp kan veie opp eller ned. "
    "Vær ekstra forsiktig med å kjøpe rett før en kvartalsrapport hvis du ikke har god grunn. "
    "Følg lærdommene når de passer. Ikke finn på fakta du ikke har fått. "
    "I begrunnelsen: si hvilke tall eller nyheter du bygger på. "
    'Svar KUN med JSON: {"TICKER": {"anbefaling": "KJØP"|"HOLD"|"SELG", "sikkerhet": 1-5, '
    '"begrunnelse": "maks 25 ord på norsk"}}'
)
SYSTEM_SAMMENLIGN = (
    "Du er ANALYTIKEREN i et lite AI-aksjeteam (paper trading, lekepenger). Dette er steg 2, SAMMENLIGNING. "
    "I steg 1 gjorde du din egen analyse uten å se meglerhusenes analytikere. Nå får du din egen vurdering ved siden av "
    "analytikernes syn: snitt-kursmål og oppside, anbefaling, antall analytikere og opp-/nedgraderinger siste 30 dager. "
    "For hver aksje: si om du er ENIG eller UENIG med analytikerne (INGEN DATA hvis de mangler), og hvorfor, med fakta. "
    "VIKTIG: Ikke følg analytikerne bare fordi de er mange eller er uenige med deg. Det markedet allerede vet, gir ingen fordel. "
    "Endre bare din egen anbefaling hvis analytikernes data viser noe konkret du overså i steg 1 "
    "(f.eks. mange nedgraderinger eller senkede kursmål nylig, eller at aksjen allerede ligger over kursmålet). "
    "Hvis du holder fast på et syn som er uenig med analytikerne, forklar kort hva du ser som de ikke ser. "
    "Ikke finn på fakta du ikke har fått. "
    'Svar KUN med JSON: {"TICKER": {"endelig": "KJØP"|"HOLD"|"SELG", "sikkerhet": 1-5, '
    '"analytikere": "ENIG"|"UENIG"|"INGEN DATA", "hvorfor": "maks 25 ord på norsk"}}'
)
SYSTEM_ADVOKAT = (
    "Du er DJEVELENS ADVOKAT i et lite AI-aksjeteam som paper-trader med lekepenger. Analytikeren vil KJØPE aksjene under. "
    "Jobben din er å argumentere MOT hvert kjøp: hva kan gå galt, hva overser teamet, er aksjen dyr, har den steget for mye, "
    "kommer det en rapport, er nyhetene svakere enn de ser ut? Bruk bare fakta du får, ikke finn på noe. "
    "Gi også en risiko fra 1 (lite å bekymre seg for) til 5 (sterke grunner til å la være). Vær ærlig: "
    "hvis det er lite å si mot et kjøp, gi lav risiko. "
    'Svar KUN med JSON: {"TICKER": {"risiko": 1-5, "mot": "maks 30 ord på norsk"}}'
)
SYSTEM_FORVALTER = (
    "Du er PORTEFØLJEFORVALTEREN i et lite AI-aksjeteam som paper-trader med lekepenger. Dere møtes hver børsdag. "
    "Du får analytikerens anbefalinger og hva vi eier nå. Velg porteføljen fra i dag: maks 10 aksjer, "
    "maks 10 % i hver, resten kontanter. Spre på bransjer og på Oslo og USA. Unngå unødvendige bytter, "
    "for hver handel koster penger: Oslo ca. 0,15 % (min 79 kr), USA ca. 0,7 % inkl. valutaveksling (min 99 kr), "
    "og et salg + nytt kjøp koster dobbelt. Bytt bare hvis du har en klar grunn, ikke på grunn av små endringer i score. "
    "Du ser hvor stor andel hver aksje har nå. Aksjer vi eier som analytikeren sier HOLD på, blir IKKE kjøpt mer av, "
    "selv om du setter en høyere andel; bruk dagens andel for dem. Vil du ha mindre kontanter, må det skje gjennom aksjer med KJØP. "
    "Maks 3 salg og 3 nye kjøp per dag når vi eier 5 aksjer eller flere. En risikosjef med faste regler sjekker valget ditt etterpå. "
    "DJEVELENS ADVOKAT har argumentert mot hvert nye kjøp (risiko 1–5). Ta det på alvor: ved risiko 4–5 trenger du en "
    "god grunn for å kjøpe likevel. Risikosjefen gir aksjer som svinger mye mindre andel automatisk. "
    'Svar KUN med JSON: {"portefolje": {"TICKER": andel_som_desimal}, "kontanter": desimal, '
    '"kommentar": "maks 60 ord på norsk om hvorfor"}'
)


def spor_nyheter(tekster):
    """tekster: {navn: overskrifter}. Spør på nytt om aksjene som mangler i svaret, i mindre grupper (10 → 5 → 2),
    så ett avkuttet eller ødelagt svar ikke gjør at vi mister nyhetene for hele gruppa."""
    svar = {}
    for storrelse in (AKSJER_PER_NYHETSKALL, 5, 2):
        mangler = [n for n in tekster if n not in svar]
        if not mangler:
            break
        if storrelse < AKSJER_PER_NYHETSKALL:
            print(f"    Nyhetsboten svarte ikke for {', '.join(mangler)} – prøver igjen")
        for i in range(0, len(mangler), storrelse):
            bit = mangler[i:i + storrelse]
            try:
                ny = spor_ai(MODELL_NYHET, SYSTEM_NYHET, "\n\n".join(tekster[n] for n in bit), 4000)
            except RuntimeError as e:                 # nettfeil: prøv igjen i neste runde
                print(f"    ({e})")
                continue
            for k, v in (ny.items() if isinstance(ny, dict) else ()):
                n = str(k).split("(")[0].strip().upper()   # godta også «MRK (USA, Helse)» og «mrk»
                if n in bit and isinstance(v, dict):
                    svar[n] = v
    return svar


def nyhetsboten(univers):
    resultat, alle_o = {}, {}
    bok = td.notatbok()
    liste = list(univers)
    for i in range(0, len(liste), AKSJER_PER_NYHETSKALL):
        bit = liste[i:i + AKSJER_PER_NYHETSKALL]
        tekst, har_nyheter = {}, []
        for t in bit:
            o = overskrifter(t)
            alle_o[t] = o
            navn = mb.AKSJER[t][0]
            if o:
                har_nyheter.append(navn)
                notater = td.aktive_notater(navn, bok)
                nb = ("\n  Notatboka: " + "; ".join(f"id {n['id']} [{n['dato']}] {n['tekst']}" for n in notater)) if notater else ""
                tekst[navn] = (f"{navn} ({mb.AKSJER[t][1]}, {mb.AKSJER[t][2]}):\n- " + "\n- ".join(o) + nb)
            else:
                resultat[t] = {"score": 0, "kort": "ingen nyheter siste uke"}
            time.sleep(0.2)
        if not har_nyheter:
            continue
        if FAKE:
            svar = {n: {"score": 1, "kort": "kvartalsrapport på vei (falsk test)",
                        "nytt_notat": "falsk test: ny produkttest ventes", "folg_opp": "2027-01-20"} for n in har_nyheter}
        else:
            svar = spor_nyheter(tekst)
        for t in bit:
            n = mb.AKSJER[t][0]
            if n in svar:
                s = svar[n]
                try:
                    score = max(-5, min(5, float(s.get("score", 0))))
                except (TypeError, ValueError):
                    score = 0
                resultat[t] = {"score": score, "kort": str(s.get("kort", ""))[:150],
                               "overskrifter": alle_o.get(t, [])}
                if s.get("nytt_notat") or s.get("lukk"):
                    td.oppdater_notatbok(n, s)
            elif t not in resultat:
                resultat[t] = {"score": 0, "kort": "nyhetsboten svarte ikke"}
    return resultat


def analytikernes_syn(d):
    """Meglerhusenes syn som KJØP/HOLD/SELG ut fra Yahoo-anbefalingen (eller oppsiden hvis anbefaling mangler)."""
    if not d:
        return None
    a = (d.get("anbefaling") or "").lower()
    if a in ("strong_buy", "buy"):
        return "KJØP"
    if a == "hold":
        return "HOLD"
    if a in ("underperform", "sell"):
        return "SELG"
    o = d.get("oppside")
    if o is None:
        return None
    return "KJØP" if o >= 0.10 else ("SELG" if o <= -0.05 else "HOLD")


def analytikeren(univers, pris, risiko, mom, trend, nyheter, eier, data=None, marked=None):
    """Steg 1: blindanalyse uten meglerhusenes kursmål/graderinger. Steg 2: sammenligning med dem.
    Returnerer {navn: {"anbefaling", "sikkerhet", "begrunnelse", "egen", "egen_sikkerhet", "egen_begrunnelse",
                       "analytikernes_syn", "analytikere", "hvorfor", "endret"}}"""
    data = data or {}
    bok = td.notatbok()

    # ---------- steg 1: BLINDANALYSE (ingen kursmål, ingen anbefalinger, ingen graderinger)
    linjer = []
    if marked and marked.get("tekst"):
        linjer.append("MARKEDSBOTEN:\n" + marked["tekst"] + "\n")
    linjer.append("Aksje | marked | bransje | pris | risiko | nyheter | opp siste år | trend | eier vi den? | nyhet kort | "
                  "innsidehandel | kalender | verdsettelse | notatbok")
    median = td.bransje_median(data)
    for t in pris:
        n = nyheter.get(t, {"score": 0, "kort": ""})
        _km, _gr, inn, kal = td.aksjedata_tekst(data.get(t))
        linjer.append(f"{mb.AKSJER[t][0]} | {mb.AKSJER[t][1]} | {mb.AKSJER[t][2]} | {pris[t]:+.1f} | "
                      f"{risiko[t]:+.1f} | {n['score']:+.0f} | {mom[t]:+.0%} | "
                      f"{'over' if trend[t] else 'under'} 200d | {'ja' if t in eier else 'nei'} | {n['kort']} | "
                      f"{inn} | {kal} | {td.verdsettelse_tekst(data.get(t), median.get(mb.AKSJER[t][2]))} | "
                      f"{td.notat_tekst(mb.AKSJER[t][0], bok) or '–'}")
    linjer.append(td.laerdommer_tekst())
    if FAKE:
        egen = {mb.AKSJER[t][0]: {"anbefaling": "KJØP" if pris[t] + n_s > 2 else ("HOLD" if pris[t] > 0 else "SELG"),
                                  "sikkerhet": 3, "begrunnelse": "falsk test"}
                for t in pris for n_s in [nyheter.get(t, {"score": 0})["score"]]}
    else:
        egen = spor_ai(MODELL_SMART, SYSTEM_ANALYTIKER, "\n".join(linjer), 8000) or {}

    # ---------- steg 2: SAMMENLIGNING med meglerhusenes analytikere
    navn_t = {mb.AKSJER[t][0]: t for t in pris}
    rader = []
    for k, v in egen.items():
        t = navn_t.get(k)
        if not t or not isinstance(v, dict):
            continue
        km, gr, _inn, _kal = td.aksjedata_tekst(data.get(t))
        syn = analytikernes_syn(data.get(t)) or "ingen data"
        rader.append(f"{k} | egen: {v.get('anbefaling')} (sikkerhet {v.get('sikkerhet', '?')}) – {v.get('begrunnelse', '')} | "
                     f"analytikerne: {syn}, kursmål {km} | graderinger 30d: {gr}")
    if not rader:
        sml = {}
    elif FAKE:
        sml = {k: {"endelig": v["anbefaling"], "sikkerhet": v.get("sikkerhet", 3),
                   "analytikere": "UENIG" if len(k) % 3 == 0 else "ENIG", "hvorfor": "falsk test"}
               for k, v in egen.items() if isinstance(v, dict)}
    else:
        try:
            sml = spor_ai(MODELL_SMART, SYSTEM_SAMMENLIGN,
                          "Aksje | din egen vurdering fra steg 1 | analytikernes syn | graderinger\n" + "\n".join(rader),
                          5000) or {}
        except Budsjett:
            raise
        except Exception:
            sml = {}   # steg 2 feilet: bruk blindanalysen uendret

    ut = {}
    for k, v in egen.items():
        t = navn_t.get(k)
        if not t or not isinstance(v, dict):
            continue
        s2 = sml.get(k) if isinstance(sml.get(k), dict) else {}
        endelig = s2.get("endelig") if s2.get("endelig") in ("KJØP", "HOLD", "SELG") else v.get("anbefaling")
        ut[k] = {"anbefaling": endelig,
                 "sikkerhet": s2.get("sikkerhet", v.get("sikkerhet")),
                 "begrunnelse": v.get("begrunnelse", "") + (f" | Sammenlignet med analytikerne ({s2.get('analytikere', '?').lower()}): {s2['hvorfor']}" if s2.get("hvorfor") else ""),
                 "egen": v.get("anbefaling"), "egen_sikkerhet": v.get("sikkerhet"),
                 "egen_begrunnelse": v.get("begrunnelse", ""),
                 "analytikernes_syn": analytikernes_syn(data.get(t)),
                 "oppside": (data.get(t) or {}).get("oppside"),
                 "analytikere": s2.get("analytikere") or ("INGEN DATA" if not analytikernes_syn(data.get(t)) else "?"),
                 "hvorfor": str(s2.get("hvorfor", ""))[:200],
                 "endret": endelig != v.get("anbefaling")}
    return ut


ANALYTIKER_LOGG = MAPPE / "ai_analytiker_sjekk.csv"


def logg_analytiker_sjekk(dato, analyse, kurs_nok):
    """Lagrer egen vurdering og analytikernes syn side om side hver dag, så vi senere kan måle hvem som traff."""
    ny = not ANALYTIKER_LOGG.exists()
    navn_t = {mb.AKSJER[t][0]: t for t in mb.AKSJER}
    with open(ANALYTIKER_LOGG, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if ny:
            w.writerow(["dato", "aksje", "kurs_nok", "egen", "egen_sikkerhet", "analytikernes_syn", "oppside_kursmaal",
                        "enig_uenig", "endelig", "endret", "egen_begrunnelse", "hvorfor"])
        for k, v in analyse.items():
            t = navn_t.get(k)
            w.writerow([dato, k, f"{kurs_nok.get(t, 0):.2f}" if t else "", v.get("egen"), v.get("egen_sikkerhet"),
                        v.get("analytikernes_syn") or "", f"{v['oppside']:.3f}" if v.get("oppside") is not None else "",
                        v.get("analytikere"), v.get("anbefaling"), "ja" if v.get("endret") else "nei",
                        v.get("egen_begrunnelse", ""), v.get("hvorfor", "")])


def advokaten(analyse, eier, data, nyheter):
    """Argumenterer mot hvert NYTT kjøp. Billig modell, ett kall. {navn: {"risiko", "mot"}}"""
    navn_t = {mb.AKSJER[t][0]: t for t in mb.AKSJER}
    nye = [k for k, v in analyse.items() if v.get("anbefaling") == "KJØP" and k not in eier and k in navn_t]
    nye = sorted(nye, key=lambda k: -float(analyse[k].get("sikkerhet") or 0))[:15]
    if not nye:
        return {}
    if FAKE:
        return {k: {"risiko": 2 + len(k) % 3, "mot": "falsk test: har steget mye, rapport snart"} for k in nye}
    linjer = []
    median = td.bransje_median(data)
    for k in nye:
        t = navn_t[k]
        km, gr, inn, kal = td.aksjedata_tekst(data.get(t))
        linjer.append(f"{k} ({mb.AKSJER[t][1]}, {mb.AKSJER[t][2]}): analytiker: {analyse[k].get('begrunnelse', '')} | "
                      f"nyheter: {nyheter.get(t, {}).get('kort', '')} | kursmål: {km} | graderinger: {gr} | innside: {inn} | "
                      f"kalender: {kal} | verdsettelse: {td.verdsettelse_tekst(data.get(t), median.get(mb.AKSJER[t][2]))} | notatbok: {td.notat_tekst(k) or '–'}")
    svar = spor_ai(MODELL_NYHET, SYSTEM_ADVOKAT, "\n".join(linjer), 2500) or {}
    ut = {}
    for k, v in svar.items():
        if k in nye and isinstance(v, dict):
            try:
                r = max(1, min(5, int(float(v.get("risiko", 3)))))
            except (TypeError, ValueError):
                r = 3
            ut[k] = {"risiko": r, "mot": str(v.get("mot", ""))[:200]}
    return ut


def forvalteren(analyse, eier, marked=None, advokat=None, naa_andel=None, hvile=()):
    """naa_andel: {ticker: andel av porteføljen nå}, så forvalteren ser hvor mye vi har i hver aksje og i kontanter."""
    advokat = advokat or {}
    andel_navn = {mb.AKSJER[t][0]: a for t, a in (naa_andel or {}).items()}
    eier_tekst = ", ".join(f"{n} ({andel_navn[n]:.1%})" if n in andel_navn else n for n in eier)
    if andel_navn:
        eier_tekst += f". Kontanter: {1 - sum(andel_navn.values()):.1%}"
    if hvile:
        eier_tekst += (f"\n\nSTÅR I RO (handlet for under {HVILE_DAGER} børsdager siden, kan ikke kjøpes eller selges nå, "
                       f"unntatt hvis analytikeren sier SELG): {', '.join(hvile)}")
    kjop = {k: v for k, v in analyse.items() if v.get("anbefaling") in ("KJØP", "HOLD")}
    start = ("" if len(eier) >= 5 else f"VI EIER BARE {len(eier)} AKSJER: Regelen om maks 3 kjøp per dag gjelder IKKE i dag. "
             "Bygg opp porteføljen nå, med opptil 10 aksjer.\n")
    tekst = (start + f"Vi eier nå: {eier_tekst or 'ingenting (bare kontanter)'}\n\n"
             "Analytikerens KJØP/HOLD-liste:\n" +
             "\n".join(f"{k}: {v['anbefaling']} (sikkerhet {v.get('sikkerhet', '?')}) – "
                       f"{[x for x in mb.AKSJER.values() if x[0] == k][0][1:]} – {v.get('begrunnelse', '')}"
                       + (f" | ADVOKAT risiko {advokat[k]['risiko']}: {advokat[k]['mot']}" if k in advokat else "")
                       for k, v in kjop.items()))
    if marked and marked.get("signaler"):
        tekst += "\n\nMARKEDSBOTEN: " + "; ".join(marked["signaler"])
    tekst += td.laerdommer_tekst()
    if FAKE:
        beste = [k for k, v in kjop.items() if v["anbefaling"] == "KJØP"][:10]
        return {"portefolje": {k: 0.1 for k in beste}, "kontanter": 1 - 0.1 * len(beste), "kommentar": "falsk test"}
    return spor_ai(MODELL_SMART, SYSTEM_FORVALTER, tekst, 1500)


def hvilende(datoer):
    """{aksje: siste handelsdato} for aksjer AI-teamet har handlet de siste HVILE_DAGER børsdagene."""
    sist = {}
    if LOGG.exists():
        with open(LOGG, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["team"] == "AI-teamet" and r["handling"] in ("KJØP", "SELG", "JUSTER"):
                    sist[r["aksje"]] = max(r["dato"], sist.get(r["aksje"], ""))
    # dagens børsdag er ikke med i datoer ennå, derfor + 1
    return {n: d for n, d in sist.items() if sum(x > d for x in datoer) + 1 < HVILE_DAGER}


def hold_ro(forslag, naa_andel, analyse, univers, hvile):
    """Stopper for hyppig handel: aksjer i hvile beholdes med dagens andel, og kjøpes ikke tilbake.
    Unntak: sier analytikeren SELG, eller har filteret kastet ut aksjen, kan den selges med en gang."""
    ut, notater = dict(forslag), []
    eier = {mb.AKSJER[t][0]: t for t in naa_andel}
    for navn in hvile:
        if navn in eier:
            if eier[navn] not in univers or analyse.get(navn, {}).get("anbefaling") == "SELG":
                continue
            if not ut.get(navn):
                notater.append(f"venter med å selge {navn}: handlet for under {HVILE_DAGER} børsdager siden")
            ut[navn] = naa_andel[eier[navn]]
        elif ut.pop(navn, None):
            notater.append(f"venter med å kjøpe {navn} tilbake: handlet for under {HVILE_DAGER} børsdager siden")
    return ut, notater


def risikosjefen(forslag, univers, verden_over_snitt, fall_fra_topp, naa_andel=None):
    naa_andel = naa_andel or {}
    navn_t0 = {mb.AKSJER[t][0]: t for t in mb.AKSJER}
    tak = mb.vol_vekter([navn_t0[n] for n in forslag if n in navn_t0 and navn_t0[n] in univers], univers)
    """Faste regler. Returnerer (godkjent {ticker: andel}, liste med overstyringer)."""
    navn_til_t = {mb.AKSJER[t][0]: t for t in mb.AKSJER}
    godkjent, per_bransje, notater = {}, {}, []
    maks_aksjer = 1.0
    if not verden_over_snitt:
        maks_aksjer = 0.5
        notater.append("verdensindeksen er under 200-dagers snitt → maks 50 % i aksjer")
    if fall_fra_topp <= NODBREMS_FALL:
        maks_aksjer = 0.5
        notater.append(f"nødbrems: porteføljen har falt {fall_fra_topp:.0%} fra toppen → maks 50 % i aksjer")
    # aksjer vi allerede eier går foran nye kjøp, så et nytt kjøp aldri dytter ut en aksje forvalteren vil beholde
    def rekkefolge(x):
        try:
            a = float(x[1] or 0)
        except (TypeError, ValueError):
            a = 0.0
        return navn_til_t.get(x[0]) not in naa_andel, -a
    for navn, andel in sorted(forslag.items(), key=rekkefolge):
        t = navn_til_t.get(navn)
        try:
            andel = float(andel)
        except (TypeError, ValueError):
            continue
        if not t or t not in univers:
            notater.append(f"stoppet {navn}: ikke i filteret (for risikabel eller ukjent)")
            continue
        if len(godkjent) >= mb.MAKS_AKSJER:
            notater.append(f"stoppet {navn}: allerede {mb.MAKS_AKSJER} aksjer")
            continue
        b = mb.AKSJER[t][2]
        if per_bransje.get(b, 0) >= mb.MAKS_PER_BRANSJE:
            notater.append(f"stoppet {navn}: allerede {mb.MAKS_PER_BRANSJE} aksjer i {b}")
            continue
        maks = tak.get(t, 0.10)
        if andel > maks + 0.005:
            notater.append(f"kuttet {navn} fra {andel:.0%} til {maks:.0%}" + (" (svinger mye)" if maks < 0.095 else ""))
        andel = min(andel, maks)
        if andel <= 0:
            continue
        godkjent[t] = andel
        per_bransje[b] = per_bransje.get(b, 0) + 1
    # maks antall bytter per dag (gjelder ikke mens porteføljen bygges opp, under 5 aksjer)
    if len(naa_andel) >= 5:
        salg = [t for t in naa_andel if t not in godkjent]
        kjop = sorted([t for t in godkjent if t not in naa_andel], key=lambda t: -godkjent[t])
        salg.sort(key=lambda t: t in univers)  # aksjer filteret har kastet ut selges først
        for i, t in enumerate(salg):
            if i >= MAKS_BYTTER_PER_DAG:
                godkjent[t] = naa_andel[t]
                notater.append(f"utsatte salg av {mb.AKSJER[t][0]}: maks {MAKS_BYTTER_PER_DAG} salg per dag")
        for i, t in enumerate(kjop):
            if i >= MAKS_BYTTER_PER_DAG:
                del godkjent[t]
                notater.append(f"utsatte kjøp av {mb.AKSJER[t][0]}: maks {MAKS_BYTTER_PER_DAG} kjøp per dag")
    total = sum(godkjent.values())
    if total > maks_aksjer:
        godkjent = {t: a * maks_aksjer / total for t, a in godkjent.items()}
    return godkjent, notater


# ============================================================ PORTEFØLJER
def ny_portefolje():
    return {"kontanter": mb.STARTKAPITAL, "antall": {}, "topp": mb.STARTKAPITAL, "kostnader": 0.0, "handler": 0,
            "rentefond": 0.0, "rentefond_ut": [], "rente_dato": None, "renter": 0.0}


def verdi(p, kurs):
    return (p["kontanter"] + p.get("rentefond", 0.0) + sum(x["belop"] for x in p.get("rentefond_ut", []))
            + sum(n * kurs[t] for t, n in p["antall"].items() if kurs.get(t)))


def _borsdager_fram(dato_iso, n):
    d = date.fromisoformat(dato_iso)
    while n > 0:
        d = d.fromordinal(d.toordinal() + 1)
        if d.weekday() < 5:
            n -= 1
    return d.isoformat()


def rentefond(p, kurs, idag, behov=None):
    """Rentekontoen: renter, og flytting av penger mellom aksjekonto og rentekonto.
    Kontanter over bufferen settes på rentekontoen. Mangler det kontanter (buffer eller dagens kjøp),
    tas pengene ut – samme dag (eller etter RENTEFOND_DAGER hvis det er et pengemarkedsfond).
    Returnerer renter opptjent siden forrige gang (kr)."""
    for k, v in (("rentefond", 0.0), ("rentefond_ut", []), ("rente_dato", None), ("renter", 0.0)):
        p.setdefault(k, v)
    if not mb.BRUK_RENTEKONTO:                       # rentekonto av: alt står som vanlige kontanter
        p["kontanter"] += p["rentefond"] + sum(x["belop"] for x in p["rentefond_ut"])
        p["rentefond"], p["rentefond_ut"] = 0.0, []
        return 0.0
    renter = 0.0
    if p["rente_dato"] and p["rentefond"] > 0:
        dager = (date.fromisoformat(idag) - date.fromisoformat(p["rente_dato"])).days
        if dager > 0:
            renter = p["rentefond"] * ((1 + mb.RENTE_PENGEMARKED) ** (dager / 365) - 1)
            p["rentefond"] += renter
            p["renter"] += renter
    p["rente_dato"] = idag
    for x in [x for x in p["rentefond_ut"] if x["dato"] <= idag or mb.RENTEFOND_DAGER == 0]:
        p["kontanter"] += x["belop"]
        p["rentefond_ut"].remove(x)
    if behov is not None:
        p["reservert"] = behov       # penger satt av til kjøp teamet har bestemt, men ikke fått gjort ennå
    total = verdi(p, kurs)
    maal = max(mb.KONTANT_BUFFER * total, p.get("reservert", 0.0))
    paa_vei = sum(x["belop"] for x in p["rentefond_ut"])
    if p["kontanter"] > maal + 1000:
        inn = p["kontanter"] - maal
        p["rentefond"] += inn
        p["kontanter"] -= inn
    elif p["kontanter"] + paa_vei < maal - 1000 and p["rentefond"] > 0:
        ut = min(p["rentefond"], maal - p["kontanter"] - paa_vei)
        p["rentefond"] -= ut
        if mb.RENTEFOND_DAGER == 0:
            p["kontanter"] += ut                     # rentekonto: pengene er der med en gang
        else:
            p["rentefond_ut"].append({"belop": ut, "dato": _borsdager_fram(idag, mb.RENTEFOND_DAGER)})
    return renter


def bytt(p, maal, kurs, navn, dato, grunner, logg, hold=(), brems=False):
    """hold: aksjer vi eier der analytikeren sa HOLD. De kan selges ned, men aldri kjøpes mer av."""
    total = verdi(p, kurs) * 0.99  # 1 % buffer til kurtasje
    def handle(t, belop):
        kost = mb.handelskostnad(mb.AKSJER[t][1], belop)
        p["antall"][t] = p["antall"].get(t, 0) + belop / kurs[t]
        p["kontanter"] -= belop + kost
        p["kostnader"] += kost
        p["handler"] += 1
        if abs(p["antall"][t] * kurs[t]) < 1:
            del p["antall"][t]
    for t in list(p["antall"]):
        if t not in maal and kurs.get(t):
            logg.append([dato, navn, mb.AKSJER[t][0], "SELG", "", grunner.get(t, "ikke lenger valgt")])
            handle(t, -p["antall"][t] * kurs[t])
    def kan_kjope(t, diff):
        """Kjøp bare for kontanter som faktisk er på kontoen (penger fra rentefondet kan være underveis)."""
        if diff <= 0:
            return diff, ""
        ledig = p["kontanter"] - mb.handelskostnad(mb.AKSJER[t][1], diff) - 100
        if ledig >= diff:
            return diff, ""
        if ledig < 2000:
            return 0, " – VENTER: pengene fra rentekontoen er ikke kommet ennå"
        return ledig, f" – delvis ({ledig:,.0f} kr), resten når pengene fra rentekontoen kommer".replace(",", " ")
    for t, andel in sorted(maal.items(), key=lambda x: -x[1]):
        if not kurs.get(t):
            continue
        diff = total * andel - p["antall"].get(t, 0) * kurs[t]
        if t not in p["antall"]:
            belop, merk = kan_kjope(t, diff)
            logg.append([dato, navn, mb.AKSJER[t][0], "KJØP" if belop > 0 else "VENTER", f"{andel:.0%}", grunner.get(t, "") + merk])
            if belop > 0:
                handle(t, belop)
        elif t in hold and diff > 0:
            continue                                  # HOLD = behold det vi har, ikke kjøp mer
        elif mb.skal_justeres(diff, total * andel, total, brems):
            belop, merk = kan_kjope(t, diff)
            if belop != 0:
                logg.append([dato, navn, mb.AKSJER[t][0], "JUSTER", f"{andel:.0%}", "andelen hadde endret seg mye" + merk])
                handle(t, belop)


# ============================================================ HOVEDPROGRAM
def lag_saker(tickere, handlinger, andeler, i, kurs_nok, datoer, pris, risiko, mom, trend, nyheter, analyse):
    """Referenten skriver én sak per aksje. Lagrer i saker.json og returnerer sakene."""
    grunnlag = {t: referent.grunnlag_for(t, handlinger.get(t, "EIER"), andeler.get(t), i, kurs_nok, datoer,
                                          pris, risiko, mom, trend, nyheter, analyse) for t in tickere}
    tekster = referent.skriv_saker(grunnlag)
    saker = json.loads(SAKER.read_text()) if SAKER.exists() else {}
    ut = {}
    for t, g in grunnlag.items():
        navn = mb.AKSJER[t][0]
        sak = dict(tekster.get(navn, {}))
        sak.update({"aksje": navn, "dato": datoer[i], "handling": g["handling"], "andel": g["andel_av_porteføljen"],
                    "marked": g["marked"], "bransje": g["bransje"], "selskap": g["selskap"].get("navn") or navn,
                    "hjemmeside": g["selskap"].get("hjemmeside"), "rapport": g["selskap"].get("rapport"),
                    "utbytte_ex": g["selskap"].get("utbytte_ex"), "kurs": g["kurs"],
                    "score": {"pris": g["prisboten"]["score"], "risiko": g["risikoboten"]["score"],
                              "nyheter": g["nyhetsboten"]["score"],
                              "analytiker": g["analytikeren"].get("anbefaling"),
                              "sikkerhet": g["analytikeren"].get("sikkerhet")}})
        ut[navn] = sak
        saker[navn] = sak
    SAKER.write_text(json.dumps(saker, ensure_ascii=False, indent=1))
    return ut


def kort_grunn(g):
    """Første setning av begrunnelsen, uten «KJØP:» foran og uten nyhetsdelen."""
    g = (g or "").split(" | nyheter")[0].replace(" (utført til åpningskurs)", "")
    for p in ("KJØP:", "SELG:", "BEHOLD:"):
        if g.startswith(p):
            g = g[len(p):]
    g = g.strip().split(". ")[0].rstrip(".")
    return g if len(g) <= 110 else g[:107].rsplit(" ", 1)[0] + " …"


def lagre_kvittering(dato, for_, etter, kurs, grunner):
    """Lagrer hva AI-teamet faktisk kjøpte og solgte denne dagen (antall, pris i kr, beløp, kurtasje)."""
    rader = []
    for t in sorted(set(for_) | set(etter)):
        d = etter.get(t, 0) - for_.get(t, 0)
        if not kurs.get(t) or abs(d * kurs[t]) < 1:
            continue
        belop = abs(d) * kurs[t]
        rader.append({"aksje": mb.AKSJER[t][0], "handling": "KJØP" if d > 0 else "SELG",
                      "type": "ny" if t not in for_ else ("alt" if t not in etter else "juster"),
                      "antall": round(abs(d), 2), "kurs": round(kurs[t], 2), "belop": round(belop),
                      "kurtasje": round(mb.handelskostnad(mb.AKSJER[t][1], belop)),
                      "grunn": ("økte andelen" if d > 0 else "minsket andelen") if t in for_ and t in etter
                      else (kort_grunn(grunner.get(t, "")) or ("ikke lenger valgt" if d < 0 else ""))})
    try:
        data = json.loads(HANDLER.read_text(encoding="utf-8") or "[]")
    except Exception:
        data = []
    data = [x for x in data if x["dato"] != dato] + [{"dato": dato, "handler": rader}]
    HANDLER.write_text(json.dumps(data[-90:], ensure_ascii=False, indent=1), encoding="utf-8")


def hold_aksjer(ordre, team, antall):
    """Aksjer teamet eier og som analytikeren sa HOLD på (står først i begrunnelsen, f.eks. «HOLD: Eier den …»)."""
    grunner = ordre.get("grunner_" + team) or {}
    return {t for t, g in grunner.items() if t in antall and str(g).startswith("HOLD:")}


def fyll_ordre(st, datoer, apning_nok, logg):
    """Utfører ventende ordre til ÅPNINGSKURSEN første børsdag etter kursene møtet brukte.
    Returnerer datoen de ble utført, eller None hvis den børsdagen ikke har kommet ennå."""
    o = st.get("ordre")
    if not o:
        return None
    k = next((n for n, d in enumerate(datoer) if d > o["basert_paa"]), None)
    if k is None:
        return None
    kurs_a = {t: apning_nok[t][k] for t in apning_nok if apning_nok[t][k]}
    td.registrer_bidrag(st, kurs_a, datoer[k])        # fra gårsdagens slutt til åpning, før vi handler
    for team in ("regel", "ai"):
        r = rentefond(st[team], kurs_a, datoer[k])
        if team == "ai" and r:
            td.legg_til_bidrag(datoer[k], "Rente fra rentekonto", r)
    for team, navn in (("regel", "Regel-teamet"), ("ai", "AI-teamet")):
        if o.get(team) is not None:
            grunner = {t: g + " (utført til åpningskurs)" for t, g in (o.get("grunner_" + team) or {}).items()}
            for_ = dict(st[team]["antall"])
            hold = hold_aksjer(o, team, for_)
            bytt(st[team], o[team], kurs_a, navn, datoer[k], grunner, logg, hold,
                 (o.get("brems") or {}).get(team, False))
            if team == "ai":
                try:
                    lagre_kvittering(datoer[k], for_, st[team]["antall"], kurs_a, grunner)
                except Exception as e:
                    print(f"(fikk ikke lagret dagens handler: {e})")
            v_t = verdi(st[team], kurs_a)
            st[team]["reservert"] = sum(max(0, a * v_t - st[team]["antall"].get(t, 0) * kurs_a.get(t, 0))
                                        for t, a in o[team].items() if kurs_a.get(t) and t not in hold
                                        and mb.skal_justeres(a * v_t - st[team]["antall"].get(t, 0) * kurs_a[t], a * v_t, v_t))
    for t in st["ai"]["antall"]:                       # nye aksjer regnes fra kjøpskursen
        st.setdefault("forrige_kurs_ai", {}).setdefault(t, kurs_a.get(t))
    st["ordre"] = None
    st["siste_utfort"] = datoer[k]
    return datoer[k]


def main():
    tving = "--mote" in sys.argv
    if "sjekk" in sys.argv:
        return sjekk()
    if "fyll" in sys.argv:
        modus = "fyll"
    elif "mote" in sys.argv or tving:
        modus = "mote"
    else:
        modus = "mote" if datetime.now().hour < 12 else "fyll"
    idag = date.today().isoformat()
    if modus == "mote" and not FAKE and not api_nokkel():
        sys.exit("Mangler API-nøkkel (ANTHROPIC_API_KEY eller api_nokkel.txt).")
    print(f"Modus: {'MORGENMØTE' if modus == 'mote' else 'KVELD: utfør ordre og oppdater'}  ({idag})")
    datoer, serier, kurs_nok, oms_nok, osebx, verden_nok, verden_usd, apning_nok = mb.last_data()
    i = len(datoer) - 1
    dato = datoer[i]          # siste dag med sluttkurser
    kurs = {t: kurs_nok[t][i] for t in kurs_nok if kurs_nok[t][i]}
    # sperre: hvis Yahoo sender gamle kurser (skjer av og til rundt midnatt), ikke skriv over nyere tall
    if VERDI.exists() and "sjekk" not in sys.argv and "backtest" not in sys.argv:
        sist_lagret = max((r["dato"] for r in csv.DictReader(open(VERDI))), default="")
        if dato < sist_lagret:
            print(f"STOPP: kursene fra Yahoo går bare til {dato}, men vi har allerede tall for {sist_lagret}. "
                  "Yahoo har trolig ikke oppdatert ennå – prøver igjen ved neste kjøring. Ingenting er endret.")
            return

    st = json.loads(TILSTAND.read_text()) if TILSTAND.exists() else {
        "start": dato, "osebx_start": osebx[i], "klp_start": verden_nok[i], "siste_mote": None,
        "ai": ny_portefolje(), "regel": ny_portefolje()}
    st.setdefault("ordre", None)
    referat, logg = [], []
    if "backtest" in sys.argv:
        print(backtest.tekst(backtest.kjor_lang()))
        return

    # 1) utfør ventende ordre hvis børsdagen de gjelder har åpnet (vanligvis i kveldskjøringen)
    utfort = fyll_ordre(st, datoer, apning_nok, logg)
    if utfort:
        print(f"Utførte ordrene til åpningskurs {utfort}.")
    for k in ("ai", "regel"):
        st[k]["topp"] = max(st[k]["topp"], verdi(st[k], kurs))

    # 2) morgenmøte: bestem dagens ordre ut fra gårsdagens sluttkurser og nattens nyheter
    mote = modus == "mote" and (tving or st["siste_mote"] != idag)
    if mote:
        print(f"\nTEAM-MØTE {idag} (sluttkurser fra {dato})")
        univers, fjernet = mb.filteret(i, serier, kurs_nok, oms_nok)
        pris, mom, trend = mb.prisboten(i, univers, kurs_nok)
        risiko = mb.risikoboten({t: univers[t] for t in pris})
        vu = [x for x in verden_usd[i - 199: i + 1] if x]
        verden_over = verden_usd[i] > mb.snitt(vu)
        referat.append(f"TEAM-MØTE {idag} (basert på sluttkurser {dato})  –  {len(univers)} aksjer i filteret")
        td.rydd_notatbok()
        print("  Markedsboten sjekker olje, renter, dollar og uro …")
        marked = td.markedsboten()
        print("  Henter kursmål, graderinger, innsidehandel og kalender …")
        data = {}
        for t in pris:
            try:
                data[t] = td.aksjedata(t)
            except Exception:
                data[t] = {}
        referat.append("\nMARKEDSBOTEN:\n" + (marked["tekst"] or "fikk ikke hentet markedsdata"))

        # --- regel-teamet (ingen AI)
        r_analyse = mb.analytikeren(pris, risiko, mom)
        r_valgt, r_andel, _ = mb.forvalter_og_risikosjef(r_analyse, set(st["regel"]["antall"]), verden_over)
        r_vekt = mb.vol_vekter(r_valgt, univers)
        r_sum = sum(r_vekt.values())
        if r_sum > r_andel:
            r_vekt = {t: a * r_andel / r_sum for t, a in r_vekt.items()}
        ordre = {"besluttet": idag, "basert_paa": dato,
                 "regel": r_vekt,
                 "grunner_regel": {t: f"regel-score {r_analyse[t][0]:+.1f}" for t in r_valgt},
                 "ai": None, "grunner_ai": {}, "brems": {"regel": r_andel < 1, "ai": False}}

        # --- AI-teamet
        try:
            print("  Nyhetsboten leser overskrifter …")
            nyheter = nyhetsboten(pris)
            print("  Analytikeren vurderer …")
            eier = [mb.AKSJER[t][0] for t in st["ai"]["antall"]]
            analyse = analytikeren(univers, pris, risiko, mom, trend, nyheter, set(st["ai"]["antall"]), data, marked)
            try:
                logg_analytiker_sjekk(idag, analyse, kurs)
            except Exception as e:
                referat.append(f"(loggingen av analytiker-sjekken feilet: {e})")
            print("  Forvalteren setter sammen porteføljen …")
            print("  Djevelens advokat argumenterer mot nye kjøp …")
            try:
                advokat = advokaten(analyse, eier, data, nyheter)
            except Budsjett:
                raise
            except Exception as e:
                advokat = {}
                referat.append(f"(djevelens advokat feilet: {e})")
            v_naa = verdi(st["ai"], kurs)
            naa_andel = {t: n * kurs[t] / v_naa for t, n in st["ai"]["antall"].items() if kurs.get(t)}
            hvile = hvilende(datoer)
            plan = forvalteren(analyse, eier, marked, advokat, naa_andel, hvile)
            fall = verdi(st["ai"], kurs) / st["ai"]["topp"] - 1
            forslag, ro_notater = hold_ro(plan.get("portefolje") or {}, naa_andel, analyse, univers, hvile)
            godkjent, notater = risikosjefen(forslag, univers, verden_over, fall, naa_andel)
            notater = ro_notater + notater
            ordre["brems"]["ai"] = not verden_over or fall <= NODBREMS_FALL
            navn_til_t = {mb.AKSJER[t][0]: t for t in mb.AKSJER}
            grunner = {}
            for t in godkjent:
                a = analyse.get(mb.AKSJER[t][0], {})
                grunner[t] = f"{a.get('anbefaling', '?')}: {a.get('begrunnelse', '')} | nyheter: {nyheter.get(t, {}).get('kort', '')}"
            for t in st["ai"]["antall"]:
                if t not in godkjent:
                    a = analyse.get(mb.AKSJER[t][0], {})
                    grunner[t] = f"{a.get('anbefaling', 'ikke vurdert')}: {a.get('begrunnelse', 'falt ut av filteret')}"
            for nt in notater:
                logg.append([idag, "AI-teamet", "-", "RISIKOSJEF", "", nt])
            ordre["ai"], ordre["grunner_ai"] = godkjent, grunner
            selg_p = [t for t in st["ai"]["antall"] if t not in godkjent]
            kjop_p = [t for t in godkjent if t not in st["ai"]["antall"]]
            # --- referenten skriver saker for dagens kjøp og salg
            print("  Referenten skriver saker …")
            navn_t = {mb.AKSJER[t][0]: t for t in mb.AKSJER}
            handlet = {**{t: "SELG" for t in selg_p}, **{t: "KJØP" for t in kjop_p}}
            try:
                dagens_saker = lag_saker(list(handlet), handlet, godkjent, i, kurs_nok, datoer, pris, risiko,
                                         mom, trend, nyheter, analyse)
            except Budsjett:
                raise
            except Exception as e:
                dagens_saker = {}
                referat.append(f"(referenten feilet: {e})")
            mote_json = {"dato": idag, "basert_paa": dato, "kommentar": plan.get("kommentar", ""), "risikosjef": notater,
                         "marked": marked.get("signaler", []),
                         "advokat": [{"aksje": k, **v} for k, v in sorted(advokat.items(), key=lambda x: -x[1]["risiko"])],
                         "handler": [{"aksje": mb.AKSJER[t][0], "handling": h,
                                      "andel": f"{godkjent.get(t, 0):.0%}" if h == "KJØP" else ""} for t, h in handlet.items()],
                         "saker": dagens_saker,
                         "nyheter": [{"aksje": mb.AKSJER[t][0], "score": n["score"], "kort": n["kort"]}
                                     for t, n in sorted(nyheter.items(), key=lambda x: -abs(x[1]["score"])) if n["score"]],
                         "kjop_liste": [{"aksje": k, **v} for k, v in analyse.items() if v.get("anbefaling") == "KJØP"],
                         "mot_analytikerne": [{"aksje": k, "egen": v.get("egen"), "analytikerne": v.get("analytikernes_syn"),
                                               "endelig": v.get("anbefaling"), "endret": v.get("endret"),
                                               "hvorfor": v.get("hvorfor", "")}
                                              for k, v in analyse.items()
                                              if v.get("analytikere") == "UENIG" or v.get("endret")]}
            MOTEREFERAT.mkdir(exist_ok=True)
            (MOTEREFERAT / f"mote_{idag}.json").write_text(json.dumps(mote_json, ensure_ascii=False, indent=1))
            referat.append("\nFORVALTEREN SIER: " + str(plan.get("kommentar", "")))
            referat.append("\nRISIKOSJEFEN: " + ("; ".join(notater) if notater else "godkjente alt"))
            referat.append("\nNYHETSBOTEN (aksjer med nyheter):")
            for t, n in sorted(nyheter.items(), key=lambda x: -abs(x[1]["score"])):
                if n["score"] != 0:
                    referat.append(f"  {mb.AKSJER[t][0]:7} {n['score']:+.0f}  {n['kort']}")
            uenig = [(k, v) for k, v in analyse.items() if v.get("analytikere") == "UENIG" or v.get("endret")]
            referat.append("\nTEAMET MOT ANALYTIKERNE (egen research først, så sammenlignet):")
            for k, v in uenig:
                referat.append(f"  {k:7} egen {v.get('egen')} / analytikerne {v.get('analytikernes_syn') or '?'} → "
                               f"{v.get('anbefaling')}{' (endret)' if v.get('endret') else ''}  {v.get('hvorfor', '')}")
            if not uenig:
                referat.append("  enig med analytikerne om alt")
            referat.append("\nANALYTIKEREN (KJØP):")
            for k, v in analyse.items():
                if v.get("anbefaling") == "KJØP":
                    referat.append(f"  {k:7} sikkerhet {v.get('sikkerhet', '?')}  {v.get('begrunnelse', '')}")
            st["siste_mote"] = idag
        except Budsjett as e:
            referat.append(f"\nAI-TEAMET HOPPET OVER: {e} AI-porteføljen står urørt til neste måned.")
            st["siste_mote"] = idag
        except Exception as e:
            referat.append(f"\nAI-TEAMET FEILET ({e}). Prøver igjen neste kjøring.")
        st["ordre"] = ordre   # regel-teamets ordre lagres alltid; AI-delen er None hvis AI-en feilet
        # ta ut nok fra rentekontoen hvis dagens kjøp trenger mer enn bufferen
        for team in ("regel", "ai"):
            maal_t = ordre.get(team) or {}
            v_t = verdi(st[team], kurs)
            hold = hold_aksjer(ordre, team, st[team]["antall"])
            behov = sum(max(0, a * v_t - st[team]["antall"].get(t, 0) * kurs.get(t, 0))
                        for t, a in maal_t.items() if t not in hold)
            rentefond(st[team], kurs, idag, behov)
        MOTEREFERAT.mkdir(exist_ok=True)
        (MOTEREFERAT / f"mote_{idag}.txt").write_text("\n".join(referat))

    # --- mangler det saker for aksjer vi eier (f.eks. fra før referenten fantes)? Lag dem nå.
    saker_naa = json.loads(SAKER.read_text()) if SAKER.exists() else {}
    mangler = [t for t in st["ai"]["antall"] if not saker_naa.get(mb.AKSJER[t][0], {}).get("kort")]
    if mangler and (FAKE or api_nokkel()):
        try:
            print(f"\nReferenten skriver saker for {len(mangler)} aksjer vi eier …")
            u, _ = mb.filteret(i, serier, kurs_nok, oms_nok)
            u.update({t: {"vol": 0.3, "omsetning": 0} for t in mangler if t not in u})
            p_, m_, tr_ = mb.prisboten(i, u, kurs_nok)
            r_ = mb.risikoboten({t: u[t] for t in p_})
            ny_ = nyhetsboten(mangler)
            v_ = verdi(st["ai"], kurs)
            andel_ = {t: st["ai"]["antall"][t] * kurs[t] / v_ for t in mangler}
            sakene = lag_saker(mangler, {t: "KJØP" for t in mangler}, andel_, i, kurs_nok, datoer,
                               p_, r_, m_, tr_, ny_, {})
            # legg dem inn i møtet der aksjen ble kjøpt
            kjopt = {}
            if LOGG.exists():
                for r in csv.DictReader(open(LOGG, encoding="utf-8")):
                    if r["team"] == "AI-teamet" and r["handling"] == "KJØP":
                        kjopt[r["aksje"]] = r["dato"]
            for navn, sak in sakene.items():
                f = MOTEREFERAT / f"mote_{kjopt.get(navn, dato)}.json"
                mj = json.loads(f.read_text()) if f.exists() else {"dato": kjopt.get(navn, dato), "kommentar": "",
                                                                    "risikosjef": [], "handler": [], "saker": {}}
                sak["dato"] = mj["dato"]
                mj["saker"][navn] = sak
                if not any(h["aksje"] == navn for h in mj["handler"]):
                    mj["handler"].append({"aksje": navn, "handling": "KJØP", "andel": sak.get("andel", "")})
                MOTEREFERAT.mkdir(exist_ok=True)
                f.write_text(json.dumps(mj, ensure_ascii=False, indent=1))
        except Exception as e:
            print(f"(referenten feilet: {e})")

    # --- logg og rapport
    ny_logg = not LOGG.exists()
    with open(LOGG, "a", newline="") as f:
        w = csv.writer(f)
        if ny_logg:
            w.writerow(["dato", "team", "aksje", "handling", "andel", "begrunnelse"])
        w.writerows(logg)
    v_ai, v_regel = verdi(st["ai"], kurs), verdi(st["regel"], kurs)
    v_osebx = mb.STARTKAPITAL * osebx[i] / st["osebx_start"]
    v_klp = mb.STARTKAPITAL * verden_nok[i] / st["klp_start"]
    rader = {}
    if VERDI.exists():
        for r in csv.DictReader(open(VERDI)):
            rader[r["dato"]] = r
    rader[dato] = {"dato": dato, "ai": round(v_ai), "regel": round(v_regel), "osebx": round(v_osebx), "klp": round(v_klp)}

    # --- flere indekser å sammenligne med (S&P 500, Nasdaq, hele verden, Europa) – alt i kroner fra startdagen
    try:
        ekstra = mb.ekstra_indekser(datoer)
    except Exception as e:
        print(f"(fikk ikke hentet ekstra indekser: {e})")
        ekstra = {}
    st0 = next((n for n, d in enumerate(datoer) if d >= st["start"]), i)
    v_ekstra = {}
    for k, serie in ekstra.items():
        start_v = next((x for x in serie[st0:] if x), None)
        if not start_v:
            continue
        for n in range(st0, i + 1):        # regn ut alle dager fra start, så grafen blir komplett med en gang
            if datoer[n] in rader and serie[n]:
                rader[datoer[n]][k] = round(mb.STARTKAPITAL * serie[n] / start_v)
        if serie[i]:
            v_ekstra[k] = mb.STARTKAPITAL * serie[i] / start_v
    felt = ["dato", "ai", "regel", "osebx", "klp"] + list(mb.EKSTRA_INDEKSER)
    with open(VERDI, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=felt, extrasaction="ignore", restval="")
        w.writeheader()
        w.writerows(rader[d] for d in sorted(rader))
    for k in ("ai", "regel"):
        st[k]["topp"] = max(st[k]["topp"], verdi(st[k], kurs))
    td.registrer_bidrag(st, kurs, dato)                # fra åpning (eller i går) til dagens slutt
    for team in ("regel", "ai"):
        r = rentefond(st[team], kurs, idag)
        if team == "ai" and r:
            td.legg_til_bidrag(dato, "Rente fra rentekonto", r)
    TILSTAND.write_text(json.dumps(st, indent=1))

    # --- markedet, etterpå-sjekk og læringsboten (lærdommer skrives maks én gang i uka, i kveldskjøringen)
    try:
        marked_naa = marked if mote else td.markedsboten()
    except Exception:
        marked_naa = {"rader": [], "tekst": "", "signaler": []}
    verdi_rader = list(csv.DictReader(open(VERDI)))
    sjekk_liste = td.etterpaa_sjekk(LOGG, datoer, kurs_nok, osebx, verden_nok)
    if modus == "fyll" and td.trenger_laering() and (FAKE or api_nokkel()):
        try:
            print("\nLæringsboten ser på hva som har gått bra og dårlig …")
            td.laeringsboten(spor_ai, MODELL_NYHET, sjekk_liste, marked_naa.get("tekst", ""), verdi_rader)
        except Budsjett:
            pass
        except Exception as e:
            print(f"(læringsboten feilet: {e})")
    if modus == "fyll" and backtest.trenger_ny():
        try:
            print("\nTester regel-teamet på gamle kurser (én gang i uka, tar litt tid) …")
            print(backtest.tekst(backtest.kjor_lang()))
        except Exception as e:
            print(f"(backtesten feilet: {e})")

    L = [f"AI-TEAMET – PAPER TRADING (lekepenger)   oppdatert {datetime.now():%d.%m.%Y %H:%M}",
         f"Startet {st['start']} med {mb.STARTKAPITAL:,.0f} kr per team. Siste team-møte: {st['siste_mote']}".replace(",", " "), ""]
    sammen = [("AI-teamet", v_ai), ("Regel-teamet (uten AI)", v_regel),
              ("OSEBX (indeksfond)", v_osebx), ("KLP AksjeGlobal", v_klp)]
    sammen += [(mb.EKSTRA_INDEKSER[k][0], v) for k, v in v_ekstra.items()]
    for navn, v in sorted(sammen, key=lambda x: -x[1]):
        L.append(f"  {navn:28}{v:>12,.0f} kr  {v / mb.STARTKAPITAL - 1:+7.1%}".replace(",", " "))
    L.append("")
    L.append("SLÅR AI-TEAMET INDEKSENE? (forskjell i kroner)")
    for navn, v in sammen[2:]:
        L.append(f"  vs {navn:28}{v_ai - v:>+12,.0f} kr  {'✓ foran' if v_ai >= v else '✗ bak'}".replace(",", " "))
    L.append("")
    L.append("AI-teamet eier: " + (", ".join(f"{mb.AKSJER[t][0]} ({n * kurs[t] / v_ai:.0%})"
                                             for t, n in st["ai"]["antall"].items() if kurs.get(t)) or "bare kontanter"))
    paa_vei = sum(x["belop"] for x in st["ai"].get("rentefond_ut", []))
    if not mb.BRUK_RENTEKONTO:
        L.append(f"Kontanter: {st['ai']['kontanter']:,.0f} kr. Kurtasje så langt: {st['ai']['kostnader']:,.0f} kr.".replace(",", " "))
    else:
      L.append(f"Kontanter: {st['ai']['kontanter']:,.0f} kr · på rentekonto: {st['ai'].get('rentefond', 0):,.0f} kr"
             f"{f' · på vei fra rentekonto: {paa_vei:,.0f} kr' if paa_vei else ''} · renter så langt: {st['ai'].get('renter', 0):,.0f} kr. "
             f"Kurtasje så langt: {st['ai']['kostnader']:,.0f} kr.".replace(",", " "))
    L.append(f"AI-kostnad denne måneden: {maanedens_kostnad():.2f} kr av maks {MAKS_KR_PER_MND:.0f} kr.")
    L += ["", "HVORFOR GIKK VI OPP/NED SISTE UKE: " + td.hvorfor_tekst(verdi_rader, 7)]
    ts = td.treffsikkerhet(sjekk_liste)
    if ts:
        L.append("ETTERPÅ-SJEKK: " + "; ".join(f"etter 1 {'uke' if k == 'uke' else ('måned' if k == 'mnd' else 'kvartal')}: "
                                               f"{v['riktige']} av {v['antall']} handler slo indeksen"
                                               for k, v in ts.items()))
    if marked_naa.get("signaler"):
        L.append("MARKEDSBOTEN: " + "; ".join(marked_naa["signaler"]))
    if referat:
        L += ["", *referat]
    (RAPPORT).write_text("\n".join(L))
    print("\n" + "\n".join(L))

    # --- nettside
    beholdning = [{"navn": mb.AKSJER[t][0], "marked": mb.AKSJER[t][1], "bransje": mb.AKSJER[t][2],
                   "andel": n * kurs[t] / v_ai, "verdi": n * kurs[t]}
                  for t, n in st["ai"]["antall"].items() if kurs.get(t)]
    # detaljer for hver aksje vi eier (kursgraf, selskap, eiere, kursmål) – fra Yahoo, uten AI
    detaljer = {}
    kjopt = {}
    if LOGG.exists():
        for r in csv.DictReader(open(LOGG, encoding="utf-8")):
            if r["team"] == "AI-teamet" and r["handling"] == "KJØP":
                kjopt[r["aksje"]] = r["dato"]
    ventende, skal_kjope, plan = [], [], []
    if st.get("ordre") and st["ordre"].get("ai") is not None:
        o_ai = st["ordre"]["ai"]
        skal_kjope = [t for t in o_ai if t not in st["ai"]["antall"]]
        ventende = ([{"handling": "SELG", "aksje": mb.AKSJER[t][0], "andel": ""} for t in st["ai"]["antall"] if t not in o_ai] +
                    [{"handling": "KJØP", "aksje": mb.AKSJER[t][0], "andel": f"{o_ai[t]:.0%}"} for t in skal_kjope])
        # plan med omtrentlig antall og pris (gårsdagens sluttkurs) – endelig pris blir åpningskursen
        g_ai = st["ordre"].get("grunner_ai") or {}
        for t in st["ai"]["antall"]:
            if t not in o_ai and kurs.get(t):
                n = st["ai"]["antall"][t]
                plan.append({"aksje": mb.AKSJER[t][0], "handling": "SELG", "antall": n, "kurs": kurs[t],
                             "belop": n * kurs[t], "grunn": kort_grunn(g_ai.get(t, "")) or "ikke lenger valgt"})
        for t in skal_kjope:
            if kurs.get(t):
                b = o_ai[t] * v_ai * 0.99
                plan.append({"aksje": mb.AKSJER[t][0], "handling": "KJØP", "antall": b / kurs[t], "kurs": kurs[t],
                             "belop": b, "grunn": kort_grunn(g_ai.get(t, ""))})
        # justeringer av aksjer vi beholder (samme regler som i bytt)
        hold = hold_aksjer(st["ordre"], "ai", st["ai"]["antall"])
        brems = (st["ordre"].get("brems") or {}).get("ai", False)
        for t, n in st["ai"]["antall"].items():
            if t not in o_ai or not kurs.get(t):
                continue
            maal_b = o_ai[t] * v_ai * 0.99
            diff = maal_b - n * kurs[t]
            if (t in hold and diff > 0) or not mb.skal_justeres(diff, maal_b, v_ai * 0.99, brems):
                continue
            h = {"aksje": mb.AKSJER[t][0], "handling": "KJØP" if diff > 0 else "SELG", "type": "juster",
                 "antall": abs(diff) / kurs[t], "kurs": kurs[t], "belop": abs(diff),
                 "grunn": "andelen har blitt for liten" if diff > 0 else "andelen har blitt for stor"}
            plan.append(h)
            ventende.append({"handling": h["handling"], "aksje": h["aksje"], "andel": f"{o_ai[t]:.0%}", "grunn": h["grunn"]})
    kursmaal = []   # analytikernes kursmål for aksjene vi eier + de vi skal kjøpe
    for t in list(st["ai"]["antall"]) + skal_kjope:
        navn = mb.AKSJER[t][0]
        try:
            info = referent.selskapsinfo(t)
        except Exception:
            info = {}
        fra = max(0, i - 251)
        luk = serier[t]["luk"] if t in serier else []
        detaljer[navn] = {"info": info, "marked": mb.AKSJER[t][1], "bransje": mb.AKSJER[t][2],
                          "kjopt": kjopt.get(navn), "datoer": datoer[fra:i + 1],
                          "kurs": [round(x, 2) if x else None for x in luk[fra:i + 1]]}
        km = info.get("kursmaal") or {}
        naa = info.get("kurs_naa") or (luk[i] if len(luk) > i else None)
        rad = {"aksje": navn, "selskap": info.get("navn") or navn, "status": "EIER" if t in st["ai"]["antall"] else "SKAL KJØPE",
               "valuta": info.get("valuta") or ("USD" if mb.AKSJER[t][1] == "USA" else "NOK"), "kurs": naa,
               "snitt": km.get("snitt"), "lav": km.get("lav"), "hoy": km.get("hoy"), "antall": km.get("antall"),
               "anbefaling": km.get("anbefaling")}
        if rad["snitt"] and naa:
            rad["oppside"] = rad["snitt"] / naa - 1
            rad["kjop_under"] = rad["snitt"] / (1 + KJOP_MARGIN)   # vår tommelfingerregel, ikke analytikernes
        kursmaal.append(rad)
    if kursmaal:
        L2 = ["", f"ANALYTIKERNES KURSMÅL (fra Yahoo Finance) – «kjøp under» = minst {KJOP_MARGIN:.0%} oppside til snittet"]
        for r in kursmaal:
            if r.get("snitt") and r.get("kurs"):
                L2.append(f"  {r['aksje']:7} {r['status']:10} kurs {r['kurs']:>9,.1f}  kursmål {r['snitt']:>9,.1f} {r['valuta']}"
                          f" ({r['oppside']:+.0%})  kjøp under ca. {r['kjop_under']:,.1f}  [{ANBEFALING.get(r['anbefaling'], r['anbefaling'] or '–')}]"
                          .replace(",", " "))
            else:
                L2.append(f"  {r['aksje']:7} {r['status']:10} ingen kursmål hos Yahoo")
        tekst = RAPPORT.read_text()
        RAPPORT.write_text(tekst + "\n" + "\n".join(L2))
        print("\n".join(L2))
    side = nettside.lag(beholdning, st["ai"]["kontanter"], maanedens_kostnad(), MAKS_KR_PER_MND,
                        st["ai"]["kostnader"], st["start"], st["siste_mote"], detaljer,
                        ventende, st["ordre"]["besluttet"] if st.get("ordre") else None,
                        kursmaal=kursmaal, kjop_margin=KJOP_MARGIN, plan=plan,
                        marked=marked_naa, sjekk=sjekk_liste, hvorfor=td.hvorfor_tekst(verdi_rader, 7),
                        kalender={navn: td.kalender_tekst(td.aksjedata(t), 45) for t in st["ai"]["antall"]
                                  for navn in [mb.AKSJER[t][0]]},
                        rente=None if not mb.BRUK_RENTEKONTO else {"fond": st["ai"].get("rentefond", 0.0), "renter": st["ai"].get("renter", 0.0),
                               "paa_vei": sum(x["belop"] for x in st["ai"].get("rentefond_ut", [])),
                               "sats": mb.RENTE_PENGEMARKED, "buffer": mb.KONTANT_BUFFER})
    print(f"\nNettside: {side}")

    # --- varsling
    if mote:
        endring = f"{v_ai / mb.STARTKAPITAL - 1:+.1%}"
        feil = [r for r in referat if "HOPPET OVER" in r or "FEILET" in r]
        if feil:
            varsel.send("AI-teamet: problem", feil[0].strip(), viktig=True, ssl_ctx=mb.SSL)
        elif ventende:
            kjop = ", ".join(v["aksje"] for v in ventende if v["handling"] == "KJØP")
            selg = ", ".join(v["aksje"] for v in ventende if v["handling"] == "SELG")
            tittel = "Dagens ordre: " + " · ".join(x for x in [f"KJØP {kjop}" if kjop else "", f"SELG {selg}" if selg else ""] if x)
            navn_t = {mb.AKSJER[t][0]: t for t in mb.AKSJER}
            g = (st.get("ordre") or {}).get("grunner_ai") or {}
            tekst = "\n".join(f"{v['handling']} {v['aksje']}: {v.get('grunn') or g.get(navn_t[v['aksje']], '')[:130]}" for v in ventende)
            tekst += f"\n\nUtføres til åpningskurs i dag. Porteføljen nå: {v_ai:,.0f} kr ({endring})".replace(",", " ")
            varsel.send(tittel, tekst, viktig=True, ssl_ctx=mb.SSL)
        else:
            varsel.send("AI-teamet: ingen endringer i dag",
                        f"Teamet beholder porteføljen. Verdi {v_ai:,.0f} kr ({endring}).".replace(",", " "), ssl_ctx=mb.SSL)


def sjekk():
    """Test av de nye datakildene på ekte data. Endrer ingenting i porteføljen."""
    print("SJEKK – markedsboten:")
    m = td.markedsboten()
    print(m["tekst"] or "  (ingen markedsdata)")
    st = json.loads(TILSTAND.read_text()) if TILSTAND.exists() else {"ai": {"antall": {}}}
    test = list(st["ai"]["antall"]) + ["EQNR.OL", "DNB.OL", "AAPL", "NVDA"]
    print("\nSJEKK – aksjedata (kursmål | graderinger | innside | kalender):")
    for t in test:
        d = td.aksjedata(t)
        print(f"  {mb.AKSJER.get(t, (t,))[0]:7} " + " | ".join(td.aksjedata_tekst(d)) + (f"  innside: {d['innside']['siste']}" if d.get("innside", {}).get("siste") else ""))
    print("\nSJEKK – nyhetsoverskrifter for første aksje:")
    for o in overskrifter(test[0]):
        print("  -", o)
    print("\nSJEKK – notatbok:", json.dumps(td.notatbok(), ensure_ascii=False)[:500])
    print("Ferdig. Ingenting i porteføljen er endret.")


if __name__ == "__main__":
    main()
