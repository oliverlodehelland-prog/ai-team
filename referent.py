"""REFERENTEN: skriver en lettlest «sak» for hver aksje teamet kjøper eller selger.

Fakta hentes av kode (kursutvikling, selskapsinfo og kalender fra Yahoo, nyhetsoverskrifter).
AI-en (billig modell) skriver bare om fakta den har fått, og finner ikke på datoer eller tall.
"""
from __future__ import annotations

import http.cookiejar
import json
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

import multibot as mb

_opener, _crumb = None, None
HODE = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 Chrome/120 Safari/537.36"}


def _yahoo():
    """Yahoo krever en informasjonskapsel + «crumb» for selskapsinfo, og blokkerer vanlige Python-kall.
    curl_cffi later som den er Chrome, og slipper gjennom (finnes i fondappens .venv)."""
    global _opener, _crumb
    if _opener is not None:
        return _opener, _crumb
    try:
        from curl_cffi import requests as creq
        s = creq.Session(impersonate="chrome")
        s.get("https://fc.yahoo.com", timeout=15)
        c = s.get("https://query1.finance.yahoo.com/v1/test/getcrumb", timeout=15)
        if c.status_code == 200 and c.text and len(c.text) < 30:
            _opener, _crumb = ("curl", s), c.text.strip()
            return _opener, _crumb
    except Exception:
        pass
    # reserve: vanlig Python (blir ofte stoppet av Yahoo med «Too Many Requests»)
    op = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
    try:
        op.open(Request("https://fc.yahoo.com", headers=HODE), timeout=15)
    except Exception:
        pass
    try:
        _crumb = op.open(Request("https://query1.finance.yahoo.com/v1/test/getcrumb", headers=HODE),
                         timeout=15).read().decode().strip()
    except Exception:
        _crumb = None
    _opener = ("urllib", op)
    return _opener, _crumb


def _hent_json(url):
    (typ, op), _ = _yahoo()
    if typ == "curl":
        r = op.get(url, timeout=15)
        r.raise_for_status()
        return r.json()
    return json.loads(op.open(Request(url, headers=HODE), timeout=15).read().decode())


def _dato(x):
    try:
        v = x.get("raw") if isinstance(x, dict) else x
        return datetime.fromtimestamp(int(v), tz=timezone.utc).date().isoformat()
    except Exception:
        return None


def selskapsinfo(ticker):
    """Navn, kort beskrivelse, neste rapport og utbyttedatoer. Tom dict hvis Yahoo ikke svarer."""
    if mb.FAKE:
        return {"navn": ticker + " ASA", "om": "Falskt testselskap.", "full_om": "Et falskt testselskap som lager ting.",
                "rapport": "2027-02-10", "utbytte_ex": None, "valuta": "NOK", "kurs_naa": 100, "ansatte": 1200,
                "kursmaal": {"snitt": 115, "hoy": 140, "lav": 90, "antall": 9, "anbefaling": "buy"},
                "anbefalinger": {"strongBuy": 3, "buy": 4, "hold": 2, "sell": 0, "strongSell": 0},
                "eiere": [{"navn": "Folketrygdfondet", "andel": 0.08}, {"navn": "Vanguard", "andel": 0.03}],
                "innsidere_andel": 0.12, "institusjoner_andel": 0.45, "markedsverdi": 5e10}
    opener, crumb = _yahoo()
    if not opener or not crumb:
        return {}
    url = (f"https://query2.finance.yahoo.com/v10/finance/quoteSummary/{ticker}"
           f"?modules=price,assetProfile,calendarEvents,financialData,majorHoldersBreakdown,institutionOwnership,recommendationTrend&crumb={crumb}")
    try:
        r = _hent_json(url)
        res = r["quoteSummary"]["result"][0]
    except Exception:
        return {}
    pris = res.get("price", {})
    prof = res.get("assetProfile", {})
    kal = res.get("calendarEvents", {})
    rapporter = [d for d in (_dato(x) for x in kal.get("earnings", {}).get("earningsDate", [])) if d]
    om = (prof.get("longBusinessSummary") or "")
    def raw(d, k):
        v = (d or {}).get(k)
        return v.get("raw") if isinstance(v, dict) else v
    fin = res.get("financialData", {})
    mh = res.get("majorHoldersBreakdown", {})
    eiere = [{"navn": x.get("organization"), "andel": raw(x, "pctHeld")}
             for x in (res.get("institutionOwnership", {}).get("ownershipList") or [])[:8] if x.get("organization")]
    trend = (res.get("recommendationTrend", {}).get("trend") or [{}])[0]
    return {
        "full_om": om[:1500],
        "valuta": pris.get("currency"),
        "markedsverdi": raw(pris, "marketCap"),
        "kurs_naa": raw(fin, "currentPrice") or raw(pris, "regularMarketPrice"),
        "kursmaal": {"snitt": raw(fin, "targetMeanPrice"), "hoy": raw(fin, "targetHighPrice"),
                     "lav": raw(fin, "targetLowPrice"), "antall": raw(fin, "numberOfAnalystOpinions"),
                     "anbefaling": fin.get("recommendationKey")},
        "anbefalinger": {k: trend.get(k) for k in ("strongBuy", "buy", "hold", "sell", "strongSell")},
        "eiere": eiere,
        "innsidere_andel": raw(mh, "insidersPercentHeld"),
        "institusjoner_andel": raw(mh, "institutionsPercentHeld"),
        "navn": pris.get("longName") or pris.get("shortName") or ticker,
        "om": om[:600],
        "hjemmeside": prof.get("website"),
        "ansatte": prof.get("fullTimeEmployees"),
        "rapport": rapporter[0] if rapporter else None,
        "utbytte_ex": _dato(kal.get("exDividendDate")),
        "utbytte_dato": _dato(kal.get("dividendDate")),
    }


