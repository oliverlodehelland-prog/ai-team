"""Lager nettside.html: status, graf, portefølje og møtereferater for AI-teamet."""
from __future__ import annotations

import csv
import html
import json
from datetime import date
from datetime import datetime
from pathlib import Path

import multibot as mb
import teamdata as td

MAPPE = Path(__file__).resolve().parent


def _les_csv(fil):
    return list(csv.DictReader(open(fil, encoding="utf-8"))) if fil.exists() else []


def kr(x):
    return f"{x:,.0f}".replace(",", " ")


INDEKSER = {   # punktene på jordkloden: nøkkel -> (kort navn, sted, lengdegrad, breddegrad). None = hele verden
    "osebx": ("OSEBX", "Oslo Børs", 10.7, 59.9),
    "europa": ("Europa 600", "Europa", 8.7, 50.1),
    "sp500": ("S&P 500", "USA", -74.0, 40.7),
    "nasdaq": ("Nasdaq 100", "USA, teknologi", -122.0, 37.4),
    "acwi": ("MSCI ACWI", "Hele verden", None, None),
    "klp": ("KLP AksjeGlobal", "Hele verden, fond", None, None),
}


def _flyt(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _pen_risiko(notat):
    """«stoppet MRK: allerede 2 aksjer i Helse» -> vanlig norsk."""
    grunn = notat.split(":", 1)[-1].strip()
    if grunn.startswith("allerede") and " aksjer i " in grunn:
        return f"Risikosjefen sa stopp: teamet kan ha maks {mb.MAKS_PER_BRANSJE} aksjer i {grunn.split(' aksjer i ')[1].lower()}."
    if grunn.startswith("allerede"):
        return f"Risikosjefen sa stopp: teamet kan ha maks {mb.MAKS_AKSJER} aksjer."
    return "Risikosjefen sa stopp: " + grunn + "."


def _enkel_handel(h, dag, saker, moter):
    """Én handel slik siden viser den: hva, hvor mye og hvorfor – kort og på vanlig norsk."""
    navn, sak, mote = h["aksje"], saker.get(h["aksje"], {}), moter.get(dag, {})
    if mote.get("saker", {}).get(navn):
        sak = {**sak, **mote["saker"][navn]}
    hvorfor = ""
    if h.get("type") == "juster":
        hvorfor = "Andelen var blitt for stor." if h["handling"] == "SELG" else "Andelen var blitt for liten."
    elif h["handling"] == "SELG":
        hvorfor = next((_pen_risiko(n) for n in mote.get("risikosjef") or [] if n.startswith(f"stoppet {navn}:")), "")
    if not hvorfor and sak.get("handling") == h["handling"]:
        hvorfor = (sak.get("hvorfor") or [""])[0]
    return {"aksje": navn, "selskap": sak.get("selskap") or navn, "handling": h["handling"],
            "alt": h["handling"] == "SELG" and h.get("type") != "juster",
            "antall": h.get("antall"), "belop": h.get("belop"), "hvorfor": hvorfor or h.get("grunn") or _kort(h.get("begrunnelse", ""))}


def lag(beholdning, kontanter, ai_kost_mnd, ai_kost_maks, handelskost, start, siste_mote, detaljer=None,
        ventende=None, besluttet=None, kursmaal=None, kjop_margin=0.15, marked=None, sjekk=None, hvorfor=None,
        kalender=None, rente=None, plan=None):
    """Lager siden av malen side_mal.html. beholdning: liste med dict(navn, marked, bransje, andel, verdi)"""
    verdi = _les_csv(MAPPE / "ai_verdi.csv")
    logg = _les_csv(MAPPE / "ai_beslutninger.csv")
    mappe = MAPPE / "moter"
    moter_txt = sorted(mappe.glob("mote_*.txt"), reverse=True)[:30] if mappe.exists() else []
    moter_json = []
    for f in sorted(mappe.glob("mote_*.json"), reverse=True)[:30] if mappe.exists() else []:
        try:
            moter_json.append(json.loads(f.read_text(encoding="utf-8")))
        except Exception:
            pass
    moter = {m.get("dato"): m for m in moter_json}
    saker = td._les(MAPPE / "saker.json", {})
    detaljer = detaljer or {}
    startkap = mb.STARTKAPITAL

    # --- indeksene og teamene: total endring og siste børsdag
    def tall(k):
        rad = [v for v in (_flyt(r.get(k)) for r in verdi) if v]
        if not rad:
            return None
        return {"verdi": rad[-1], "total": rad[-1] / startkap - 1, "dag": rad[-1] / (rad[-2] if len(rad) > 1 else startkap) - 1}
    serier = []
    for k, navn, sted, lon, lat in [("ai", "AI-teamet", "", None, None), ("regel", "Uten AI", "Samme regler, ingen AI", None, None)] + \
            [(k, *v) for k, v in INDEKSER.items()]:
        t = tall(k)
        if t:
            serier.append({"id": k, "navn": navn, "sted": sted, "lon": lon, "lat": lat, **t, "serie": [_flyt(r.get(k)) for r in verdi]})

    # --- aksjene vi eier
    bidrag = td.bidrag_oppsummering()
    aksjer = []
    for b in sorted(beholdning, key=lambda x: -x["andel"]):
        d, s = detaljer.get(b["navn"], {}), saker.get(b["navn"], {})
        info = d.get("info") or {}
        km = info.get("kursmaal") or {}
        naa = info.get("kurs_naa")
        aksjer.append({"navn": b["navn"], "selskap": s.get("selskap") or info.get("navn") or b["navn"], "marked": b["marked"],
                       "bransje": b["bransje"], "andel": b["andel"], "verdi": b["verdi"], "tjent": bidrag.get(b["navn"]),
                       "om": s.get("om") or "", "hvorfor": (s.get("hvorfor") or [])[:2], "risiko": (s.get("risiko") or [])[:1],
                       "rapport": info.get("rapport") or s.get("rapport"), "kjopt": d.get("kjopt"), "valuta": info.get("valuta") or "",
                       "naa": naa, "maal": km.get("snitt"), "hjemmeside": info.get("hjemmeside"),
                       "datoer": d.get("datoer") or [], "kurs": d.get("kurs") or []})

    # --- handlene: planen for i dag, og det som er gjort
    historikk = td._les(MAPPE / "ai_handler.json", [])
    gjort = {x["dato"]: x["handler"] for x in historikk}
    for r in logg:   # dager før prisene ble lagret: bruk loggen (uten pris)
        if r["team"] == "AI-teamet" and r["handling"] in ("KJØP", "SELG") and r["dato"] not in {x["dato"] for x in historikk}:
            gjort.setdefault(r["dato"], []).append(r)
    data = {
        "oppdatert": f"{datetime.now():%d.%m.%Y kl. %H.%M}", "start": _dato_lang(start), "startkapital": startkap,
        "sisteDag": _dato_lang(verdi[-1]["dato"]) if verdi else "", "datoer": [r["dato"] for r in verdi], "serier": serier,
        "aksjer": aksjer, "kontanter": kontanter + sum((rente or {}).get(k, 0) or 0 for k in ("fond", "paa_vei")),
        "plan": [_enkel_handel(h, besluttet, saker, moter) for h in plan or []], "planDag": _dato_lang(besluttet) if besluttet else "",
        "gjort": [{"dag": _dato_lang(d), "handler": [_enkel_handel(h, d, saker, moter) for h in gjort[d]]}
                  for d in sorted(gjort, reverse=True) if gjort[d]][:25],
    }

    # --- «Mer»: alt det grundige, sammenbrettet
    kost = (f"<div class=boks><p>Kurtasje og valuta så langt: <b>{kr(handelskost)} kr</b></p>"
            f"<p>AI-kostnad denne måneden: <b>{ai_kost_mnd:.0f} av maks {ai_kost_maks:.0f} kr</b></p></div>")
    mer = "".join(f"<details class=fold><summary>{t}</summary><div class=foldinn>{h}</div></details>" for t, h in [
        ("Hvorfor gikk vi opp eller ned?", lag_laering(hvorfor, sjekk or [])),
        ("Møtene", lag_moter(moter_json, moter_txt)),
        ("Analytikernes kursmål", lag_kursmaal(kursmaal or [], kjop_margin)),
        ("Markedet nå", lag_marked(marked or {})),
        ("Notatbok og kalender", lag_notater(kalender or {})),
        ("Test på gamle kurser", lag_backtest()),
        ("Kostnader", kost)] if h)

    def js(x):
        return json.dumps(x, ensure_ascii=False).replace("</", "<\\/")
    cj = MAPPE / "chart.umd.min.js"   # grafbiblioteket legges inn i siden, så den virker uten internett
    chartjs = (f"<script>{cj.read_text(encoding='utf-8')}</script>" if cj.exists() else
               '<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>')
    side = (MAPPE / "side_mal.html").read_text(encoding="utf-8")
    for merke, innhold in (("<!--CHARTJS-->", chartjs), ("<!--MER-->", mer), ("/*DATA*/null", js(data)),
                           ("/*LAND*/[]", json.dumps(td._les(MAPPE / "globus.json", [])))):
        side = side.replace(merke, innhold)
    (MAPPE / "nettside.html").write_text(side, encoding="utf-8")
    return MAPPE / "nettside.html"


UKEDAG = ["mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag"]
MND = ["januar", "februar", "mars", "april", "mai", "juni", "juli", "august", "september", "oktober", "november", "desember"]


def _dato_lang(d):
    try:
        dd = date.fromisoformat(d)
        return f"{UKEDAG[dd.weekday()]} {dd.day}. {MND[dd.month - 1]}"
    except Exception:
        return d or ""


def _kort(g):
    g = (g or "").split(" | nyheter")[0]
    for p in ("KJØP:", "SELG:", "BEHOLD:"):
        if g.startswith(p):
            g = g[len(p):]
    g = g.strip().split(". ")[0].rstrip(".")
    return g if len(g) <= 110 else g[:107].rsplit(" ", 1)[0] + " …"


def _p(x):
    return "–" if x is None else f"{x:+.1%}".replace(".", ",")


def lag_laering(hvorfor, sjekk):
    """«Hvorfor gikk vi opp/ned», bidrag per aksje, lærdommer og etterpå-sjekk av handlene."""
    ld = td._les(td.LAERDOM, {})
    def bidrag_liste(b):
        if not b:
            return "<p class=dim>Ingen tall ennå – kommer etter neste kveldskjøring.</p>"
        maks = max(abs(v) for v in b.values()) or 1
        rader = "".join(
            f"<div class=bidrag><span>{_e(n)}</span><span class=strek><i style='width:{abs(v) / maks * 100:.0f}%;"
            f"background:var(--{'opp' if v >= 0 else 'ned'})'></i></span><span class='num {'opp' if v >= 0 else 'ned'}'>"
            f"{v:+,.0f} kr</span></div>".replace(",", " ")
            for n, v in sorted(b.items(), key=lambda x: x[1]))
        return rader
    ts = td.treffsikkerhet(sjekk)
    treff = " · ".join(f"etter 1 {'uke' if k == 'uke' else ('måned' if k == 'mnd' else 'kvartal')}: <b>{v['riktige']} av {v['antall']}</b> "
                       f"slo indeksen (snitt {_p(v['snitt'])})" for k, v in ts.items()) or "Ingen handler er gamle nok ennå (minst 1 uke)."
    laerdom = ("<ul>" + "".join(f"<li>{_e(x)}</li>" for x in ld.get("laerdommer", [])) + "</ul>") if ld.get("laerdommer") else \
        f"<p class=dim>{_e(ld.get('merknad') or 'Læringsboten skriver lærdommer én gang i uka når det finnes nok handler å lære av.')}</p>"
    tabell = "".join(
        f"<tr><td class=dim>{_e(r['dato'])}</td><td><span class='tag {r['handling'].lower()}'>{_e(r['handling'])}</span> <b>{_e(r['aksje'])}</b></td>"
        f"<td class='num {'opp' if (r.get('uke') or 0) > 0 else ('ned' if r.get('uke') is not None else '')}'>{_p(r.get('uke'))}</td>"
        f"<td class='num {'opp' if (r.get('mnd') or 0) > 0 else ('ned' if r.get('mnd') is not None else '')}'>{_p(r.get('mnd'))}</td>"
        f"<td class=hvorfor>{_e(r['grunn'])}</td></tr>" for r in reversed(sjekk[-30:]))
    return f"""<h2>Hvorfor gikk vi opp eller ned?</h2><div class=boks>
<p style="margin-top:0">{_e(hvorfor or '')}</p>
{f"<p><b>Læringsboten ({_e(ld.get('dato'))}):</b> {_e(ld.get('hvorfor'))}</p>" if ld.get('hvorfor') and ld.get('laerdommer') else ''}
<div class=to><div><h5 class=ov>Siste uke</h5>{bidrag_liste(td.bidrag_oppsummering(7))}</div>
<div><h5 class=ov>Siden start</h5>{bidrag_liste(td.bidrag_oppsummering())}</div></div>
<h5 class=ov>Lærdommer teamet tar med seg</h5>{laerdom}
<details><summary>Etterpå-sjekk av hver handel</summary><p class=dim>Tallet er hvor mye bedre (+) eller dårligere (−) handelen gikk enn indeksen i samme marked.
For et salg er + bra: aksjen gikk dårligere enn indeksen etter at vi solgte. {treff}</p>
<table><tr class=dim><td>Dato</td><td>Handel</td><td class=num>1 uke</td><td class=num>1 mnd</td><td>Grunnen da</td></tr>{tabell or "<tr><td colspan=5 class=dim>Ingen handler ennå.</td></tr>"}</table></details>
</div>"""


def lag_backtest():
    import backtest
    d = td._les(backtest.FIL, {})
    if not d.get("rader"):
        return ""
    rader = "".join(
        f"<tr><td><b>{_e(r['navn'])}</b></td><td class='num {'opp' if r['totalt'] >= 0 else 'ned'}'>{_p(r['totalt'])}</td>"
        f"<td class=num>{_p(r['per_aar_snitt'])}</td><td class='num ned'>{_p(r['verste_fall'])}</td>"
        + "".join(f"<td class='num {'opp' if v >= 0 else 'ned'}'>{_p(v)}</td>" for v in r["aar"].values()) + "</tr>"
        for r in sorted(d["rader"], key=lambda r: -r["slutt"]))
    aar = "".join(f"<td class=num>{a}</td>" for a in d["rader"][0]["aar"])
    farger = ["#1f4fd8", "#9b59b6", "#e67e22", "#7f8c8d"]
    sett = ",".join(f"{{label:{json.dumps(n, ensure_ascii=False)},data:{json.dumps(v)},borderColor:'{farger[k % 4]}',borderWidth:{2 if k < 2 else 1.3},pointRadius:0}}"
                    for k, (n, v) in enumerate(d["graf"]["serier"].items()))
    return f"""<h2>Test på gamle kurser</h2><p class=dim style='margin-top:-4px'>Regel-teamet (uten AI) kjørt med dagens regler fra {_e(d['fra'])} til {_e(d['til'])}, med kurtasje.
Viser om strategien hadde holdt også i dårlige år som 2022, og om det hjelper å ha mindre i aksjer som svinger mye. AI-teamet kan ikke testes slik, fordi AI-en allerede vet hva som skjedde.</p>
<div class=boks><div style="position:relative;height:260px"><canvas id="graf_bt"></canvas></div>
<table style="margin-top:12px"><tr class=dim><td></td><td class=num>Totalt</td><td class=num>Per år</td><td class=num>Verste fall</td>{aar}</tr>{rader}</table>
<p class=dim>Obs: aksjelista er laget i dag, så selskaper som gikk konkurs før er ikke med. Det gjør testen litt for snill. At noe gikk bra før, er ingen garanti.</p></div>
<script>window.addEventListener('load',()=>{{if(!window.Chart)return;const f=getComputedStyle(document.body).color;
new Chart(document.getElementById('graf_bt'),{{type:'line',data:{{labels:{json.dumps(d['graf']['datoer'])},datasets:[{sett}]}},
options:{{maintainAspectRatio:false,interaction:{{mode:'index',intersect:false}},plugins:{{legend:{{labels:{{color:f}}}}}},
scales:{{x:{{ticks:{{color:f,maxTicksLimit:6,maxRotation:0}}}},y:{{ticks:{{color:f}}}}}}}}}});}});</script>"""


def lag_marked(m):
    if not m.get("rader"):
        return ""
    rader = "".join(f"<tr><td>{_e(r['navn'])}</td><td class=num>{r['verdi']:.2f}</td><td class='num {'opp' if (r.get('uke') or 0) >= 0 else 'ned'}'>{_p(r.get('uke'))}</td>"
                    f"<td class='num {'opp' if (r.get('mnd') or 0) >= 0 else 'ned'}'>{_p(r.get('mnd'))}</td></tr>" for r in m["rader"])
    sig = ("<ul>" + "".join(f"<li>{_e(x)}</li>" for x in m["signaler"]) + "</ul>") if m.get("signaler") else "<p class=dim>Ingen spesielle signaler.</p>"
    return (f"<h2>Markedet nå</h2><p class=dim style='margin-top:-4px'>Markedsboten følger det som drar hele børsen opp og ned. "
            f"Mye av Oslo Børs følger oljeprisen.</p><div class=boks><table><tr class=dim><td></td><td class=num>Nå</td>"
            f"<td class=num>1 uke</td><td class=num>1 mnd</td></tr>{rader}</table>{sig}</div>")


def lag_notater(kalender):
    bok = td.notatbok()
    aktive = [(n, x) for n, xs in bok.items() for x in xs if x.get("aktiv", True)]
    kal = [(n, k) for n, k in kalender.items() if k and k != "–"]
    if not aktive and not kal:
        return ""
    nb = "".join(f"<tr><td><b>{_e(n)}</b></td><td class=dim>{_e(x['dato'])}</td><td>{_e(x['tekst'])}</td>"
                 f"<td class=dim>{_e(x.get('folg_opp') or '')}</td></tr>" for n, x in sorted(aktive, key=lambda y: y[1]["dato"], reverse=True))
    kh = "".join(f"<li><b>{_e(n)}</b>: {_e(k)}</li>" for n, k in kal)
    return (f"<h2>Notatboka og kalenderen</h2><p class=dim style='margin-top:-4px'>Notatboka er teamets hukommelse: viktige saker "
            f"(f.eks. en test som feilet og en ny som kommer) huskes til de er avgjort, ikke bare én uke.</p><div class=boks>"
            + (f"<table><tr class=dim><td>Aksje</td><td>Skrevet</td><td>Notat</td><td>Følg opp</td></tr>{nb}</table>" if nb else "<p class=dim>Ingen åpne saker i notatboka.</p>")
            + (f"<h5 class=ov>Kommende hendelser for aksjene vi eier</h5><ul>{kh}</ul>" if kh else "") + "</div>")


ANB_NO = {"strong_buy": "Sterkt kjøp", "buy": "Kjøp", "hold": "Hold", "underperform": "Svakere enn markedet",
          "sell": "Selg", "none": "–"}


def _tall(x, d=1):
    return f"{x:,.{d}f}".replace(",", " ").replace(".", ",") if x is not None else "–"


def lag_kursmaal(rader, margin):
    """Tabell: kurs nå, analytikernes kursmål (snitt, lav–høy), oppside, anbefaling og «kjøp under»-kurs."""
    if not rader:
        return ""
    tr = []
    for r in rader:
        status = "<span class='tag kjøp'>SKAL KJØPE</span>" if r.get("status") == "SKAL KJØPE" else "<span class=tag>EIER</span>"
        navn = (f"<td class=klikk onclick=\"vis('{_e(r['aksje'])}')\"><b>{_e(r['aksje'])}</b> <span class=pil>›</span>"
                f"<br><span class=dim>{_e(r.get('selskap'))}</span><br>{status}</td>")
        if not (r.get("snitt") and r.get("kurs")):
            tr.append(f"<tr>{navn}<td colspan=5 class=dim>Ingen analytikere med kursmål hos Yahoo for denne aksjen.</td></tr>")
            continue
        v = _e(r.get("valuta"))
        opp = r["oppside"]
        under = r["kjop_under"]
        billig = r["kurs"] <= under
        tr.append(
            f"<tr>{navn}<td class=num>{_tall(r['kurs'])} {v}</td>"
            f"<td class=num><b>{_tall(r['snitt'])} {v}</b><br><span class=dim>{_tall(r.get('lav'))}–{_tall(r.get('hoy'))} · "
            f"{_e(r.get('antall') or '?')} analytikere</span></td>"
            f"<td class='num {'opp' if opp >= 0 else 'ned'}'>{opp:+.0%}</td>"
            f"<td>{_e(ANB_NO.get(r.get('anbefaling'), r.get('anbefaling') or '–'))}</td>"
            f"<td class=num><b>{_tall(under)} {v}</b><br><span class='{'opp' if billig else 'dim'}'>"
            f"{'kursen er under nå ✓' if billig else 'kursen er over nå'}</span></td></tr>")
    return (f"<h2>Analytikernes kursmål</h2><p class=dim style='margin-top:-4px'>Kursmål = hvor analytikerne tror kursen er om ca. 12 måneder. "
            f"«Kjøp under» er vår egen tommelfingerregel: kursen der det er minst {margin:.0%} oppside til analytikernes snitt-kursmål.</p>"
            f"<div class=boks><table><tr class=dim><td>Aksje</td><td class=num>Kurs nå</td><td class=num>Kursmål (snitt)</td>"
            f"<td class=num>Oppside</td><td>Anbefaling</td><td class=num>Kjøp under ca.</td></tr>{''.join(tr)}</table>"
            f"<p class=dim>Kilde: Yahoo Finance. Kursmål er meninger, ikke en garanti.</p></div>")


def _e(x):
    return html.escape(str(x)) if x not in (None, "") else ""


def _liste(xs):
    xs = [x for x in (xs or []) if x]
    return "<ul>" + "".join(f"<li>{_e(x)}</li>" for x in xs) + "</ul>" if xs else "<p class=dim>–</p>"


def _pct_chip(navn, v):
    if not v:
        return ""
    kl = "p" if str(v).startswith("+") else ("n" if str(v).startswith("-") else "")
    return f"<span class='chip {kl}'>{navn} {_e(v)}</span>"


def _dagtekst(d):
    try:
        dd = date.fromisoformat(d)
        dager = (dd - date.today()).days
        mnd = ["jan", "feb", "mar", "apr", "mai", "jun", "jul", "aug", "sep", "okt", "nov", "des"][dd.month - 1]
        når = "i dag" if dager == 0 else (f"om {dager} dager" if dager > 0 else f"for {-dager} dager siden")
        return f"{dd.day}. {mnd} {dd.year} ({når})"
    except Exception:
        return d


def sak_html(s):
    h = s.get("handling", "")
    kurs = s.get("kurs", {}) or {}
    sc = s.get("score", {}) or {}
    chips = "".join([_pct_chip("1 uke", kurs.get("uke")), _pct_chip("1 mnd", kurs.get("maaned")),
                     _pct_chip("3 mnd", kurs.get("tre_mnd")), _pct_chip("1 år", kurs.get("aar")),
                     _pct_chip("fra toppen", kurs.get("fra_topp"))])
    poeng = (f"<span class=chip>Pris {sc.get('pris', 0):+}</span><span class=chip>Risiko {sc.get('risiko', 0):+}</span>"
             f"<span class=chip>Nyheter {sc.get('nyheter', 0):+}</span>"
             + (f"<span class=chip>Analytiker: {_e(sc.get('analytiker'))} ({_e(sc.get('sikkerhet'))}/5)</span>" if sc.get("analytiker") else ""))
    prat = "".join(f"<div class=replikk><div class=hvem>{_e(r.get('bot'))}</div><div class=boble>{_e(r.get('sier'))}</div></div>"
                   for r in (s.get("diskusjon") or []))
    kal = []
    if s.get("rapport"):
        kal.append(f"<b>Neste kvartalsrapport:</b> {_e(_dagtekst(s['rapport']))}")
    if s.get("utbytte_ex"):
        kal.append(f"<b>Siste/neste utbyttedato (ex):</b> {_e(_dagtekst(s['utbytte_ex']))}")
    kal_html = ("<div class=kal>" + "<br>".join(kal) + "</div>") if kal else ""
    lenke = f" · <a href='{_e(s['hjemmeside'])}' target=_blank rel=noopener>nettside</a>" if s.get("hjemmeside") else ""
    andel = f" · {_e(s.get('andel'))} av porteføljen" if s.get("andel") else ""
    return f"""<div class=sak id="sak-{_e(s.get('aksje'))}">
<div class=motehode><h4><span class='tag {h.lower()}'>{_e(h)}</span> {_e(s.get('selskap') or s.get('aksje'))}</h4>
<span class=dim>{_e(s.get('aksje'))} · {_e(s.get('marked'))} · {_e(s.get('bransje'))}{andel}{lenke}</span></div>
<div class=kort>{_e(s.get('kort'))}</div>
<div class=under>{_e(s.get('om'))}</div>
<div class=tall-rad>{chips}</div><div class=tall-rad>{poeng}</div>
<h5>Hva har skjedd</h5>{_liste(s.get('skjedd'))}
<h5>Diskusjonen i teamet</h5><div class=prat>{prat or "<p class=dim>–</p>"}</div>
<div class=to><div><h5>{'Hvorfor det kan være et godt kjøp' if h != 'SELG' else 'Hvorfor teamet solgte'}</h5>{_liste(s.get('hvorfor'))}</div>
<div><h5>Hva kan gå galt</h5>{_liste(s.get('risiko'))}</div></div>
<h5>Kommende hendelser</h5>{kal_html}{_liste(s.get('kommende'))}
</div>"""


def lag_moter(moter_json, moter_txt):
    if not moter_json and not moter_txt:
        return "<p class=dim>Ingen møter ennå.</p>"
    ut = []
    for n, m in enumerate(moter_json):
        saker = m.get("saker") or {}
        handler = m.get("handler") or []
        overskrift = ", ".join(f"{h['handling']} {h['aksje']}" for h in handler) or "Ingen endringer"
        risiko = "; ".join(m.get("risikosjef") or []) or "Godkjente alt."
        mk = "; ".join(m.get("marked") or [])
        adv = "".join(f"<li><b>{_e(x['aksje'])}</b> <span class='chip {'n' if x['risiko'] >= 4 else ''}'>risiko {x['risiko']}/5</span> {_e(x['mot'])}</li>"
                      for x in (m.get("advokat") or []))
        nyheter = "".join(f"<li><b>{_e(x['aksje'])}</b> {x['score']:+} – {_e(x['kort'])}</li>" for x in (m.get("nyheter") or [])[:12])
        mot = "".join(f"<li><b>{_e(x['aksje'])}</b> <span class=chip>egen: {_e(x.get('egen'))}</span> "
                      f"<span class=chip>analytikerne: {_e(x.get('analytikerne') or '–')}</span> "
                      f"<span class='chip {'n' if x.get('endret') else ''}'>{'endret til ' if x.get('endret') else 'holdt fast: '}{_e(x.get('endelig'))}</span> "
                      f"{_e(x.get('hvorfor'))}</li>" for x in (m.get("mot_analytikerne") or []))
        innhold = f"""<div class=forvalter><b>Forvalteren:</b> {_e(m.get('kommentar')) or '–'}<br>
<span class=dim><b>Risikosjefen:</b> {_e(risiko)}</span>{f"<br><span class=dim><b>Markedsboten:</b> {_e(mk)}</span>" if mk else ""}</div>
{''.join(sak_html(s) for s in saker.values())}
{'<details><summary>Djevelens advokat: argumentene mot kjøpene</summary><ul>' + adv + '</ul></details>' if adv else ''}
{'<details><summary>Teamet mot analytikerne: der egen research er uenig med meglerhusene</summary><ul>' + mot + '</ul></details>' if mot else ''}
{'<details><summary>Hva nyhetsboten fant om andre aksjer</summary><ul>' + nyheter + '</ul></details>' if nyheter else ''}"""
        tittel = f"<h3>Møte {_e(_dagtekst(m.get('dato', '')).split(' (')[0])}</h3><span class=dim>{_e(overskrift)}</span>"
        if n == 0:
            ut.append(f"<div class=mote><div class=motehode>{tittel}</div>{innhold}</div>")
        else:
            ut.append(f"<details class='mote boks'><summary><div class=motehode style='display:inline-flex'>{tittel}</div></summary>{innhold}</details>")
    if not moter_json:
        ut += [f"<details class=boks><summary>{m.stem}</summary><pre>{html.escape(m.read_text(encoding='utf-8'))}</pre></details>"
               for m in moter_txt]
    return "".join(ut)
