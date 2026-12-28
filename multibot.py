#!/usr/bin/env python3
"""
MULTIBOT v1 – aksjefilter + simulering med flere "boter" (KUN SIMULERING, ingen ekte penger).

Slik jobber teamet hver måned (første handelsdag):
  1. FILTERET     plukker ut 30–60 solide aksjer fra Oslo Børs og USA
                  (nok omsetning, ikke penny stocks, ikke de som faller kraftigst på dårlige dager).
                  Filteret bruker bare data som fantes PÅ DEN DAGEN, så testen jukser ikke.
  2. PRISBOTEN    gir hver aksje en score fra −5 til +5 for momentum og trend.
  3. RISIKOBOTEN  gir −5 til +5 for hvor lite aksjen faller på dårlige dager (lite fall = høy score).
  4. ANALYTIKEREN slår sammen scorene: 70 % pris + 30 % risiko → KJØP / HOLD / SELG.
  5. FORVALTEREN  velger de beste, likt fordelt.
  6. RISIKOSJEFEN har faste regler (ikke AI) og kan stoppe kjøp:
       - maks 10 aksjer, maks 10 % per aksje
       - maks 2 aksjer fra samme bransje
       - hvis verdensindeksen er under snittet sitt siste 200 dager: maks 50 % i aksjer
  Hver beslutning logges med begrunnelse i beslutninger.csv.

Sammenlignes med: OSEBX, KLP AksjeGlobal (≈MSCI World i kroner) og den gamle
momentum-strategien (topp 5 Oslo, hver måned).

Kjør:  python3 multibot.py        (eller dobbeltklikk kjor_multibot.command)
Test uten internett:  MULTIBOT_FAKE=1 python3 multibot.py
"""
from __future__ import annotations

import csv
import json
import math
import os
import random
import ssl
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

# ============================================================ INNSTILLINGER
STARTKAPITAL = 300_000.0
MAKS_AKSJER = 10
MAKS_PER_BRANSJE = 2
MAKS_PER_MARKED_I_UNIVERS = 30          # 30 Oslo + 30 USA = maks 60 i filteret
MIN_KURS = {"Oslo": 10.0, "USA": 10.0}  # kr / dollar – fjerner penny stocks
MIN_OMSETNING_NOK = {"Oslo": 20e6, "USA": 500e6}  # snitt per dag siste 60 dager, i kroner
MAKS_NEDSIDE_VOL = 0.35                 # bare FALL-dagene teller (hopp opp straffes ikke)
MAKS_FALL_1AAR = -0.50                  # fjern aksjer som har falt mer enn 50 % fra topp siste år
KJOPSGRENSE = 1.0                       # analytikerens samlede score må være minst +1
VEKT_PRIS, VEKT_RISIKO = 0.7, 0.3
# Handelskostnader (Nordnet "Normal"-prisliste, desember 2026). Endre her hvis dere får bedre pris.
KURTASJE = {"Oslo": (0.00049, 79.0), "USA": (0.0015, 99.0)}   # (prosent, minimum i kr)
VALUTAPASLAG = {"Oslo": 0.0, "USA": 0.0025}   # veksling kr ↔ dollar ved hver handel (anslag)
SPREAD = {"Oslo": 0.0010, "USA": 0.0003}      # halve forskjellen mellom kjøps- og salgskurs (anslag)


# Penger som ikke står i aksjer blir liggende som vanlige kontanter på kontoen (ingen rente).
# Mer penger kan legges inn fra investeringsselskapet hvis strategien trenger det.
# Sett BRUK_RENTEKONTO = True for å la ledige penger stå på en rentekonto i stedet.
BRUK_RENTEKONTO = False

# Rentekonto for penger som ikke står i aksjer – som i familieselskapet: pengene kan tas ut SAMME DAG,
# så teamet alltid kan kjøpe når det vil (f.eks. når børsen har falt mye).
# Styringsrenten er 4,5 % (des. 2026). En bedrifts-rentekonto gir litt mindre; 4,0 % er et anslag – endre når dere vet satsen.
RENTE_PENGEMARKED = 0.040
# Omtrentlig rente på en rentekonto per år (styringsrenten minus ca. 0,5) – brukes bare i testen på gamle kurser.
RENTE_HISTORIKK = {2016: 0.0, 2017: 0.0, 2018: 0.0, 2019: 0.004, 2020: 0.0, 2021: 0.0, 2022: 0.009, 2023: 0.032,
                   2024: 0.040, 2025: 0.038, 2026: 0.037}
