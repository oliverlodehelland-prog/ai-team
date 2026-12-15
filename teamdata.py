"""TEAMDATA – de nye hjelperne til AI-teamet (alt her er gratis kode, unntatt læringsboten som bruker billig AI én gang i uka).

  NOTATBOKA      hukommelse: viktige hendelser per aksje (f.eks. «test feilet, ny test i januar») huskes til de er avgjort
  AKSJEDATA      fra Yahoo: analytikernes kursmål, opp-/nedgraderinger siste 30 dager, innsidehandel, rapport- og utbyttedatoer
  MARKEDSBOTEN   olje, renter, dollar, euro og uro i markedet (VIX)
  BIDRAG         hvor mye hver aksje (og kurtasjen) har tjent eller tapt, dag for dag – «hvorfor gikk vi i minus?»
  ETTERPÅ-SJEKK  hvordan gikk hvert kjøp og salg etter 1 uke, 1 måned og 3 måneder, sammenlignet med indeksen
  VERDSETTELSE   P/E, pris mot bok, gjeld, lønnsomhet og vekst – sammenlignet med andre aksjer i samme bransje
  LÆRINGSBOTEN   leser etterpå-sjekken og bidragene én gang i uka og skriver lærdommer som analytikeren får med seg
"""
from __future__ import annotations

import csv
import json
from datetime import date, datetime, timedelta, timezone

import multibot as mb
import referent

MAPPE = mb.MAPPE
NOTATBOK = MAPPE / "notatbok.json"
BIDRAG = MAPPE / "ai_bidrag.csv"
LAERDOM = MAPPE / "laerdom.json"
NOTAT_MAKS_DAGER = 120          # notater uten oppfølgingsdato glemmes etter så mange dager
NOTAT_ETTER_OPPFOLGING = 21     # ... og notater med dato glemmes så mange dager etter datoen


def _idag():
    return date.today().isoformat()


def _les(fil, standard):
    try:
        return json.loads(fil.read_text(encoding="utf-8"))
    except Exception:
        return standard


# ============================================================ NOTATBOKA (hukommelse)
def notatbok():
    return _les(NOTATBOK, {})


def aktive_notater(navn, bok=None):
    bok = bok if bok is not None else notatbok()
    return [n for n in bok.get(navn, []) if n.get("aktiv", True)]


def rydd_notatbok():
    """Glemmer gamle notater, så notatboka ikke vokser for alltid."""
    bok, idag = notatbok(), date.today()
    for navn in list(bok):
        for n in bok[navn]:
            if not n.get("aktiv", True):
                continue
            try:
                if n.get("folg_opp"):
                    if (idag - date.fromisoformat(n["folg_opp"])).days > NOTAT_ETTER_OPPFOLGING:
                        n["aktiv"], n["lukket"] = False, f"{idag} (gikk ut på tid)"
                elif (idag - date.fromisoformat(n["dato"])).days > NOTAT_MAKS_DAGER:
                    n["aktiv"], n["lukket"] = False, f"{idag} (gikk ut på tid)"
            except ValueError:
                pass
        bok[navn] = [n for n in bok[navn] if n.get("aktiv", True) or n.get("lukket", "") >= (idag - timedelta(days=60)).isoformat()]
        if not bok[navn]:
            del bok[navn]
    NOTATBOK.write_text(json.dumps(bok, ensure_ascii=False, indent=1), encoding="utf-8")


def oppdater_notatbok(navn, svar):
    """svar fra nyhetsboten for én aksje: {"nytt_notat": tekst|None, "folg_opp": dato|None, "lukk": [id, ...]}"""
    bok = notatbok()
    liste = bok.setdefault(navn, [])
    lukk = {str(x) for x in (svar.get("lukk") or [])}
    for n in liste:
        if n.get("aktiv", True) and str(n.get("id")) in lukk:
            n["aktiv"], n["lukket"] = False, _idag()
    tekst = (svar.get("nytt_notat") or "").strip()
    if tekst and tekst.lower() not in ("null", "none", "-") and not any(n["tekst"] == tekst for n in liste):
        folg = svar.get("folg_opp")
        try:
            folg = date.fromisoformat(str(folg)).isoformat() if folg else None
        except ValueError:
            folg = None
        neste_id = max([int(n.get("id", 0)) for n in liste] + [0]) + 1
        liste.append({"id": neste_id, "dato": _idag(), "tekst": tekst[:200], "folg_opp": folg, "aktiv": True})
    if not liste:
        del bok[navn]
    NOTATBOK.write_text(json.dumps(bok, ensure_ascii=False, indent=1), encoding="utf-8")


