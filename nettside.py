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


def lag(beholdning, kontanter, ai_kost_mnd, ai_kost_maks, handelskost, start, siste_mote, detaljer=None,
        ventende=None, besluttet=None, kursmaal=None, kjop_margin=0.15, marked=None, sjekk=None, hvorfor=None,
        kalender=None, rente=None, plan=None):
    """beholdning: liste med dict(navn, marked, bransje, andel, verdi)"""
    verdi = _les_csv(MAPPE / "ai_verdi.csv")
    logg = _les_csv(MAPPE / "ai_beslutninger.csv")
    mappe = MAPPE / "moter"
    moter = sorted(mappe.glob("mote_*.txt"), reverse=True)[:30] if mappe.exists() else []
    moter_json = []
    for f in sorted(mappe.glob("mote_*.json"), reverse=True)[:30] if mappe.exists() else []:
        try:
            moter_json.append(json.loads(f.read_text(encoding="utf-8")))
        except Exception:
            pass

    siste_kjop = {}
    for r in logg:
        if r["team"] == "AI-teamet" and r["handling"] == "KJØP":
            siste_kjop[r["aksje"]] = r
    sf = MAPPE / "saker.json"
    saker = json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else {}
    for b in beholdning:
        k = siste_kjop.get(b["navn"], {})
        b["kjopt"] = k.get("dato", "")
        b["hvorfor"] = saker.get(b["navn"], {}).get("kort") or k.get("begrunnelse", "")
        b["firma"] = saker.get(b["navn"], {}).get("selskap", "")

    siste = verdi[-1] if verdi else {}
    def pst(k):
        try:
            return float(siste[k]) / 300000 - 1
        except (KeyError, ValueError):
            return 0.0

    kort = [("AI-teamet", "ai"), ("Uten AI", "regel"), ("OSEBX", "osebx"), ("KLP AksjeGlobal", "klp")]
    kort += [(navn, k) for k, (navn, _, _) in mb.EKSTRA_INDEKSER.items() if siste.get(k)]
    kort_html = "".join(
        f'<div class="kort{" hoved" if k == "ai" else ""}"><div class="lbl">{n}</div>'
        f'<div class="tall">{float(siste.get(k, 300000)):,.0f} kr</div>'
        f'<div class="{"opp" if pst(k) >= 0 else "ned"}">{pst(k):+.1%}</div></div>'.replace(",", " ")
        for n, k in kort)

    rader = "".join(
        f"<tr class=klikk onclick=\"vis('{html.escape(b['navn'])}')\"><td><b>{html.escape(b['navn'])}</b> <span class=pil>›</span>"
        f"<br><span class=dim>{html.escape(b.get('firma') or '')}</span>"
        f"<br><span class=dim>{b['marked']} · {html.escape(b['bransje'])}</span></td>"
        f"<td class=num>{b['andel']:.0%}<br><span class=dim>{b['verdi']:,.0f} kr</span></td>"
        f"<td class='dim kjopt'>{html.escape(b['kjopt'])}</td><td class=hvorfor>{html.escape(b['hvorfor'])}</td></tr>".replace(",", " ")
        for b in sorted(beholdning, key=lambda x: -x["andel"])) or "<tr><td colspan=4>Bare kontanter</td></tr>"

    handler = "".join(
        f"<tr><td class=dim>{r['dato']}</td><td><span class='tag {r['handling'].lower()}'>{r['handling']}</span></td>"
        f"<td><b>{html.escape(r['aksje'])}</b></td><td class=hvorfor>{html.escape(r['begrunnelse'])}</td></tr>"
        for r in reversed([r for r in logg if r["team"] == "AI-teamet"][-60:]))

    mote_html = lag_moter(moter_json, moter)
    serie = {k: [float(r[k]) if r.get(k) else None for r in verdi] for k in ("ai", "regel", "osebx", "klp")}
    for k in mb.EKSTRA_INDEKSER:
        if any(r.get(k) for r in verdi):
            serie[k] = [float(r[k]) if r.get(k) else None for r in verdi]
    ekstra_navn = {k: n for k, (n, _, _) in mb.EKSTRA_INDEKSER.items() if k in serie}
    kursmaal_html = lag_kursmaal(kursmaal or [], kjop_margin)
    laering_html = lag_laering(hvorfor, sjekk or [])
    marked_html = lag_marked(marked or {})
    notat_html = lag_notater(kalender or {})
    backtest_html = lag_backtest()
    rente = rente or {}
    rente_tekst = (f" · På rentekonto: {kr(rente.get('fond', 0))} kr" + (f" (+ {kr(rente['paa_vei'])} kr på vei til kontoen)" if rente.get("paa_vei") else "")
                   + f" · Renter så langt: {kr(rente.get('renter', 0))} kr") if rente else ""
    datoer = [r["dato"] for r in verdi]

    cj = MAPPE / "chart.umd.min.js"   # grafbiblioteket legges inn i siden, så den virker uten internett
    chartjs = (f"<script>{cj.read_text(encoding='utf-8')}</script>" if cj.exists() else
               '<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>')
    ordre_html = lag_dagens_kort(verdi, logg, plan or [], besluttet)
    detalj_json = json.dumps(detaljer or {}, ensure_ascii=False).replace("</", "<\\/")
    side = f"""<!DOCTYPE html>
<html lang="no"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Helland AI-team</title>
{chartjs}
<style>
:root{{--bg:#f6f7f9;--kort:#fff;--tekst:#14171f;--dim:#6b7280;--linje:#e5e7eb;--opp:#0a7d4f;--ned:#c0392b;--aksent:#1f4fd8}}
@media(prefers-color-scheme:dark){{:root{{--bg:#0f1115;--kort:#181b22;--tekst:#e8eaed;--dim:#9aa0aa;--linje:#2a2e37;--opp:#3ecf8e;--ned:#ff6b6b;--aksent:#7aa2ff}}}}
*{{box-sizing:border-box}}body{{margin:0;font:15px/1.45 -apple-system,system-ui,sans-serif;background:var(--bg);color:var(--tekst)}}
main{{max-width:1000px;margin:auto;padding:20px 16px 60px}}h1{{font-size:22px;margin:0}}h2{{font-size:16px;margin:28px 0 10px}}
.dim{{color:var(--dim);font-size:13px}}.rad{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-top:16px}}
.kort{{background:var(--kort);border:1px solid var(--linje);border-radius:12px;padding:12px 14px}}.kort.hoved{{border-color:var(--aksent)}}
.lbl{{color:var(--dim);font-size:13px}}.tall{{font-size:20px;font-weight:600;font-variant-numeric:tabular-nums}}
.opp{{color:var(--opp);font-weight:600}}.ned{{color:var(--ned);font-weight:600}}
.boks{{background:var(--kort);border:1px solid var(--linje);border-radius:12px;padding:14px;overflow-x:auto}}
table{{width:100%;border-collapse:collapse}}td{{padding:8px 6px;border-top:1px solid var(--linje);vertical-align:top}}
.num{{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}}.hvorfor{{font-size:13px;min-width:220px}}
.tag{{font-size:12px;font-weight:600;padding:2px 7px;border-radius:6px;background:var(--linje)}}.tag.kjøp{{background:#d1f5e4;color:#075e3b}}
.tag.selg{{background:#fde2e0;color:#8f2219}}
.dk{{border-color:var(--aksent)}}.dk .dag{{font-size:18px;font-weight:600}}.dk .linje1{{margin:2px 0 4px}}
.dk h5{{margin:14px 0 4px;font-size:13px;text-transform:uppercase;letter-spacing:.04em;color:var(--dim)}}
.hrad{{display:grid;grid-template-columns:58px 1fr auto;gap:4px 10px;align-items:baseline;padding:8px 0;border-top:1px solid var(--linje)}}
.hrad .pris{{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}}.hrad .grunn{{grid-column:2/4;font-size:13px;color:var(--dim)}}
.ingen{{padding:8px 0;border-top:1px solid var(--linje)}}details{{border-top:1px solid var(--linje);padding:8px 0}}summary{{cursor:pointer;font-weight:600}}
@media(max-width:620px){{.kjopt{{display:none}}.hvorfor{{min-width:0}}td{{padding:7px 4px}}#handler td:first-child{{display:none}}}}
.mote{{margin-bottom:22px}}.motehode{{display:flex;justify-content:space-between;align-items:baseline;gap:10px;flex-wrap:wrap}}
.motehode h3{{margin:0;font-size:17px}}.forvalter{{background:var(--kort);border:1px solid var(--linje);border-left:4px solid var(--aksent);border-radius:10px;padding:10px 14px;margin:10px 0}}
.sak{{background:var(--kort);border:1px solid var(--linje);border-radius:14px;padding:16px;margin:12px 0}}
.sak h4{{margin:0;font-size:18px}}.sak .under{{color:var(--dim);font-size:13px;margin-top:2px}}
.sak .kort{{font-size:15.5px;margin:12px 0 6px;font-weight:500}}.sak h5{{margin:14px 0 6px;font-size:13px;text-transform:uppercase;letter-spacing:.04em;color:var(--dim)}}
.sak ul{{margin:0;padding-left:20px}}.sak li{{margin:3px 0}}
.tall-rad{{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}}.chip{{font-size:12.5px;padding:3px 9px;border-radius:999px;background:var(--bg);border:1px solid var(--linje);white-space:nowrap}}
.chip.p{{color:var(--opp)}}.chip.n{{color:var(--ned)}}
.prat{{display:grid;gap:8px}}.replikk{{display:grid;grid-template-columns:110px 1fr;gap:10px;align-items:start}}
.hvem{{font-size:12.5px;font-weight:600;padding:5px 8px;border-radius:8px;text-align:center;background:var(--bg);border:1px solid var(--linje)}}
.boble{{background:var(--bg);border-radius:10px;padding:7px 11px;font-size:14px}}
.to{{display:grid;grid-template-columns:1fr 1fr;gap:14px}}.kal{{background:var(--bg);border-radius:10px;padding:9px 12px}}
@media(max-width:620px){{.to{{grid-template-columns:1fr}}.replikk{{grid-template-columns:1fr}}.hvem{{justify-self:start}}}}
tr.klikk,td.klikk{{cursor:pointer}}tr.klikk:hover td{{background:var(--bg)}}.pil{{color:var(--dim)}}
#panel{{position:fixed;inset:0;background:rgba(0,0,0,.45);display:none;z-index:9;overflow-y:auto;padding:24px 12px}}
#panel .inn{{max-width:760px;margin:auto;background:var(--kort);border-radius:16px;padding:20px;border:1px solid var(--linje)}}
#panel .lukk{{float:right;border:0;background:var(--bg);color:var(--tekst);border-radius:999px;width:34px;height:34px;font-size:18px;cursor:pointer}}
.maal{{position:relative;height:38px;margin:26px 6px 8px}}.maal .linje{{position:absolute;top:16px;left:0;right:0;height:6px;border-radius:3px;background:var(--linje)}}
.maal .pkt{{position:absolute;top:8px;width:3px;height:22px;border-radius:2px}}.maal .lbl2{{position:absolute;top:-18px;font-size:11.5px;transform:translateX(-50%);white-space:nowrap}}
.rad2{{display:flex;justify-content:space-between;padding:5px 0;border-top:1px solid var(--linje);font-size:14px}}
.bidrag{{display:grid;grid-template-columns:90px 1fr 90px;gap:8px;align-items:center;font-size:14px;padding:3px 0}}.strek{{height:8px;background:var(--bg);border-radius:4px;overflow:hidden}}.strek i{{display:block;height:100%;border-radius:4px}}h5.ov{{margin:14px 0 6px;font-size:13px;text-transform:uppercase;letter-spacing:.04em;color:var(--dim)}}
pre{{white-space:pre-wrap;font:13px/1.5 ui-monospace,Menlo,monospace;margin:8px 0 0}}
</style></head><body><main>
<h1>Helland AI-team</h1>
<div class="dim">Paper trading med lekepenger · startet {start} med 300 000 kr per strategi · siste møte {siste_mote} ·
oppdatert {datetime.now():%d.%m.%Y kl. %H:%M}</div>
<div class="rad">{kort_html}</div>
{ordre_html}
<h2>Utvikling</h2><div class="boks"><div style="position:relative;height:300px"><canvas id="graf"></canvas></div></div>
{laering_html}{marked_html}{kursmaal_html}{notat_html}<h2>Dette eier AI-teamet nå</h2><p class="dim" style="margin-top:-4px">Trykk på en aksje for graf, selskap, eiere og kursmål.</p><div class="boks"><table>{rader}</table>
<p class="dim">Kontanter på konto: {kr(kontanter)} kr{rente_tekst} · Handelskostnader så langt: {kr(handelskost)} kr ·
AI-kostnad denne måneden: {ai_kost_mnd:.2f} av maks {ai_kost_maks:.0f} kr</p></div>
{f'<p class=dim>Penger som ikke står i aksjer, står på en rentekonto med ca. {str(round(rente.get("sats", 0) * 100, 1)).replace(".", ",")} % rente (anslag), og kan tas ut samme dag – slik familieselskapet gjør. Da er pengene alltid i arbeid, og teamet kan kjøpe med en gang, også når børsen har falt mye. Bare {rente.get("buffer", 0):.0%} står som vanlige kontanter.</p>' if rente else ""}
<h2>Møtene</h2>{mote_html}
{backtest_html}
<h2>Alle handler</h2><div class="boks"><table id="handler">{handler or '<tr><td class=dim>Ingen handler ennå.</td></tr>'}</table></div>
<p class="dim">Dette er en simulering. Ingen ekte penger er brukt, og resultater fra en test er ingen garanti for fremtiden.</p>
</main>
<script>
const d={json.dumps(datoer)},s={json.dumps(serie)},EN={json.dumps(ekstra_navn, ensure_ascii=False)};
const EF={{sp500:'#c0392b',nasdaq:'#16a085',acwi:'#2c3e50',europa:'#d4ac0d'}};
if(window.Chart&&d.length>1){{const f=getComputedStyle(document.body).color;
new Chart(document.getElementById('graf'),{{type:'line',data:{{labels:d,datasets:[
{{label:'AI-teamet',data:s.ai,borderColor:'#1f4fd8',borderWidth:2.5,pointRadius:0}},
{{label:'Uten AI',data:s.regel,borderColor:'#9b59b6',borderWidth:1.5,pointRadius:0}},
{{label:'OSEBX',data:s.osebx,borderColor:'#e67e22',borderWidth:1.5,pointRadius:0}},
{{label:'KLP AksjeGlobal',data:s.klp,borderColor:'#7f8c8d',borderWidth:1.5,pointRadius:0}},
...Object.keys(EN).map(k=>({{label:EN[k],data:s[k],borderColor:EF[k]||'#999',borderWidth:1.2,borderDash:[5,4],pointRadius:0,spanGaps:true}}))]}},
options:{{maintainAspectRatio:false,interaction:{{mode:'index',intersect:false}},plugins:{{legend:{{labels:{{color:f}}}}}},
scales:{{x:{{ticks:{{color:f,maxTicksLimit:6,maxRotation:0}}}},y:{{ticks:{{color:f}}}}}}}}}});}}
else{{document.getElementById('graf').outerHTML='<p class=dim>Grafen kommer når det er minst to dager med tall.</p>'}}
</script>
<div id="panel" onclick="if(event.target.id=='panel')lukk()"><div class="inn" id="panelinn"></div></div>
<script>const DET={detalj_json};</script>
<script>{detalj_js}</script>
</body></html>"""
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