KONTANT_BUFFER = 0.02          # så mye av porteføljen som står som vanlige kontanter på aksjekontoen (til kurtasje o.l.)
RENTEFOND_DAGER = 0            # dager før penger fra rentekontoen er tilgjengelige (0 = samme dag; sett 2 for et pengemarkedsfond)


def rente_aar(dato_iso):
    if not BRUK_RENTEKONTO:
        return 0.0
    return RENTE_HISTORIKK.get(int(dato_iso[:4]), RENTE_PENGEMARKED)


# Volatilitetsvekting: aksjer som svinger mye får mindre andel
MAKS_ANDEL, MIN_ANDEL = 0.10, 0.04
MIN_JUSTER = 0.03                       # juster aldri en aksje vi eier for mindre enn 3 % av porteføljen (sparer kurtasje)


def skal_justeres(diff, maal_belop, total, brems=False):
    """Er forskjellen mellom ønsket og nåværende beløp stor nok til å handle?
    Når bremsen er på (maks 50 % i aksjer), selges det uansett beløp, så risikoen faktisk går ned."""
    minst = 0.25 * maal_belop
    if not (brems and diff < 0):
        minst = max(minst, MIN_JUSTER * total)
    return abs(diff) > minst



def vol_vekter(valgt, univers, maks=MAKS_ANDEL):
    """{ticker: maks andel}. En aksje som svinger dobbelt så mye som snittet i filteret får halv andel (men minst 4 %)."""
    vols = sorted(u["vol"] for u in univers.values() if u.get("vol"))
    if not vols:
        return {t: maks for t in valgt}
    median = vols[len(vols) // 2]
    ut = {}
    for t in valgt:
        v = (univers.get(t) or {}).get("vol") or median
        ut[t] = max(MIN_ANDEL, min(maks, maks * median / v))
    return ut


def handelskostnad(marked, belop):
    """Hva én handel koster totalt i kroner: kurtasje + valuta + spread."""
    pst, minimum = KURTASJE[marked]
    b = abs(belop)
    return max(minimum, b * pst) + b * (VALUTAPASLAG[marked] + SPREAD[marked])
DATA_PERIODE = "5y"
FAKE = os.environ.get("MULTIBOT_FAKE") == "1"

MAPPE = Path(__file__).resolve().parent
CACHE = MAPPE / "cache"

# ============================================================ AKSJELISTE
# (ticker, bransje). Bransjene brukes av risikosjefen (maks 2 per bransje).
OSLO = {
    "EQNR": "Energi", "DNB": "Bank og finans", "NHY": "Materialer", "TEL": "Telekom",
    "ORK": "Forbruk", "MOWI": "Sjømat", "YAR": "Materialer", "AKRBP": "Energi",
    "SALM": "Sjømat", "GJF": "Forsikring", "KOG": "Industri", "SUBC": "Energi",
    "STB": "Forsikring", "TOM": "Industri", "FRO": "Shipping", "AKER": "Investering",
    "NOD": "Teknologi", "TGS": "Energi", "BAKKA": "Sjømat", "LSG": "Sjømat",
    "AUSS": "Sjømat", "BWLPG": "Shipping", "VAR": "Energi", "AFG": "Industri",
    "MPCC": "Shipping", "HAFNI": "Shipping", "WAWI": "Shipping", "FLNG": "Shipping",
    "BORR": "Energi", "ODL": "Energi", "VEI": "Industri", "ATEA": "Teknologi",
    "ENTRA": "Eiendom", "EPR": "Forbruk", "KIT": "Forbruk", "NONG": "Bank og finans",
    "MING": "Bank og finans", "SRBNK": "Bank og finans", "SPOL": "Bank og finans",
    "PROT": "Forsikring", "ELK": "Materialer", "SCATC": "Fornybar", "NEL": "Fornybar",
    "RECSI": "Fornybar", "AKSO": "Energi", "DOFG": "Energi", "HAUTO": "Shipping",
    "WWI": "Shipping", "PHO": "Helse", "CRAYN": "Teknologi", "AUTO": "Teknologi",
    "OET": "Shipping", "BWO": "Energi", "HEX": "Fornybar", "TECH": "Teknologi",
    "KAHOT": "Teknologi", "AKAST": "Industri", "GSF": "Sjømat", "SCHB": "Media",
    "VOW": "Industri", "BRG": "Industri", "PEXIP": "Teknologi", "NORBT": "Teknologi",
    "ARCH": "Shipping", "OKEA": "Energi", "ABG": "Bank og finans", "EWIND": "Fornybar",
}
USA = {
    "AAPL": "Teknologi", "MSFT": "Teknologi", "NVDA": "Teknologi", "AVGO": "Teknologi",
    "ADBE": "Teknologi", "CRM": "Teknologi", "ORCL": "Teknologi", "AMD": "Teknologi",
    "INTC": "Teknologi", "QCOM": "Teknologi", "TXN": "Teknologi", "IBM": "Teknologi",
    "CSCO": "Teknologi", "GOOGL": "Media", "META": "Media", "NFLX": "Media", "DIS": "Media",
    "AMZN": "Forbruk", "TSLA": "Forbruk", "HD": "Forbruk", "MCD": "Forbruk", "NKE": "Forbruk",
    "SBUX": "Forbruk", "LOW": "Forbruk", "TGT": "Forbruk",
    "PG": "Dagligvarer", "KO": "Dagligvarer", "PEP": "Dagligvarer", "COST": "Dagligvarer",
    "WMT": "Dagligvarer", "BRK-B": "Investering", "JPM": "Bank og finans",
    "V": "Betaling", "MA": "Betaling", "AXP": "Betaling", "BAC": "Bank og finans",
    "WFC": "Bank og finans", "GS": "Bank og finans", "MS": "Bank og finans", "C": "Bank og finans",
    "SPGI": "Bank og finans", "BLK": "Bank og finans",
    "UNH": "Helse", "LLY": "Helse", "JNJ": "Helse", "PFE": "Helse", "MRK": "Helse",
    "ABBV": "Helse", "TMO": "Helse", "ABT": "Helse", "DHR": "Helse", "BMY": "Helse", "AMGN": "Helse",
    "XOM": "Energi", "CVX": "Energi",
    "CAT": "Industri", "DE": "Industri", "HON": "Industri", "GE": "Industri", "UPS": "Industri",
    "UNP": "Industri", "LMT": "Industri", "RTX": "Industri", "BA": "Industri", "MMM": "Industri",
    "LIN": "Materialer", "NEE": "Kraft", "DUK": "Kraft", "SO": "Kraft",
    "AMT": "Eiendom", "PLD": "Eiendom",
}
# Ikke ASK-godkjent (hjemsted utenfor EØS). Alle USA-aksjer er heller ikke ASK-godkjente.
IKKE_ASK = {"OET", "HAFNI", "BORR", "FLNG", "BWLPG", "BWO", "ODL", "ARCH"}

AKSJER = {}  # yahoo-ticker -> (navn, marked, bransje)
for t, b in OSLO.items():
    AKSJER[t + ".OL"] = (t, "Oslo", b)
for t, b in USA.items():
    AKSJER[t] = (t, "USA", b)

INDEKS_OSLO = ["OSEBX.OL", "^OSEAX", "OBXEDNB.OL"]
INDEKS_VERDEN = ["URTH", "ACWI"]   # MSCI World i dollar ≈ KLP AksjeGlobal når regnet om til kroner
VALUTA = "NOK=X"                   # kroner per dollar
EUR_VALUTA = "EURNOK=X"            # kroner per euro

# Ekstra indekser å sammenligne med (alt regnes om til kroner, som om du kjøpte et indeksfond i NOK)
# nøkkel: (visningsnavn, yahoo-tickere å prøve i rekkefølge, valuta)
EKSTRA_INDEKSER = {
    "sp500":  ("S&P 500 (USA)", ["^GSPC", "SPY"], "USD"),
    "nasdaq": ("Nasdaq 100 (USA-teknologi)", ["^NDX", "QQQ"], "USD"),
    "acwi":   ("MSCI ACWI (hele verden)", ["ACWI"], "USD"),
    "europa": ("STOXX Europe 600", ["^STOXX", "EXSA.DE"], "EUR"),
}


def ekstra_indekser(datoer):
    """{nøkkel: liste med verdi i kroner per dato i datoer} for indeksene i EKSTRA_INDEKSER.
    En indeks som ikke kan hentes blir bare hoppet over (resten av roboten går som vanlig)."""
    usd = hent(VALUTA) or {}
    eur = hent(EUR_VALUTA) or {}
    ut = {}
    for nokkel, (_, tickere, valuta) in EKSTRA_INDEKSER.items():
        try:
            _, data = hent_forste(tickere)
            if not data:
                continue
            fx = usd if valuta == "USD" else eur
            serie, siste, siste_fx = [], None, None
            for d in datoer:
                if d in fx:
                    siste_fx = fx[d][1]
                if d in data:
                    siste = data[d][0]
                serie.append(siste * siste_fx if (siste and siste_fx) else None)
            if any(serie):
                ut[nokkel] = serie
        except Exception:
            continue
    return ut


# ============================================================ DATA
def _ssl():
    for mod in ("certifi", "pip._vendor.certifi"):
        try:
            m = __import__(mod, fromlist=["where"])
            return ssl.create_default_context(cafile=m.where())
        except Exception:
            pass
    if os.path.exists("/etc/ssl/cert.pem"):
        return ssl.create_default_context(cafile="/etc/ssl/cert.pem")
    return ssl.create_default_context()


SSL = _ssl()


def hent(ticker, periode=None):
    """{dato: (justert kurs, sluttkurs, omsetning i lokal valuta)} – lagres i cache/ for i dag."""
    periode = periode or DATA_PERIODE
    if FAKE:
        return _fake(ticker, 3000 if periode == "10y" else 1300)
    CACHE.mkdir(exist_ok=True)
    del_av_dag = "morgen" if datetime.now().hour < 12 else "kveld"   # kveldskjøringen trenger dagens kurser
    fil = CACHE / f"{ticker.replace('^', '_').replace('=', '_')}_{date.today().isoformat()}_{del_av_dag}{'' if periode == DATA_PERIODE else '_' + periode}.json"
    if fil.exists():
        return {k: tuple(v) for k, v in json.loads(fil.read_text()).items()}
    for forsok in range(3):
        for host in ("query1", "query2"):
            try:
                url = f"https://{host}.finance.yahoo.com/v8/finance/chart/{ticker}?range={periode}&interval=1d"
                with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=20, context=SSL) as r:
                    res = json.loads(r.read().decode())["chart"]["result"][0]
                q = res["indicators"]["quote"][0]
                adj = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose") or q["close"]
                ut, forrige = {}, None
                apn = q.get("open") or [None] * len(q["close"])
                for ts, a, c, v, o in zip(res["timestamp"], adj, q["close"], q["volume"], apn):
                    if not (a and c and a > 0):
                        continue
                    d = datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat()
                    # åpningskurs justert for utbytte/splitt på samme måte som sluttkursen
                    o_just = float(o) * float(a) / float(c) if o else float(a)
                    ut[d] = (float(a), float(c), float(c) * float(v or 0), o_just)
                # fjern åpenbare feilkurser (hopp > 60 % som går rett tilbake)
                ds = sorted(ut)
                for i in range(1, len(ds) - 1):
                    p0, p1, p2 = ut[ds[i - 1]][0], ut[ds[i]][0], ut[ds[i + 1]][0]
                    if (p1 / p0 > 1.6 and p2 / p1 < 0.625) or (p1 / p0 < 0.625 and p2 / p1 > 1.6):
                        ut[ds[i]] = (p0,) + ut[ds[i]][1:]
                if len(ut) > 30:
                    fil.write_text(json.dumps(ut))
                    time.sleep(0.3)
                    return ut
            except Exception:
                continue
        time.sleep(2 + 3 * forsok)
    return None