def notat_tekst(navn, bok=None):
    """Kort tekst til analytikerens tabell."""
    ns = aktive_notater(navn, bok)
    return "; ".join(f"[{n['dato']}] {n['tekst']}" + (f" (følg opp {n['folg_opp']})" if n.get("folg_opp") else "") for n in ns)


# ============================================================ AKSJEDATA fra Yahoo
def _raw(d, k):
    v = (d or {}).get(k)
    return v.get("raw") if isinstance(v, dict) else v


def _dato(x):
    try:
        v = x.get("raw") if isinstance(x, dict) else x
        return datetime.fromtimestamp(int(v), tz=timezone.utc).date().isoformat()
    except Exception:
        return None


def aksjedata(ticker):
    """Kursmål, graderinger, innsidehandel og kalender for én aksje. Tom dict hvis Yahoo ikke svarer."""
    if mb.FAKE:
        h = abs(hash(ticker))
        return {"kursmaal": 100 * (1 + (h % 40 - 10) / 100), "kurs": 100.0, "oppside": (h % 40 - 10) / 100,
                "anbefaling": ["buy", "hold", "strong_buy"][h % 3], "analytikere": 5 + h % 20,
                "grad_30d": {"opp": h % 3, "ned": h % 2, "maal_opp": h % 4, "maal_ned": h % 2},
                "innside": {"kjop": h % 3, "salg": h % 2, "netto_pst": (h % 7 - 3) / 100, "siste": ["CEO kjøpte 10 000 aksjer"]},
                "rapport": (date.today() + timedelta(days=h % 60)).isoformat(), "utbytte_ex": None,
                "verdi": {"pe": 8 + h % 30, "fwd_pe": 7 + h % 25, "pb": 1 + h % 5, "gjeld_ek": (h % 150) / 100,
                          "roe": (h % 30) / 100, "margin": (h % 25) / 100, "vekst": (h % 30 - 10) / 100, "utbytte": (h % 6) / 100}}
    mb.CACHE.mkdir(exist_ok=True)
    fil = mb.CACHE / f"data2_{ticker.replace('^', '_')}_{_idag()}.json"
    if fil.exists():
        return _les(fil, {})
    opener, crumb = referent._yahoo()
    if not opener or not crumb:
        return {}
    url = (f"https://query2.finance.yahoo.com/v10/finance/quoteSummary/{ticker}?modules=price,financialData,"
           f"recommendationTrend,upgradeDowngradeHistory,calendarEvents,netSharePurchaseActivity,insiderTransactions,"
           f"summaryDetail,defaultKeyStatistics"
           f"&crumb={crumb}")
    try:
        res = referent._hent_json(url)["quoteSummary"]["result"][0]
    except Exception:
        return {}
    fin, pris = res.get("financialData", {}), res.get("price", {})
    kurs = _raw(fin, "currentPrice") or _raw(pris, "regularMarketPrice")
    maal = _raw(fin, "targetMeanPrice")
    # opp-/nedgraderinger og endrede kursmål siste 30 dager
    grens = (datetime.now(timezone.utc) - timedelta(days=30)).timestamp()
    g = {"opp": 0, "ned": 0, "maal_opp": 0, "maal_ned": 0}
    for x in (res.get("upgradeDowngradeHistory", {}).get("history") or []):
        if (x.get("epochGradeDate") or 0) < grens:
            continue
        g["opp"] += x.get("action") == "up"
        g["ned"] += x.get("action") == "down"
        ta = (x.get("priceTargetAction") or "").lower()
        g["maal_opp"] += ta.startswith("raise")
        g["maal_ned"] += ta.startswith("lower")
    # innsidehandel siste 6 mnd (Yahoo har mest for USA; for Oslo fanger nyhetsboten opp «meldepliktig handel»)
    ns = res.get("netSharePurchaseActivity", {})
    siste, kjop, salg = [], 0, 0
    grens90 = (date.today() - timedelta(days=90)).isoformat()
    for x in (res.get("insiderTransactions", {}).get("transactions") or [])[:40]:
        d = _dato(x.get("startDate")) or ""
        tekst = (x.get("transactionText") or "").lower()
        if d < grens90 or not tekst:
            continue
        if "purchase" in tekst or "buy" in tekst:
            kjop += 1
        elif "sale" in tekst or "sell" in tekst:
            salg += 1
        else:
            continue
        if len(siste) < 3:
            siste.append(f"{d} {x.get('filerRelation') or x.get('filerName') or ''}: {x.get('transactionText')}"[:120])
    kal = res.get("calendarEvents", {})
    rapporter = [d for d in (_dato(x) for x in kal.get("earnings", {}).get("earningsDate", [])) if d]
    ut = {"kurs": kurs, "kursmaal": maal, "oppside": (maal / kurs - 1) if (maal and kurs) else None,
          "anbefaling": fin.get("recommendationKey"), "analytikere": _raw(fin, "numberOfAnalystOpinions"),
          "grad_30d": g,
          "innside": {"kjop": kjop, "salg": salg, "netto_pst": _raw(ns, "netPercentInsiderShares"), "siste": siste},
          "rapport": rapporter[0] if rapporter else None, "utbytte_ex": _dato(kal.get("exDividendDate"))}
    sd, ks = res.get("summaryDetail", {}), res.get("defaultKeyStatistics", {})
    gjeld = _raw(fin, "debtToEquity")
    ut["verdi"] = {"pe": _raw(sd, "trailingPE"), "fwd_pe": _raw(sd, "forwardPE") or _raw(ks, "forwardPE"),
                   "pb": _raw(ks, "priceToBook"), "gjeld_ek": gjeld / 100 if gjeld is not None else None,
                   "roe": _raw(fin, "returnOnEquity"), "margin": _raw(fin, "profitMargins"),
                   "vekst": _raw(fin, "revenueGrowth"), "utbytte": _raw(sd, "dividendYield")}
    fil.write_text(json.dumps(ut))
    return ut