def _antall(x):
    return f"{x:.0f}" if abs(x - round(x)) < 0.05 or x >= 10 else f"{x:.1f}".replace(".", ",")


def _handel_rad(h, ca=False):
    """Én linje: KJØP  DNB  78 stk à 316 kr = 24 700 kr  (+ kort grunn)."""
    tilde = "ca. " if ca else ""
    ekstra = {"alt": " (alt)", "juster": " (justert)"}.get(h.get("type"), "")
    pris = (f"{tilde}{_antall(h['antall'])} stk à {kr(h['kurs'])} kr<br><b>{'≈ ' if ca else ''}{kr(h['belop'])} kr</b>"
            if h.get("kurs") else "<span class=dim>pris ikke lagret</span>")
    return (f"<div class=hrad><span><span class='tag {h['handling'].lower()}'>{_e(h['handling'])}</span></span>"
            f"<span><a href=\"#\" onclick=\"vis('{_e(h['aksje'])}');return false\" style='color:inherit'><b>{_e(h['aksje'])}</b></a>{ekstra}</span>"
            f"<span class=pris>{pris}</span>"
            + (f"<span class=grunn>{_e(h['grunn'])}</span>" if h.get("grunn") else "") + "</div>")


def lag_dagens_kort(verdi, logg, plan, besluttet):
    """Kort og enkelt: hva skjer i dag – planlagte kjøp/salg, utførte handler med pris, og hvordan det gikk."""
    try:
        historikk = json.loads((MAPPE / "ai_handler.json").read_text(encoding="utf-8") or "[]")
    except Exception:
        historikk = []
    utfort = {x["dato"]: x["handler"] for x in historikk}
    # dager før prisene ble lagret: bruk loggen (uten pris)
    for r in logg:
        if r["team"] == "AI-teamet" and r["handling"] in ("KJØP", "SELG") and r["dato"] not in {x["dato"] for x in historikk}:
            utfort.setdefault(r["dato"], []).append({"aksje": r["aksje"], "handling": r["handling"],
                                                    "grunn": _kort(r.get("begrunnelse", ""))})
    # porteføljen
    if len(verdi) >= 1:
        siste = verdi[-1]
        v = float(siste["ai"])
        forrige = float(verdi[-2]["ai"]) if len(verdi) >= 2 else 300000
        dag = v - forrige
        port = (f"<div class=linje1>AI-teamet: <b>{kr(v)} kr</b> · {_dato_lang(siste['dato'])}: "
                f"<span class={'opp' if dag >= 0 else 'ned'}>{'+' if dag >= 0 else '−'}{kr(abs(dag))} kr ({_p(dag / forrige)})</span>"
                f" · siden start: <span class={'opp' if v >= 300000 else 'ned'}>{_p(v / 300000 - 1)}</span></div>")
    else:
        port = ""
    deler = []
    if plan:
        deler.append(f"<h5>Plan for i dag (bestemt i morgenmøtet {_e(_dato_lang(besluttet))})</h5>"
                     + "".join(_handel_rad(h, ca=True) for h in plan)
                     + "<p class=dim style='margin:6px 0 0'>Prisen er gårsdagens sluttkurs. Den ekte prisen blir åpningskursen, "
                       "og handelen vises under «utført» etter kveldskjøringen.</p>")
    if utfort:
        d = max(utfort)
        hs = utfort[d]
        kurt = sum(h.get("kurtasje", 0) for h in hs)
        deler.append(f"<h5>Siste handler · utført {_e(_dato_lang(d))} til åpningskurs</h5>"
                     + ("".join(_handel_rad(h) for h in hs) if hs else "<div class=ingen>Ingen kjøp eller salg.</div>")
                     + (f"<p class=dim style='margin:6px 0 0'>Kurtasje og valuta for disse: {kr(kurt)} kr.</p>" if kurt else ""))
        eldre = sorted((x for x in utfort if x != d), reverse=True)[:20]
        if eldre:
            deler.append("<details><summary>Tidligere dager</summary>" + "".join(
                f"<h5>{_e(_dato_lang(x))}</h5>" + ("".join(_handel_rad(h) for h in utfort[x]) or "<div class=ingen>Ingen kjøp eller salg.</div>")
                for x in eldre) + "</details>")
    idag = date.today()
    if not plan and not (utfort and max(utfort) == idag.isoformat()):
        tekst = ("Børsen er stengt i dag. Neste morgenmøte er mandag før børsen åpner." if idag.weekday() >= 5
                 else "Ingen nye kjøp eller salg i dag – teamet beholder porteføljen.")
        deler.insert(0, f"<h5>I dag</h5><div class=ingen>{tekst}</div>")
    return (f"<h2>Dagens kort</h2><div class='boks dk'><div class=dag>{_e(_dato_lang(date.today().isoformat())).capitalize()}</div>"
            f"{port}{''.join(deler)}<p class=dim style='margin:8px 0 0'>Priser i norske kroner (USA-aksjer er regnet om). Lekepenger – ikke et råd om å kjøpe eller selge.</p></div>")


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