def _fake(ticker, dager=1300):
    """Tilfeldige, men realistiske kurser – bare for å teste at koden virker."""
    rnd = random.Random(ticker)
    d0 = date(2025, 7, 4).toordinal() - dager
    p, ut = rnd.uniform(5, 400), {}
    drift, vol = rnd.uniform(-0.0003, 0.0009), rnd.uniform(0.008, 0.035)
    if ticker == VALUTA:
        p, drift, vol = 9.0, 0.0001, 0.005
    for i in range(dager):
        dd = date.fromordinal(d0 + i)
        if dd.weekday() >= 5:
            continue
        p *= math.exp(drift + vol * rnd.gauss(0, 1))
        ut[dd.isoformat()] = (p, p, p * rnd.uniform(1e5, 5e7), p * (1 + vol * 0.3 * rnd.gauss(0, 1)))
    return ut


def hent_forste(liste, periode=None):
    for t in liste:
        d = hent(t, periode)
        if d:
            return t, d
    return None, None


# ============================================================ HJELPERE
def snitt(xs):
    return sum(xs) / len(xs) if xs else 0.0


def volatilitet(kurser):
    r = [math.log(kurser[i] / kurser[i - 1]) for i in range(1, len(kurser))]
    if len(r) < 2:
        return 9.9
    m = snitt(r)
    return math.sqrt(sum((x - m) ** 2 for x in r) / (len(r) - 1)) * math.sqrt(252)