def aksjedata_tekst(d):
    """Kort tekst til analytikerens tabell: kursmål | graderinger | innside | kalender."""
    if not d:
        return "–", "–", "–", "–"
    km = (f"{d['oppside']:+.0%} til snitt ({d.get('analytikere') or '?'} anal., {d.get('anbefaling') or '?'})"
          if d.get("oppside") is not None else "ingen kursmål")
    g = d.get("grad_30d") or {}
    gr = (f"opp {g.get('opp', 0)}/ned {g.get('ned', 0)}, mål hevet {g.get('maal_opp', 0)}/senket {g.get('maal_ned', 0)}"
          if any(g.values()) else "ingen endringer")
    i = d.get("innside") or {}
    inn = f"kjøp {i.get('kjop', 0)} / salg {i.get('salg', 0)} siste 3 mnd" if (i.get("kjop") or i.get("salg")) else "ingen kjent"
    return km, gr, inn, kalender_tekst(d)


def bransje_median(data, felt="pe"):
    """{bransje: median P/E} for aksjene vi har data for – så vi kan si om en aksje er billig eller dyr for bransjen."""
    per = {}
    for t, d in data.items():
        v = ((d or {}).get("verdi") or {}).get(felt)
        if t in mb.AKSJER and v and 0 < v < 200:
            per.setdefault(mb.AKSJER[t][2], []).append(v)
    return {b: sorted(xs)[len(xs) // 2] for b, xs in per.items() if len(xs) >= 2}


def verdsettelse_tekst(d, median_pe=None):
    """Kort tekst: P/E (og mot bransjen), gjeld, lønnsomhet, vekst, utbytte."""
    v = (d or {}).get("verdi") or {}
    if not any(x is not None for x in v.values()):
        return "–"
    deler = []
    pe = v.get("pe")
    if pe and pe > 0:
        tekst = f"P/E {pe:.0f}"
        if median_pe:
            forhold = pe / median_pe
            tekst += " (billig for bransjen)" if forhold < 0.75 else (" (dyr for bransjen)" if forhold > 1.35 else " (normal for bransjen)")
        deler.append(tekst)
    elif pe is not None:
        deler.append("taper penger (negativ P/E)")
    if v.get("fwd_pe") and v["fwd_pe"] > 0:
        deler.append(f"neste års P/E {v['fwd_pe']:.0f}")
    if v.get("gjeld_ek") is not None:
        deler.append(f"gjeld/egenkapital {v['gjeld_ek']:.0%}" + (" (høy)" if v["gjeld_ek"] > 1.5 else ""))
    if v.get("roe") is not None:
        deler.append(f"avkastning på egenkapital {v['roe']:.0%}")
    if v.get("vekst") is not None:
        deler.append(f"salgsvekst {v['vekst']:+.0%}")
    if v.get("utbytte"):
        deler.append(f"utbytte {v['utbytte']:.1%}")
    return ", ".join(deler)


def legg_til_bidrag(dato, navn, kr):
    """Legger til en enkeltpost i bidragslista (f.eks. renter fra rentefondet)."""
    if abs(kr) < 0.5:
        return
    gamle = list(csv.DictReader(open(BIDRAG, encoding="utf-8"))) if BIDRAG.exists() and BIDRAG.stat().st_size else []
    samlet = {(r["dato"], r["aksje"]): float(r["kr"]) for r in gamle}
    samlet[(dato, navn)] = samlet.get((dato, navn), 0) + kr
    with open(BIDRAG, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["dato", "aksje", "kr"])
        for (d, n), x in sorted(samlet.items()):
            w.writerow([d, n, round(x, 2)])


def kalender_tekst(d, dager=21):
    """Hendelser de neste ukene (kvartalsrapport, utbytte)."""
    ut, idag = [], date.today()
    for felt, navn in (("rapport", "kvartalsrapport"), ("utbytte_ex", "utbytte (ex-dato)")):
        try:
            dd = date.fromisoformat(d.get(felt) or "")
        except ValueError:
            continue
        if 0 <= (dd - idag).days <= dager:
            ut.append(f"{navn} {dd.isoformat()} (om {(dd - idag).days} d)")
    return "; ".join(ut) or "–"


# ============================================================ MARKEDSBOTEN (gratis kode)
MARKED = {
    "olje":   ("Brent-olje (USD)", ["BZ=F"]),
    "rente":  ("USA 10-års rente (%)", ["^TNX"]),
    "dollar": ("Dollar (NOK per USD)", ["NOK=X"]),
    "euro":   ("Euro (NOK per EUR)", ["EURNOK=X"]),
    "uro":    ("Uro i markedet (VIX)", ["^VIX"]),
}


def markedsboten():
    """{"rader": [...], "tekst": "...", "signaler": [...]} – kort oppsummering av markedet."""
    rader, signaler = [], []
    for k, (navn, tickere) in MARKED.items():
        try:
            _, d = mb.hent_forste(tickere)
        except Exception:
            d = None
        if not d:
            continue
        ds = sorted(d)
        v = [d[x][1] for x in ds]
        def endr(n):
            return v[-1] / v[-1 - n] - 1 if len(v) > n and v[-1 - n] else None
        r = {"nokkel": k, "navn": navn, "verdi": v[-1], "dato": ds[-1], "uke": endr(5), "mnd": endr(21), "tre_mnd": endr(63)}
        rader.append(r)
        if k == "olje" and r["mnd"] is not None:
            if r["mnd"] <= -0.10:
                signaler.append(f"oljeprisen har falt {r['mnd']:.0%} siste måned – press på olje- og oljeservice-aksjer")
            elif r["mnd"] >= 0.10:
                signaler.append(f"oljeprisen har steget {r['mnd']:+.0%} siste måned – medvind for olje-aksjer")
        if k == "uro":
            if v[-1] >= 30:
                signaler.append(f"VIX er {v[-1]:.0f}: høy uro i markedet, vær forsiktig med nye kjøp")
            elif v[-1] >= 22:
                signaler.append(f"VIX er {v[-1]:.0f}: litt mer uro enn vanlig")
        if k == "rente" and r["mnd"] is not None and abs(r["mnd"]) >= 0.08:
            signaler.append(f"USA-renten har {'steget' if r['mnd'] > 0 else 'falt'} {abs(r['mnd']):.0%} siste måned "
                            f"({'motvind' if r['mnd'] > 0 else 'medvind'} for vekstaksjer og eiendom)")
        if k == "dollar" and r["mnd"] is not None and abs(r["mnd"]) >= 0.04:
            signaler.append(f"dollaren har {'styrket' if r['mnd'] > 0 else 'svekket'} seg {abs(r['mnd']):.0%} mot kronen siste måned "
                            f"({'hjelper' if r['mnd'] > 0 else 'trekker ned'} USA-aksjer målt i kroner)")
    def p(x):
        return "–" if x is None else f"{x:+.1%}"
    tekst = "\n".join(f"{r['navn']}: {r['verdi']:.2f} (uke {p(r['uke'])}, måned {p(r['mnd'])}, 3 mnd {p(r['tre_mnd'])})" for r in rader)
    if signaler:
        tekst += "\nSignaler: " + "; ".join(signaler)
    return {"rader": rader, "tekst": tekst, "signaler": signaler}


# ============================================================ BIDRAG (hvorfor gikk vi opp/ned?)
def registrer_bidrag(st, kurs, dato, team="ai"):
    """Legger til hvor mye hver aksje har tjent/tapt siden forrige gang (i kroner), pluss kurtasje.
    Trygt å kalle flere ganger samme dag: uten nye kurser blir bidraget 0."""
    p = st[team]
    forrige = st.setdefault("forrige_kurs_" + team, {})
    rad = {}
    for t, n in p["antall"].items():
        k = kurs.get(t)
        if not k:
            continue
        if t in forrige and forrige[t]:
            rad[mb.AKSJER[t][0]] = rad.get(mb.AKSJER[t][0], 0) + n * (k - forrige[t])
        forrige[t] = k
    for t in list(forrige):
        if t not in p["antall"]:
            del forrige[t]
    kost_for = st.setdefault("forrige_kostnader_" + team, p["kostnader"])
    if p["kostnader"] != kost_for:
        rad["Kurtasje og valuta"] = -(p["kostnader"] - kost_for)
        st["forrige_kostnader_" + team] = p["kostnader"]
    rad = {k: v for k, v in rad.items() if abs(v) >= 0.5}
    if not rad:
        return
    gamle = list(csv.DictReader(open(BIDRAG, encoding="utf-8"))) if BIDRAG.exists() else []
    samlet = {}
    for r in gamle:
        samlet[(r["dato"], r["aksje"])] = float(r["kr"])
    for navn, kr in rad.items():
        samlet[(dato, navn)] = samlet.get((dato, navn), 0) + kr
    with open(BIDRAG, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["dato", "aksje", "kr"])
        for (d, n), kr in sorted(samlet.items()):
            w.writerow([d, n, round(kr, 2)])


def bidrag_oppsummering(dager=None):
    """{aksje: kr} for de siste `dager` kalenderdagene (None = siden start)."""
    if not BIDRAG.exists():
        return {}
    grens = (date.today() - timedelta(days=dager)).isoformat() if dager else ""
    ut = {}
    for r in csv.DictReader(open(BIDRAG, encoding="utf-8")):
        if r["dato"] >= grens:
            ut[r["aksje"]] = ut.get(r["aksje"], 0) + float(r["kr"])
    return dict(sorted(ut.items(), key=lambda x: x[1]))


def hvorfor_tekst(verdi_rader, dager=7):
    """Lettlest forklaring (uten AI) på hvorfor AI-teamet gikk opp eller ned, sammenlignet med OSEBX og KLP."""
    if len(verdi_rader) < 2:
        return "For tidlig å si noe – teamet trenger minst to dager med tall."
    grens = (date.today() - timedelta(days=dager)).isoformat()
    forste = next((r for r in verdi_rader if r["dato"] >= grens), verdi_rader[0])
    if forste is verdi_rader[-1]:
        forste = verdi_rader[-2]
    siste = verdi_rader[-1]
    def f(r, k):
        try:
            return float(r[k])
        except (KeyError, ValueError, TypeError):
            return None
    ai = f(siste, "ai") - f(forste, "ai")
    linjer = [f"Siden {forste['dato']}: AI-teamet {ai:+,.0f} kr ({f(siste, 'ai') / f(forste, 'ai') - 1:+.1%}).".replace(",", " ")]
    sml = []
    for k, navn in (("osebx", "OSEBX"), ("klp", "KLP AksjeGlobal"), ("sp500", "S&P 500")):
        a, b = f(forste, k), f(siste, k)
        if a and b:
            sml.append(f"{navn} {b / a - 1:+.1%}")
    if sml:
        linjer.append("Til sammenligning: " + ", ".join(sml) + ".")
    b = bidrag_oppsummering(dager)
    if b:
        tap = [(n, kr) for n, kr in b.items() if kr < 0][:3]
        gev = [(n, kr) for n, kr in reversed(list(b.items())) if kr > 0][:3]
        def kr_(x):
            return f"{x:+,.0f}".replace(",", " ") + " kr"
        if tap:
            linjer.append("Trakk ned: " + ", ".join(f"{n} {kr_(kr)}" for n, kr in tap) + ".")
        if gev:
            linjer.append("Dro opp: " + ", ".join(f"{n} {kr_(kr)}" for n, kr in gev) + ".")
    return " ".join(linjer)


# ============================================================ ETTERPÅ-SJEKK av hver handel
def etterpaa_sjekk(logg_fil, datoer, kurs_nok, osebx, verden_nok):
    """Hvordan gikk hvert KJØP/SELG etter 5, 21 og 63 børsdager, mot indeksen i samme marked?
    For et salg er det bra hvis aksjen etterpå gikk DÅRLIGERE enn indeksen."""
    if not logg_fil.exists():
        return []
    pos = {d: n for n, d in enumerate(datoer)}
    navn_t = {mb.AKSJER[t][0]: t for t in mb.AKSJER}
    ut = []
    for r in csv.DictReader(open(logg_fil, encoding="utf-8")):
        if r["team"] != "AI-teamet" or r["handling"] not in ("KJØP", "SELG"):
            continue
        t = navn_t.get(r["aksje"])
        k0 = pos.get(r["dato"]) if r["dato"] in pos else next((n for n, d in enumerate(datoer) if d >= r["dato"]), None)
        if t is None or k0 is None or t not in kurs_nok:
            continue
        idx = osebx if mb.AKSJER[t][1] == "Oslo" else verden_nok
        rad = {"dato": r["dato"], "aksje": r["aksje"], "handling": r["handling"], "grunn": r["begrunnelse"][:160]}
        for n, navn in ((5, "uke"), (21, "mnd"), (63, "tre_mnd")):
            k1 = k0 + n
            if k1 >= len(datoer):
                k1 = len(datoer) - 1
                if k1 - k0 < n:      # ikke gått lang nok tid ennå
                    rad[navn] = None
                    continue
            a0, a1, i0, i1 = kurs_nok[t][k0], kurs_nok[t][k1], idx[k0], idx[k1]
            if not (a0 and a1 and i0 and i1):
                rad[navn] = None
                continue
            mer = (a1 / a0) - (i1 / i0)          # meravkastning mot indeksen
            rad[navn] = mer if r["handling"] == "KJØP" else -mer
        ut.append(rad)
    return ut


def treffsikkerhet(sjekk):
    """Andel handler som slo indeksen etter 1 uke / 1 måned."""
    ut = {}
    for k in ("uke", "mnd", "tre_mnd"):
        xs = [r[k] for r in sjekk if r.get(k) is not None]
        if xs:
            ut[k] = {"antall": len(xs), "riktige": sum(x > 0 for x in xs), "snitt": sum(xs) / len(xs)}
    return ut


# ============================================================ LÆRINGSBOTEN (billig AI, én gang i uka)
SYSTEM_LAERING = (
    "Du er LÆRINGSBOTEN i et lite AI-aksjeteam som paper-trader med lekepenger. Du får en etterpå-sjekk av teamets "
    "kjøp og salg (hvor mye bedre eller dårligere enn indeksen de gikk etter 1 uke og 1 måned, med teamets begrunnelse da), "
    "hvilke aksjer som har tjent og tapt penger, og hvordan markedet har vært. Finn mønstre: hva slags begrunnelser "
    "har gitt gode og dårlige handler? Har kurtasjen spist mye? Var tapet uflaks i hele markedet eller dårlige valg? "
    "Vær ærlig om at få handler gir usikre svar, og ikke trekk bastante konklusjoner av 2–3 handler. "
    "Skriv enkelt, på norsk. "
    'Svar KUN med JSON: {"hvorfor": "maks 60 ord: hvorfor gikk teamet opp eller ned siste uke", '
    '"laerdommer": ["3–5 korte, konkrete lærdommer analytikeren skal huske, maks 25 ord hver"]}'
)


def trenger_laering():
    d = _les(LAERDOM, {})
    if not d.get("laerdommer"):
        return True          # ingen lærdommer ennå: prøv igjen hver kveld (koster ingenting før det finnes nok handler)
    try:
        return (date.today() - date.fromisoformat(d.get("dato", "2000-01-01"))).days >= 7
    except ValueError:
        return True


def laeringsboten(spor_ai, modell, sjekk, marked_tekst, verdi_rader):
    """Skriver nye lærdommer (maks én gang i uka). Returnerer det som ble lagret, eller None."""
    vurdert = [r for r in sjekk if r.get("uke") is not None]
    hvorfor_kode = hvorfor_tekst(verdi_rader, 7)
    if len(vurdert) < 3:
        d = {"dato": _idag(), "hvorfor": hvorfor_kode, "laerdommer": [],
             "merknad": f"Bare {len(vurdert)} handler er gamle nok (minst 1 uke) til å vurderes. Læringsboten venter til det er minst 3."}
        LAERDOM.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        return d
    def p(x):
        return "–" if x is None else f"{x:+.1%}"
    linjer = ["ETTERPÅ-SJEKK (positivt = bra handel; for salg betyr det at aksjen gikk dårligere enn indeksen etterpå):"]
    for r in vurdert[-40:]:
        linjer.append(f"{r['dato']} {r['handling']} {r['aksje']}: 1 uke {p(r['uke'])}, 1 mnd {p(r.get('mnd'))} | grunn: {r['grunn']}")
    ts = treffsikkerhet(sjekk)
    for k, v in ts.items():
        linjer.append(f"Treff {k}: {v['riktige']} av {v['antall']} slo indeksen, snitt {v['snitt']:+.1%}")
    linjer.append("\nBIDRAG SIDEN START (kr): " + ", ".join(f"{n} {kr:+.0f}" for n, kr in bidrag_oppsummering().items()))
    linjer.append("BIDRAG SISTE UKE (kr): " + ", ".join(f"{n} {kr:+.0f}" for n, kr in bidrag_oppsummering(7).items()))
    linjer.append("UTVIKLING: " + hvorfor_kode)
    linjer.append("\nMARKEDET:\n" + marked_tekst)
    gammel = _les(LAERDOM, {})
    if gammel.get("laerdommer"):
        linjer.append("\nFORRIGE UKES LÆRDOMMER (behold de som fortsatt stemmer):\n- " + "\n- ".join(gammel["laerdommer"]))
    if mb.FAKE:
        svar = {"hvorfor": "falsk test", "laerdommer": ["falsk lærdom 1", "falsk lærdom 2"]}
    else:
        svar = spor_ai(modell, SYSTEM_LAERING, "\n".join(linjer), 1200) or {}
    d = {"dato": _idag(), "hvorfor": str(svar.get("hvorfor") or hvorfor_kode),
         "laerdommer": [str(x)[:200] for x in (svar.get("laerdommer") or [])][:5]}
    if not d["laerdommer"] and gammel.get("laerdommer"):
        d["laerdommer"] = gammel["laerdommer"]
    LAERDOM.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return d


def laerdommer_tekst():
    d = _les(LAERDOM, {})
    return ("\n\nLÆRDOMMER FRA TIDLIGERE HANDLER (fra læringsboten, " + d.get("dato", "") + "):\n- " + "\n- ".join(d["laerdommer"])) \
        if d.get("laerdommer") else ""