detalj_js = r"""
let pgraf=null;
const pct=v=>v==null?'–':(v*100).toFixed(1).replace('.',',')+' %';
const tall=(v,d=0)=>v==null?'–':Number(v).toLocaleString('nb-NO',{maximumFractionDigits:d});
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const ANB={strong_buy:'Sterkt kjøp',buy:'Kjøp',hold:'Hold',underperform:'Svakere enn markedet',sell:'Selg',none:'–'};
function lukk(){document.getElementById('panel').style.display='none';if(pgraf){pgraf.destroy();pgraf=null}}
document.addEventListener('keydown',e=>{if(e.key==='Escape')lukk()});
function vis(navn){
  const d=DET[navn]; if(!d) return;
  const i=d.info||{}, km=i.kursmaal||{}, v=i.valuta||'';
  const naa=i.kurs_naa ?? d.kurs.filter(x=>x!=null).slice(-1)[0];
  const gyl=d.kurs.filter(x=>x!=null), forste=gyl[0], sist=gyl[gyl.length-1], endr=(forste&&sist)?sist/forste-1:null;
  let maal='<p class=dim>Yahoo har ingen kursmål for denne aksjen.</p>';
  if(km.snitt&&km.lav&&km.hoy&&naa){
    const lo=Math.min(km.lav,naa)*0.97, hi=Math.max(km.hoy,naa)*1.03, x=p=>((p-lo)/(hi-lo)*100).toFixed(1)+'%';
    const opp=km.snitt/naa-1;
    maal=`<div class=maal><div class=linje></div>
      <div class=pkt style="left:${x(km.lav)};background:var(--dim)"></div><div class=lbl2 style="left:${x(km.lav)}">lav ${tall(km.lav,1)}</div>
      <div class=pkt style="left:${x(km.hoy)};background:var(--dim)"></div><div class=lbl2 style="left:${x(km.hoy)}">høy ${tall(km.hoy,1)}</div>
      <div class=pkt style="left:${x(km.snitt)};background:var(--opp)"></div><div class=lbl2 style="left:${x(km.snitt)};top:32px;color:var(--opp)">snitt ${tall(km.snitt,1)}</div>
      <div class=pkt style="left:${x(naa)};background:var(--aksent);width:4px"></div><div class=lbl2 style="left:${x(naa)};top:32px;color:var(--aksent)">nå ${tall(naa,1)}</div></div>
      <p style="margin-top:28px">${tall(km.antall)} analytikere har et snitt-kursmål på <b>${tall(km.snitt,1)} ${esc(v)}</b>,
      altså <b class="${opp>=0?'opp':'ned'}">${opp>=0?'+':''}${pct(opp)}</b> fra kursen nå. Samlet anbefaling: <b>${esc(ANB[km.anbefaling]||km.anbefaling||'–')}</b>.</p>`;
  }
  const a=i.anbefalinger||{}, sumA=['strongBuy','buy','hold','sell','strongSell'].reduce((s,k)=>s+(a[k]||0),0);
  const fordeling=sumA?`<p class=dim>Fordeling: ${a.strongBuy||0} sterkt kjøp · ${a.buy||0} kjøp · ${a.hold||0} hold · ${a.sell||0} selg · ${a.strongSell||0} sterkt selg</p>`:'';
  const eiere=(i.eiere||[]).length?(i.eiere.map(e=>`<div class=rad2><span>${esc(e.navn)}</span><span>${pct(e.andel)}</span></div>`).join('')):'<p class=dim>Yahoo har ikke liste over største eiere for denne aksjen.</p>';
  const andeler=(i.innsidere_andel!=null||i.institusjoner_andel!=null)?`<p class=dim>Innsidere (ledelse/styre/storeiere) eier ${pct(i.innsidere_andel)}, fond og institusjoner ${pct(i.institusjoner_andel)}.</p>`:'';
  const sak=document.getElementById('sak-'+navn);
  document.getElementById('panelinn').innerHTML=`
    <button class=lukk onclick="lukk()">×</button>
    <h2 style="margin:0">${esc(i.navn||navn)}</h2>
    <div class=dim>${esc(navn)} · ${esc(d.marked)} · ${esc(d.bransje)}${i.hjemmeside?` · <a href="${esc(i.hjemmeside)}" target=_blank rel=noopener>nettside</a>`:''}</div>
    <div class=rad style="margin-top:12px">
      <div class=kort><div class=lbl>Kurs nå</div><div class=tall>${tall(naa,2)} ${esc(v)}</div><div class="${endr>=0?'opp':'ned'}">${endr==null?'':(endr>=0?'+':'')+pct(endr)} siste år</div></div>
      <div class=kort><div class=lbl>Kjøpt av teamet</div><div class=tall style="font-size:16px">${esc(d.kjopt||'–')}</div></div>
      <div class=kort><div class=lbl>Markedsverdi</div><div class=tall style="font-size:16px">${i.markedsverdi?tall(i.markedsverdi/1e9,1)+' mrd '+esc(v):'–'}</div></div>
      <div class=kort><div class=lbl>Neste rapport</div><div class=tall style="font-size:16px">${esc(i.rapport||'–')}</div></div>
    </div>
    <h2>Kursen siste år</h2><div style="position:relative;height:240px"><canvas id=pgraf></canvas></div>
    <h2>Om selskapet</h2><p>${esc(i.full_om||i.om||'Yahoo har ingen beskrivelse.')}</p>
    ${i.ansatte?`<p class=dim>Ansatte: ${tall(i.ansatte)}</p>`:''}
    <h2>Analytikernes kursmål</h2>${maal}${fordeling}
    <h2>Største eiere</h2>${andeler}${eiere}
    ${sak?`<p style="margin-top:18px"><a href="#sak-${esc(navn)}" onclick="lukk()">Les hvorfor teamet kjøpte ›</a></p>`:''}
    <p class=dim style="margin-top:14px">Kilde: Yahoo Finance. Kursmål er analytikernes meninger, ikke en garanti.</p>`;
  document.getElementById('panel').style.display='block';
  if(window.Chart){
    const f=getComputedStyle(document.body).color, ki=d.datoer.indexOf(d.kjopt);
    pgraf=new Chart(document.getElementById('pgraf'),{type:'line',data:{labels:d.datoer,datasets:[
      {label:navn,data:d.kurs,borderColor:'#1f4fd8',borderWidth:2,pointRadius:d.datoer.map((_,k)=>k===ki?6:0),pointBackgroundColor:'#0a7d4f',spanGaps:true},
      ...(km.snitt?[{label:'Kursmål snitt',data:d.datoer.map(()=>km.snitt),borderColor:'#0a7d4f',borderDash:[6,4],borderWidth:1.2,pointRadius:0}]:[])]},
      options:{maintainAspectRatio:false,interaction:{mode:'index',intersect:false},plugins:{legend:{labels:{color:f}}},
      scales:{x:{ticks:{color:f,maxTicksLimit:6,maxRotation:0}},y:{ticks:{color:f}}}}});
  }
}
"""