def nedside_vol(kurser):
    """Som volatilitet, men bare dager aksjen FALT teller. Store hopp opp straffes ikke."""
    r = [math.log(kurser[i] / kurser[i - 1]) for i in range(1, len(kurser))]
    if len(r) < 2:
        return 9.9
    return math.sqrt(sum(min(x, 0.0) ** 2 for x in r) / len(r)) * math.sqrt(252)


def storste_fall(kurser):
    topp, verst = kurser[0], 0.0
    for p in kurser:
        topp = max(topp, p)
        verst = min(verst, p / topp - 1)
    return verst


def rang_score(verdier, hoy_er_bra=True):
    """Gjør tall om til score −5 … +5 etter rangering."""
    if not verdier:
        return {}
    sortert = sorted(verdier, key=lambda t: verdier[t], reverse=not hoy_er_bra)
    n = len(sortert)
    return {t: (-5 + 10 * i / (n - 1)) if n > 1 else 0.0 for i, t in enumerate(sortert)}


# ============================================================ BOTENE
def filteret(t_idx, serier, kurs_nok, oms_nok):
    """Velger aksjer med data som fantes på dag t_idx. Returnerer (univers, fjernet-med-grunn)."""
    kandidater, fjernet = {"Oslo": [], "USA": []}, {}
    for t, (navn, marked, bransje) in AKSJER.items():
        if t not in serier:
            continue
        p = kurs_nok[t][: t_idx + 1]
        gyldig = [x for x in p[-252:] if x]
        if len(gyldig) < 240 or not p[-1]:
            fjernet[t] = "for kort historikk"
            continue
        lokal = serier[t]["luk"][t_idx]
        if not lokal or lokal < MIN_KURS[marked]:
            fjernet[t] = f"penny stock (kurs {lokal or 0:.1f})"
            continue
        o = snitt([x for x in oms_nok[t][max(0, t_idx - 59): t_idx + 1] if x])
        if o < MIN_OMSETNING_NOK[marked]:
            fjernet[t] = f"for lite omsetning ({o / 1e6:.0f} mill. kr/dag)"
            continue
        v = nedside_vol(gyldig)
        if v > MAKS_NEDSIDE_VOL:
            fjernet[t] = f"faller for kraftig på dårlige dager (nedside-svingning {v:.0%})"
            continue
        f = storste_fall(gyldig)
        if f < MAKS_FALL_1AAR:
            fjernet[t] = f"har falt for mye ({f:.0%} fra topp)"
            continue
        kandidater[marked].append((o, t, v))
    univers = {}
    for marked, liste in kandidater.items():
        liste.sort(reverse=True)  # mest omsatte først = de største og mest solide
        for o, t, v in liste[:MAKS_PER_MARKED_I_UNIVERS]:
            univers[t] = {"omsetning": o, "vol": v}
        for o, t, v in liste[MAKS_PER_MARKED_I_UNIVERS:]:
            fjernet[t] = "utenfor de 30 mest omsatte i sitt marked"
    return univers, fjernet


