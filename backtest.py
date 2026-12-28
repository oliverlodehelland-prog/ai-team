"""BACKTEST – kjører REGEL-TEAMET (samme regler som i dag, uten AI) gjennom de siste årene med ekte kurser.

Svarer på: Hadde strategien fungert før, også i 2022 da børsene falt? Og hjelper det å gi aksjer
som svinger mye mindre andel (volatilitetsvekting)?

Realistisk:
  - teamet bestemmer ut fra gårsdagens sluttkurser og handler til dagens åpningskurs
  - kurtasje, valuta og spread på hver handel (samme som i dag)
  - penger som ikke står i aksjer er vanlige kontanter (rente bare hvis BRUK_RENTEKONTO er slått på i multibot.py)
  - filteret bruker bare data som fantes den dagen

Ikke perfekt:
  - aksjelista er laget i dag, så selskaper som gikk konkurs eller ble kjøpt opp er ikke med (testen blir litt for snill)
  - AI-teamet kan ikke testes slik, for AI-en «vet» allerede hva som skjedde i disse årene
"""
from __future__ import annotations

import json
import time
from datetime import date

import multibot as mb

FIL = mb.MAPPE / "backtest.json"


class Port:
    def __init__(self, navn, vol_vekt):
        self.navn, self.vol_vekt = navn, vol_vekt
        self.kontanter, self.rentefond, self.antall = mb.STARTKAPITAL, 0.0, {}
        self.kostnader, self.handler, self.renter, self.verdier = 0.0, 0, 0.0, []

    def verdi(self, i, kurs):
        return self.kontanter + self.rentefond + sum(n * (kurs[t][i] or 0) for t, n in self.antall.items())

    def handle(self, t, belop, pris):
        kost = mb.handelskostnad(mb.AKSJER[t][1], belop)
        self.antall[t] = self.antall.get(t, 0) + belop / pris
        self.kontanter -= belop + kost
        self.kostnader += kost
        self.handler += 1
        if abs(self.antall[t] * pris) < 1:
            del self.antall[t]

    def bytt(self, i, maal, kurs, brems=False):
        # pengene på rentekontoen kan brukes samme dag
        self.kontanter += self.rentefond
        self.rentefond = 0.0
        total = self.verdi(i, kurs) * 0.99
        for t in list(self.antall):
            if t not in maal and kurs[t][i]:
                self.handle(t, -self.antall[t] * kurs[t][i], kurs[t][i])
        for t, andel in maal.items():
            if not kurs[t][i]:
                continue
            naa = self.antall.get(t, 0) * kurs[t][i]
            diff = total * andel - naa
            if t not in self.antall or mb.skal_justeres(diff, total * andel, total, brems):
                self.handle(t, diff, kurs[t][i])

    def rente(self, i, kurs, dato, dager):
        """Renter på rentekontoen, og flytt kontanter over bufferen dit."""
        if self.rentefond > 0 and dager > 0:
            r = self.rentefond * ((1 + mb.rente_aar(dato)) ** (dager / 365) - 1)
            self.rentefond += r
            self.renter += r
        buffer = mb.KONTANT_BUFFER * self.verdi(i, kurs)
        if self.kontanter > buffer:
            self.rentefond += self.kontanter - buffer
            self.kontanter = buffer


def _stat(verdier, datoer):
    aar = max(len(verdier) / 252, 0.01)
    topp, maks_fall = verdier[0], 0.0
    for v in verdier:
        topp = max(topp, v)
        maks_fall = min(maks_fall, v / topp - 1)
    per_aar = {}
    for k, d in enumerate(datoer):
        per_aar.setdefault(d[:4], [verdier[k], verdier[k]])[1] = verdier[k]
    # avkastning per år regnes fra slutten av året før
    aarstall, forrige = {}, verdier[0]
    for a in sorted(per_aar):
        aarstall[a] = per_aar[a][1] / forrige - 1
        forrige = per_aar[a][1]
    return {"slutt": verdier[-1], "totalt": verdier[-1] / verdier[0] - 1,
            "per_aar_snitt": (verdier[-1] / verdier[0]) ** (1 / aar) - 1,
            "verste_fall": maks_fall, "aar": aarstall}


