"""Indlæser eksempeldata gennem det KØRENDE API (lokalt i Docker eller i Azure).

Forskel fra import_eksempeldata.py: Her går data gennem API'et, så produkterne også
synkroniseres til de simulerede AX- og Product Tool-systemer i den kørende server.
Scriptet bruger kun Pythons standardbibliotek, så det kan køres alle steder (fx Azure Cloud Shell).

Kør fra projektmappen:
    python3 scripts/seed_via_api.py                                   (lokalt, http://localhost:8000)
    python3 scripts/seed_via_api.py https://<app-navn>.azurewebsites.net   (i Azure)
"""

# Gør det muligt at bruge nye type-hints (fx dict | None) på ældre Python-versioner
from __future__ import annotations

# csv læser CSV-filen
import csv
# json bruges til at sende og modtage data
import json
# sys giver adgang til argumenter fra kommandolinjen
import sys
# time bruges til at vente
import time
# urllib sender HTTP-kald uden ekstra pakker
import urllib.error
import urllib.request
# Path finder CSV-filen uafhængigt af styresystem
from pathlib import Path

# Stien til CSV-filen
CSV_PATH = Path(__file__).resolve().parent.parent / "data" / "eksempel_produkter.csv"
# Skiftende brugere, så ændringsloggen ser realistisk ud
USERS = ["anna.pc", "mikkel.pc", "sara.pc", "jonas.pc"]
# Rettelser af ufuldstændige produkter, så ændringsloggen får indhold: (sku, felt, værdi, bruger, årsag)
FIXES = [
    ("1000004", "origin_country", "CN", "anna.pc", "Leverandøren har bekræftet oprindelsesland"),
    ("1000015", "customs_code", "85076000", "mikkel.pc", "Toldkode modtaget fra leverandør på mail"),
    ("1000021", "origin_country", "CN", "sara.pc", "Oprindelsesland fundet på følgeseddel"),
    ("1000008", "name", "Krus med kat 350 ml", "jonas.pc", "Størrelse tilføjet til navnet efter ønske fra marketing"),
    ("1000025", "bom", [{"material": "Keramik", "quantity": 380, "unit": "g"}], "anna.pc",
     "Vægt rettet efter ny prøve fra leverandør"),
]


def call(base_url: str, method: str, path: str, body: dict | None = None) -> tuple[int, object]:
    """Sender ét HTTP-kald og returnerer (statuskode, JSON-svar)."""
    # Lav body om til bytes, hvis der er en
    data = json.dumps(body).encode("utf-8") if body is not None else None
    # Byg requesten
    request = urllib.request.Request(base_url + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
    # Send og læs svaret (fejlkoder som 409 kommer som HTTPError)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"null")


def wait_until_ready(base_url: str) -> None:
    """Venter på at API'et svarer (en Azure-app kan tage et par minutter om at starte)."""
    for attempt in range(40):
        try:
            if call(base_url, "GET", "/health")[0] == 200:
                return
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            pass
        print(f"Venter på at API'et starter ... ({attempt + 1})")
        time.sleep(10)
    raise SystemExit("API'et svarede ikke. Tjek loggen i Azure-portalen.")


def parse_bom(text: str) -> list[dict]:
    """Laver 'Plastik:120:g|LED:1:pcs' om til en liste af BOM-linjer."""
    lines = []
    for part in filter(None, text.split("|")):
        material, quantity, unit = part.split(":")
        lines.append({"material": material, "quantity": float(quantity), "unit": unit})
    return lines


def main() -> None:
    # API-adressen fra kommandolinjen, ellers lokal Docker
    base_url = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000").rstrip("/")
    wait_until_ready(base_url)
    # Registrér alle produkter fra CSV-filen
    with CSV_PATH.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f, delimiter=";"))
    for i, row in enumerate(rows):
        status, answer = call(base_url, "POST", "/products", {
            "sku": row["sku"], "supplier_id": row["supplier_id"], "registered_by": USERS[i % len(USERS)],
            "name": row["name"] or None, "origin_country": row["origin_country"] or None,
            "customs_code": row["customs_code"] or None, "bom": parse_bom(row["bom"]),
        })
        print(f"{row['sku']}: {status} {answer}")
    # Kør relay'en, så alt er valideret og synkroniseret, før vi retter
    call(base_url, "POST", "/outbox/relay")
    # Find produkt-id'er ud fra SKU
    ids = {p["sku"]: p["product_id"] for p in call(base_url, "GET", "/products")[1]}
    # Lav rettelserne
    for sku, field, value, user, reason in FIXES:
        if sku in ids:
            status, _ = call(base_url, "PATCH", f"/products/{ids[sku]}",
                             {"field": field, "value": value, "changed_by": user, "reason": reason})
            print(f"Rettet {sku} ({field}): {status}")
    # Kør relay'en igen og vis dashboardet
    call(base_url, "POST", "/outbox/relay")
    print(json.dumps(call(base_url, "GET", "/dashboard")[1], indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
