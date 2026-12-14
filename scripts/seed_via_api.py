"""Indlæser eksempeldata gennem det KØRENDE API (i Docker).

Forskel fra import_eksempeldata.py: Her går data gennem API'et, så produkterne også
synkroniseres til de simulerede AX- og Product Tool-systemer i den kørende server.
Scriptet bruger kun Pythons standardbibliotek, så det kan køres uden at installere noget ekstra.

Kør fra projektmappen:
    python3 scripts/seed_via_api.py                            (programmet på http://localhost:8000)
    python3 scripts/seed_via_api.py http://localhost:8100      (hvis programmet kører på en anden port)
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
# urllib.request sender selve forespørgslerne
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
        # Send forespørgslen og vent højst 60 sekunder på svar
        with urllib.request.urlopen(request, timeout=60) as response:
            # Returnér statuskoden og svaret omdannet fra JSON
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        # Returnér fejlkoden og fejlbeskeden omdannet fra JSON
        return error.code, json.loads(error.read() or b"null")


def wait_until_ready(base_url: str) -> None:
    """Venter på at API'et svarer (det kan tage lidt tid lige efter Docker er startet)."""
    # Prøv op til 40 gange (ca. 6-7 minutter i alt)
    for attempt in range(40):
        # Forsøg at kalde sundhedstjekket
        try:
            # Svarer API'et 200 (OK), er det klar
            if call(base_url, "GET", "/health")[0] == 200:
                # Stop med at vente
                return
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            # API'et er ikke klar endnu - prøv igen om lidt
            pass
        # Fortæl brugeren at vi venter
        print(f"Venter på at API'et starter ... ({attempt + 1})")
        # Vent 10 sekunder før næste forsøg
        time.sleep(10)
    # Giv op efter alle forsøg
    raise SystemExit("API'et svarede ikke. Tjek at Docker kører, og se loggen med: docker compose logs api")


def parse_bom(text: str) -> list[dict]:
    """Laver 'Plastik:120:g|LED:1:pcs' om til en liste af BOM-linjer."""
    # Tom liste, der fyldes op
    lines = []
    # Del teksten ved | og spring tomme dele over
    for part in filter(None, text.split("|")):
        # Del hver linje i materiale, mængde og enhed
        material, quantity, unit = part.split(":")
        # Tilføj linjen; mængden laves om til et tal
        lines.append({"material": material, "quantity": float(quantity), "unit": unit})
    # Returnér listen
    return lines


# Hovedprogrammet: indlæser produkter, laver rettelser og viser dashboardet
def main() -> None:
    # API-adressen fra kommandolinjen, ellers lokal Docker
    base_url = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000").rstrip("/")
    # Vent til API'et svarer
    wait_until_ready(base_url)
    # Registrér alle produkter fra CSV-filen
    with CSV_PATH.open(encoding="utf-8") as f:
        # Læs alle rækker (semikolon-separeret, som når filen åbnes i Excel)
        rows = list(csv.DictReader(f, delimiter=";"))
    # Gå rækkerne igennem; i er rækkens nummer
    for i, row in enumerate(rows):
        # Registrér produktet; tomme felter sendes som None, så valideringen opdager dem
        status, answer = call(base_url, "POST", "/products", {
            "sku": row["sku"], "supplier_id": row["supplier_id"], "registered_by": USERS[i % len(USERS)],
            "name": row["name"] or None, "origin_country": row["origin_country"] or None,
            "customs_code": row["customs_code"] or None, "bom": parse_bom(row["bom"]),
        })
        # Vis resultatet (201 = oprettet, 409 = SKU'en findes allerede)
        print(f"{row['sku']}: {status} {answer}")
    # Kør relay'en, så alt er valideret og synkroniseret, før vi retter
    call(base_url, "POST", "/outbox/relay")
    # Find produkt-id'er ud fra SKU
    ids = {p["sku"]: p["product_id"] for p in call(base_url, "GET", "/products")[1]}
    # Lav rettelserne
    for sku, field, value, user, reason in FIXES:
        # Kun hvis produktet findes
        if sku in ids:
            # Send rettelsen til API'et
            status, _ = call(base_url, "PATCH", f"/products/{ids[sku]}",
                             {"field": field, "value": value, "changed_by": user, "reason": reason})
            # Vis resultatet (200 = rettet)
            print(f"Rettet {sku} ({field}): {status}")
    # Kør relay'en igen og vis dashboardet
    call(base_url, "POST", "/outbox/relay")
    # Vis dashboardet pænt formateret
    print(json.dumps(call(base_url, "GET", "/dashboard")[1], indent=2, ensure_ascii=False))


# Kør kun main(), når filen startes direkte (ikke når den importeres)
if __name__ == "__main__":
    # Start programmet
    main()