def kjor(datoer, serier, kurs_nok, oms_nok, osebx, verden_nok, verden_usd, apning_nok):
    start = time.time()
    s_i = next(i for i, d in enumerate(datoer) if i >= 260 and osebx[i] and verden_nok[i])
    porter = [Port("Regel-teamet, likt 10 % per aksje", False), Port("Regel-teamet, mindre i urolige aksjer", True)]
    for i in range(s_i, len(datoer)):
        j = i - 1
        dager = (date.fromisoformat(datoer[i]) - date.fromisoformat(datoer[j])).days
        univers, _ = mb.filteret(j, serier, kurs_nok, oms_nok)
        pris, mom, trend = mb.prisboten(j, univers, kurs_nok)
        risiko = mb.risikoboten({t: univers[t] for t in pris})
        analyse = mb.analytikeren(pris, risiko, mom)
        vu = [x for x in verden_usd[j - 199: j + 1] if x]
        verden_over = verden_usd[j] > mb.snitt(vu)
        for p in porter:
            valgt, andel, _ = mb.forvalter_og_risikosjef(analyse, set(p.antall), verden_over)
            if valgt:
                if p.vol_vekt:
                    vekt = mb.vol_vekter(valgt, univers)
                else:
                    vekt = {t: mb.MAKS_ANDEL for t in valgt}
                tot = sum(vekt.values())
                if tot > andel:
                    vekt = {t: a * andel / tot for t, a in vekt.items()}
            else:
                vekt = {}
            if set(vekt) != set(p.antall) or any(abs(p.antall.get(t, 0) * (apning_nok[t][i] or 0) -
                                                   vekt[t] * p.verdi(i, apning_nok)) > 0.25 * vekt[t] * p.verdi(i, apning_nok)
                                               for t in vekt):
                p.bytt(i, vekt, apning_nok, andel < 1)
            p.rente(i, kurs_nok, datoer[i], dager)
            p.verdier.append(p.verdi(i, kurs_nok))
    d = datoer[s_i:]
    osebx_v = [mb.STARTKAPITAL * osebx[i] / osebx[s_i] for i in range(s_i, len(datoer))]
    klp_v = [mb.STARTKAPITAL * verden_nok[i] / verden_nok[s_i] for i in range(s_i, len(datoer))]
    rader = [{"navn": p.navn, **_stat(p.verdier, d), "handler": p.handler, "kostnader": p.kostnader, "renter": p.renter}
             for p in porter]
    rader += [{"navn": "OSEBX (indeksfond)", **_stat(osebx_v, d)}, {"navn": "KLP AksjeGlobal", **_stat(klp_v, d)}]
    steg = max(1, len(d) // 260)   # ca. én verdi per uke til grafen
    graf = {"datoer": d[::steg], "serier": {p.navn: [round(x) for x in p.verdier[::steg]] for p in porter}}
    graf["serier"]["OSEBX"] = [round(x) for x in osebx_v[::steg]]
    graf["serier"]["KLP AksjeGlobal"] = [round(x) for x in klp_v[::steg]]
    ut = {"laget": date.today().isoformat(), "fra": d[0], "til": d[-1], "rader": rader, "graf": graf,
          "kjoretid": round(time.time() - start)}
    FIL.write_text(json.dumps(ut, ensure_ascii=False))
    return ut


def kjor_lang():
    """Henter 10 år med kurser (så 2022 er med) og kjører testen. Tar et par minutter."""
    return kjor(*mb.last_data("10y"))


def trenger_ny():
    try:
        d = json.loads(FIL.read_text())
        return (date.today() - date.fromisoformat(d["laget"])).days >= 7
    except Exception:
        return True


def tekst(ut):
    L = [f"TEST PÅ GAMLE KURSER ({ut['fra']} → {ut['til']}), regel-teamet uten AI:"]
    for r in sorted(ut["rader"], key=lambda r: -r["slutt"]):
        L.append(f"  {r['navn']:42}{r['totalt']:+8.1%} totalt  {r['per_aar_snitt']:+6.1%}/år  verste fall {r['verste_fall']:+.0%}  "
                 + " ".join(f"{a}:{v:+.0%}" for a, v in r["aar"].items()))
    return "\n".join(L)