def prisboten(t_idx, univers, kurs_nok):
    """Momentum 12–1 mnd + trend (over snittet siste 200 dager)."""
    mom, trend = {}, {}
    for t in univers:
        p = kurs_nok[t]
        if t_idx < 252 or not p[t_idx - 252] or not p[t_idx - 21]:
            continue
        mom[t] = p[t_idx - 21] / p[t_idx - 252] - 1
        siste = [x for x in p[t_idx - 199: t_idx + 1] if x]
        trend[t] = p[t_idx] > snitt(siste)
    score = rang_score(mom)
    return {t: max(-5, min(5, score[t] + (1 if trend[t] else -1))) for t in score}, mom, trend


def risikoboten(univers):
    return rang_score({t: univers[t]["vol"] for t in univers}, hoy_er_bra=False)


def analytikeren(pris, risiko, mom):
    ut = {}
    for t in pris:
        s = VEKT_PRIS * pris[t] + VEKT_RISIKO * risiko.get(t, 0)
        anb = "KJØP" if s >= KJOPSGRENSE and mom[t] > 0 else ("SELG" if s < 0 or mom[t] <= 0 else "HOLD")
        ut[t] = (s, anb)
    return ut


def forvalter_og_risikosjef(analyse, holder_naa, verden_over_snitt):
    """Velger aksjer. Risikosjefen har faste regler og logger hvorfor han stopper noe."""
    valgt, per_bransje, stoppet = [], {}, []
    # aksjer vi allerede eier og som fortsatt er KJØP/HOLD får beholde plassen (færre handler)
    rekkefolge = sorted(analyse, key=lambda t: (-(t in holder_naa and analyse[t][1] != "SELG"), -analyse[t][0]))
    for t in rekkefolge:
        s, anb = analyse[t]
        if anb == "SELG" or (anb == "HOLD" and t not in holder_naa):
            continue
        if len(valgt) >= MAKS_AKSJER:
            break
        b = AKSJER[t][2]
        if per_bransje.get(b, 0) >= MAKS_PER_BRANSJE:
            stoppet.append((t, f"risikosjef: allerede {MAKS_PER_BRANSJE} aksjer i {b}"))
            continue
        valgt.append(t)
        per_bransje[b] = per_bransje.get(b, 0) + 1
    andel_aksjer = 1.0 if verden_over_snitt else 0.5
    return valgt, andel_aksjer, stoppet