def kursfakta(t, i, kurs_nok, datoer):
    p = kurs_nok[t]
    def endring(dager):
        a = p[i - dager] if i - dager >= 0 else None
        return (p[i] / a - 1) if a and p[i] else None
    siste_aar = [x for x in p[max(0, i - 251): i + 1] if x]
    topp = max(siste_aar) if siste_aar else None
    # største dagsbevegelser siste 10 dager
    dager = []
    for k in range(max(1, i - 9), i + 1):
        if p[k] and p[k - 1]:
            dager.append((p[k] / p[k - 1] - 1, datoer[k]))
    store = [f"{d}: {x:+.1%}" for x, d in sorted(dager, key=lambda z: -abs(z[0]))[:2] if abs(x) >= 0.02]
    return {"uke": endring(5), "maaned": endring(21), "tre_mnd": endring(63), "aar": endring(252),
            "fra_topp": (p[i] / topp - 1) if topp and p[i] else None, "store_dager": store}


SYSTEM_REFERENT = (
    "Du er REFERENTEN i et lite AI-aksjeteam som paper-trader med lekepenger. Du skriver en kort, lettlest sak "
    "på norsk for en 18-åring og faren hans, om hvorfor teamet kjøpte eller solgte en aksje. "
    "Bruk BARE fakta du får. Ikke finn på tall, datoer, nyheter eller kursmål. Mangler noe, si det heller. "
    "Skriv enkelt, uten fagsjargong (forklar ord som momentum med vanlige ord). Hold det kort: maks 25 ord per punkt. "
    "Bruk bare vanlige anførselstegn inni tekst hvis du escaper dem, så JSON-en er gyldig. "
    'Svar KUN med JSON: {"TICKER": {"kort": "1-2 setninger: hva teamet gjorde og hovedgrunnen", '
    '"om": "1-2 setninger om hva selskapet driver med", '
    '"skjedd": ["2-4 punkter om hva som har skjedd med aksjen og selskapet nylig"], '
    '"diskusjon": [{"bot": "Prisboten"|"Risikoboten"|"Nyhetsboten"|"Analytikeren"|"Forvalteren", '
    '"sier": "1-2 setninger i jeg-form om hva denne boten mener, basert på dens tall"}], '
    '"hvorfor": ["2-3 grunner til at dette kan være et godt kjøp (eller grunner til salget)"], '
    '"risiko": ["1-3 ting som kan gå galt"], '
    '"kommende": ["kjente kommende hendelser med dato hvis du har fått den, ellers hva man bør følge med på"]}}'
)


def skriv_saker(grunnlag):
    """grunnlag: {ticker: dict med alle fakta}. Returnerer {ticker: sak}."""
    if not grunnlag:
        return {}
    if mb.FAKE:
        return {mb.AKSJER[t][0]: {
            "kort": f"Teamet {g['handling'].lower()}te {mb.AKSJER[t][0]} fordi den har steget mye (falsk test).",
            "om": "Et testselskap.", "skjedd": ["Aksjen har steget siste måned."],
            "diskusjon": [{"bot": "Prisboten", "sier": "Jeg liker trenden."},
                          {"bot": "Risikoboten", "sier": "Den svinger litt, men er innenfor."},
                          {"bot": "Nyhetsboten", "sier": "Ingen store nyheter."},
                          {"bot": "Analytikeren", "sier": "Samlet sett et kjøp."}],
            "hvorfor": ["Sterk trend"], "risiko": ["Kan snu"], "kommende": ["Kvartalsrapport 10. februar"]}
            for t, g in grunnlag.items()}
    import ai_team
    deler = []
    for t, g in grunnlag.items():
        deler.append(f"=== {mb.AKSJER[t][0]} ===\n" + json.dumps(g, ensure_ascii=False, default=str))
    svar = {}
    # 2 aksjer per kall, så svaret ikke blir for langt
    navn = list(grunnlag)
    for k in range(0, len(navn), 2):
        bit = "\n\n".join(deler[k:k + 2])
        svar.update(ai_team.spor_ai(ai_team.MODELL_NYHET, SYSTEM_REFERENT, bit, 8000) or {})
    return svar


def grunnlag_for(t, handling, andel, i, kurs_nok, datoer, pris, risiko, mom, trend, nyheter, analyse):
    a = analyse.get(mb.AKSJER[t][0], {})
    n = nyheter.get(t, {})
    info = selskapsinfo(t)
    return {
        "handling": handling, "andel_av_porteføljen": f"{andel:.0%}" if andel else "",
        "marked": mb.AKSJER[t][1], "bransje": mb.AKSJER[t][2], "selskap": info,
        "kurs": {k: (f"{v:+.1%}" if isinstance(v, float) else v) for k, v in kursfakta(t, i, kurs_nok, datoer).items()},
        "prisboten": {"score": round(pris.get(t, 0), 1), "opp_siste_aar_utenom_siste_mnd": f"{mom.get(t, 0):+.0%}",
                      "over_200_dagers_snitt": bool(trend.get(t))},
        "risikoboten": {"score": round(risiko.get(t, 0), 1),
                        "forklaring": "høy score = faller lite på dårlige dager"},
        "nyhetsboten": {"score": n.get("score", 0), "oppsummering": n.get("kort", ""),
                        "overskrifter": n.get("overskrifter", [])},
        "analytikeren": {"anbefaling": a.get("anbefaling"), "sikkerhet": a.get("sikkerhet"),
                         "begrunnelse": a.get("begrunnelse")},
        "handelskostnad_kr": round(mb.handelskostnad(mb.AKSJER[t][1], 30000)),
    }
