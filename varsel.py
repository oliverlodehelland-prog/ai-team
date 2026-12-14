"""Varsler på mobil (ntfy-appen) og på Macen når AI-teamet bestemmer noe."""
from __future__ import annotations

import secrets
import subprocess
import sys
from pathlib import Path
from urllib.request import Request, urlopen

MAPPE = Path(__file__).resolve().parent
KANAL_FIL = MAPPE / "varsel_kanal.txt"


def kanal():
    """Hemmelig kanalnavn. Alle som abonnerer på det i ntfy-appen, får varslene."""
    import os
    if os.environ.get("NTFY_KANAL"):          # på serveren ligger kanalnavnet som en hemmelighet
        return os.environ["NTFY_KANAL"].strip()
    if not KANAL_FIL.exists():
        KANAL_FIL.write_text("helland-multibot-" + secrets.token_hex(6))
    return KANAL_FIL.read_text().strip()


def send(tittel, tekst, viktig=False, ssl_ctx=None):
    try:
        import json
        body = json.dumps({"topic": kanal(), "title": tittel, "message": tekst,
                           "priority": 4 if viktig else 3, "tags": ["chart_with_upwards_trend"]}).encode()
        req = Request("https://ntfy.sh/", data=body, headers={"Content-Type": "application/json"})
        urlopen(req, timeout=15, context=ssl_ctx).read()
    except Exception as e:
        print(f"(fikk ikke sendt mobilvarsel: {e})")
    if sys.platform == "darwin":
        t = tekst.replace('"', "'")[:200]
        h = tittel.replace('"', "'")
        subprocess.run(["osascript", "-e", f'display notification "{t}" with title "{h}"'], check=False)