# ============================================================ SIMULERING
class Portefolje:
    def __init__(self, navn):
        self.navn, self.kontanter, self.antall = navn, STARTKAPITAL, {}
        self.verdier, self.kostnader, self.handler = [], 0.0, 0

    def verdi(self, i, kurs):
        return self.kontanter + sum(n * (kurs[t][i] or 0) for t, n in self.antall.items())

    def handle(self, t, belop_endring, pris):
        kost = handelskostnad(AKSJER[t][1], belop_endring)
        self.antall[t] = self.antall.get(t, 0) + belop_endring / pris
        self.kontanter -= belop_endring + kost
        self.kostnader += kost
        self.handler += 1
        if abs(self.antall[t] * pris) < 1:
            del self.antall[t]

    def bytt_til(self, i, maal, kurs, logg, dato, grunner):
        """maal = {ticker: andel av porteføljen}"""
        total = self.verdi(i, kurs) * 0.99  # 1 % buffer til kurtasje
        for t in list(self.antall):
            if t not in maal:
                logg.append([dato, self.navn, AKSJER[t][0], "SELG", "", grunner.get(t, "falt ut av utvalget")])
                self.handle(t, -self.antall[t] * kurs[t][i], kurs[t][i])
        for t, andel in maal.items():
            naa = self.antall.get(t, 0) * kurs[t][i]
            diff = total * andel - naa
            if t not in self.antall:
                logg.append([dato, self.navn, AKSJER[t][0], "KJØP", f"{andel:.0%}", grunner.get(t, "")])
                self.handle(t, diff, kurs[t][i])
            elif abs(diff) > 0.25 * total * andel:  # juster bare hvis det har skjedd mye
                self.handle(t, diff, kurs[t][i])


def maks_fall(verdier):
    return storste_fall(verdier) if verdier else 0.0


def last_data(periode=None):
    """Henter alt og legger det på felles Oslo-kalender. Brukes også av ai_team.py (og backtest.py med periode="10y")."""
    print("Henter kurser (første gang i dag tar det et par minutter) …")
    _, usd = hent_forste([VALUTA], periode)
    if not usd:
        sys.exit("Fikk ikke hentet dollarkurs. Sjekk internett og prøv igjen.")
    serier = {}
    for n, t in enumerate(AKSJER, 1):
        d = hent(t, periode)
        if d:
            serier[t] = d
        print(f"\r  {n}/{len(AKSJER)} aksjer", end="", flush=True)
    print()
    oslo_t, oslo_idx = hent_forste(INDEKS_OSLO, periode)
    verden_t, verden_idx = hent_forste(INDEKS_VERDEN, periode)
    if not oslo_idx or not verden_idx:
        sys.exit("Fikk ikke hentet indeksene. Prøv igjen litt senere.")

    # Felles kalender: alle dager Oslo Børs har vært åpen
    datoer = sorted(oslo_idx)
    def kolonne(data, felt, valuta=False):
        ut, siste = [], None
        siste_usd = None
        for d in datoer:
            if d in usd:
                siste_usd = usd[d][1]
            if d in data:
                rad = data[d]
                siste = rad[felt] if len(rad) > felt else rad[0]
            ut.append(siste * siste_usd if (siste and valuta and siste_usd) else (siste if not valuta else None))
        return ut

    kurs_nok, oms_nok, apning_nok = {}, {}, {}
    for t, d in serier.items():
        is_usa = AKSJER[t][1] == "USA"
        kurs_nok[t] = kolonne(d, 0, is_usa)
        oms_nok[t] = kolonne(d, 2, is_usa)
        apning_nok[t] = kolonne(d, 3, is_usa)
        serier[t] = {"luk": kolonne(d, 1, False)}
    osebx = kolonne(oslo_idx, 0)
    verden_nok = kolonne(verden_idx, 0, True)
    verden_usd = kolonne(verden_idx, 0)
    return datoer, serier, kurs_nok, oms_nok, osebx, verden_nok, verden_usd, apning_nok


def main():
    start = time.time()
    datoer, serier, kurs_nok, oms_nok, osebx, verden_nok, verden_usd, apning_nok = last_data()

    # Simuleringen starter når vi har 1 år med historikk
    start_i = next(i for i, d in enumerate(datoer) if i >= 260 and osebx[i] and verden_nok[i])
    multibot = Portefolje("Multibot")
    gammel = Portefolje("Gammel momentum (topp 5 Oslo)")
    beslutninger, univers_str = [], []
    forrige_mnd, siste_analyse, siste_univers, siste_fjernet, siste_mom = None, {}, {}, {}, {}
    siste_stoppet, siste_andel = [], 1.0

    for i in range(start_i, len(datoer)):
        dato = datoer[i]
        if dato[:7] != forrige_mnd:  # første handelsdag i ny måned = byttedag
            forrige_mnd = dato[:7]
            # Realistisk: teamet bestemmer om morgenen ut fra gårsdagens sluttkurser (j),
            # og handler til åpningskursen i dag (i).
            j = i - 1
            univers, fjernet = filteret(j, serier, kurs_nok, oms_nok)
            univers_str.append(len(univers))
            pris, mom, trend = prisboten(j, univers, kurs_nok)
            risiko = risikoboten({t: univers[t] for t in pris})
            analyse = analytikeren(pris, risiko, mom)
            vu = [x for x in verden_usd[j - 199: j + 1] if x]
            verden_over = verden_usd[j] > snitt(vu)
            valgt, andel, stoppet = forvalter_og_risikosjef(analyse, set(multibot.antall), verden_over)
            grunner = {}
            for t in valgt:
                grunner[t] = (f"score {analyse[t][0]:+.1f} (pris {pris[t]:+.1f}, risiko {risiko[t]:+.1f}), "
                              f"opp {mom[t]:+.0%} siste år, {'over' if trend[t] else 'under'} 200-dagers snitt")
            for t in multibot.antall:
                if t not in valgt:
                    if t not in univers:
                        grunner[t] = "fjernet av filteret: " + fjernet.get(t, "ukjent")
                    elif t in analyse:
                        grunner[t] = f"analytiker sier {analyse[t][1]} (score {analyse[t][0]:+.1f})"
            for t, g in stoppet:
                beslutninger.append([dato, "Multibot", AKSJER[t][0], "STOPPET", "", g])
            if not verden_over:
                beslutninger.append([dato, "Multibot", "-", "RISIKOSJEF", "50%",
                                     "verdensindeksen er under 200-dagers snitt → maks 50 % i aksjer"])
            vekt = min(0.10, andel / max(len(valgt), 1)) if valgt else 0
            multibot.bytt_til(i, {t: vekt for t in valgt}, apning_nok, beslutninger, dato, grunner)

            # gammel strategi: topp 5 momentum, bare Oslo, ASK, omsetning ≥ 5 mill.
            g_mom = {}
            for t in AKSJER:
                if AKSJER[t][1] != "Oslo" or AKSJER[t][0] in IKKE_ASK or t not in kurs_nok:
                    continue
                p = kurs_nok[t]
                o = snitt([x for x in oms_nok[t][j - 59: j + 1] if x])
                if p[j - 252] and p[j - 21] and o >= 5e6:
                    g_mom[t] = p[j - 21] / p[j - 252] - 1
            topp = [t for t in sorted(g_mom, key=g_mom.get, reverse=True)[:5] if g_mom[t] > 0]
            gammel.bytt_til(i, {t: 0.2 for t in topp}, apning_nok, [], dato, {})
            siste_analyse, siste_univers, siste_fjernet, siste_mom = analyse, univers, fjernet, mom
            siste_stoppet, siste_andel, siste_valgt = stoppet, andel, valgt
        multibot.verdier.append(multibot.verdi(i, kurs_nok))
        gammel.verdier.append(gammel.verdi(i, kurs_nok))

    # ---------------------------------------------------------- resultater
    n = len(datoer) - start_i
    aar = n / 252
    def stat(navn, verdier):
        tot = verdier[-1] / verdier[0] - 1
        pr_aar = (verdier[-1] / verdier[0]) ** (1 / aar) - 1
        return navn, verdier[-1], tot, pr_aar, maks_fall(verdier)

    osebx_v = [STARTKAPITAL * osebx[i] / osebx[start_i] for i in range(start_i, len(datoer))]
    klp_v = [STARTKAPITAL * verden_nok[i] / verden_nok[start_i] for i in range(start_i, len(datoer))]
    mb_v = [STARTKAPITAL] + multibot.verdier[1:]
    rader = [stat("Multibot (ny)", multibot.verdier), stat("Gammel momentum topp 5", gammel.verdier),
             stat("OSEBX (indeksfond)", osebx_v), stat("KLP AksjeGlobal (≈MSCI World)", klp_v)]

    with open(MAPPE / "verdi.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["dato", "multibot", "gammel_momentum", "osebx", "klp"])
        for k, i in enumerate(range(start_i, len(datoer))):
            w.writerow([datoer[i], round(multibot.verdier[k]), round(gammel.verdier[k]), round(osebx_v[k]), round(klp_v[k])])
    with open(MAPPE / "beslutninger.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["dato", "portefolje", "aksje", "handling", "andel", "begrunnelse"])
        w.writerows(beslutninger)

    L = []
    L.append("MULTIBOT v1 – SIMULERING (ingen ekte penger)")
    L.append(f"Laget {datetime.now():%d.%m.%Y %H:%M}. Testperiode {datoer[start_i]} → {datoer[-1]} ({aar:.1f} år), "
             f"start {STARTKAPITAL:,.0f} kr.".replace(",", " "))
    L.append("")
    L.append(f"{'Strategi':34}{'Verdi nå':>14}{'Totalt':>10}{'Per år':>10}{'Verste fall':>13}")
    for navn, v, tot, pa, mf in sorted(rader, key=lambda r: -r[1]):
        L.append(f"{navn:34}{v:>13,.0f} {tot:>+9.1%}{pa:>+10.1%}{mf:>+13.1%}".replace(",", " "))
    L.append("")
    L.append(f"Multibot: {multibot.handler} handler, kurtasje, valuta og spread totalt {multibot.kostnader:,.0f} kr. "
             f"Snitt {snitt(univers_str):.0f} aksjer i filteret.".replace(",", " "))
    L.append("")
    L.append(f"FILTERET I DAG: {len(siste_univers)} aksjer kom gjennom "
             f"({sum(1 for t in siste_univers if AKSJER[t][1] == 'Oslo')} Oslo, "
             f"{sum(1 for t in siste_univers if AKSJER[t][1] == 'USA')} USA)")
    grunn_telling = {}
    for g in siste_fjernet.values():
        k = g.split(" (")[0]
        grunn_telling[k] = grunn_telling.get(k, 0) + 1
    for k, c in sorted(grunn_telling.items(), key=lambda x: -x[1]):
        L.append(f"  fjernet {c:3} fordi: {k}")
    L.append("")
    L.append(f"HVA MULTIBOTEN VILLE EID NÅ ({siste_andel:.0%} i aksjer, resten kontanter):")
    for t in siste_valgt:
        s, a = siste_analyse[t]
        ask = "ASK" if AKSJER[t][1] == "Oslo" and AKSJER[t][0] not in IKKE_ASK else "ikke ASK"
        L.append(f"  {AKSJER[t][0]:7} {AKSJER[t][1]:5} {AKSJER[t][2]:16} score {s:+.1f}  "
                 f"opp {siste_mom[t]:+.0%} siste år  ({ask})")
    for t, g in siste_stoppet[:5]:
        L.append(f"  (stoppet {AKSJER[t][0]}: {g})")
    L.append("")
    L.append("Viktig å vite:")
    L.append("  - Dette er en test på gamle kurser. At noe gikk bra før, betyr ikke at det går bra videre.")
    L.append("  - Aksjelista er laget i dag, så selskaper som gikk konkurs før er ikke med.")
    L.append("    Det gjør testen litt for snill.")
    L.append("  - USA-aksjer kan ikke ligge på ASK. De må ligge på en vanlig aksjekonto.")
    L.append(f"  (kjøretid {time.time() - start:.0f} sek{', FALSKE TESTDATA' if FAKE else ''})")
    tekst = "\n".join(L)
    (MAPPE / "resultat.txt").write_text(tekst)
    print("\n" + tekst)


if __name__ == "__main__":
    main()
