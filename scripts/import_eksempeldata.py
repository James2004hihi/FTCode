"""Importerer eksempeldata fra data/eksempel_produkter.csv.

CSV-filen kan åbnes og redigeres i Excel (semikolon-separeret).
Kolonnen 'bom' har formatet  materiale:mængde:enhed|materiale:mængde:enhed

Kør fra projektmappen:  python -m scripts.import_eksempeldata
"""

# csv bruges til at læse CSV-filen
import csv
# Path bruges til at finde filen uafhængigt af styresystem
from pathlib import Path

# Bygger applikationen
from app.bootstrap import build_container
# Command til registrering
from app.pim.application.commands import RegisterProductData
# Fejltype (fx dublet-SKU hvis scriptet køres to gange)
from app.pim.domain.errors import DomainError

# Stien til CSV-filen (mappen 'data' ved siden af 'scripts')
CSV_PATH = Path(__file__).resolve().parent.parent / "data" / "eksempel_produkter.csv"


def parse_bom(text: str) -> list[dict]:
    """Laver 'Plastik:120:g|LED:1:pcs' om til en liste af BOM-dictionaries."""
    # Tom tekst giver tom liste
    if not text:
        # Ingen linjer
        return []
    # Liste der fyldes op
    lines = []
    # Split ved | for at få hver linje
    for part in text.split("|"):
        # Split ved : for at få materiale, mængde og enhed
        material, quantity, unit = part.split(":")
        # Tilføj som dictionary
        lines.append({"material": material, "quantity": float(quantity), "unit": unit})
    # Returnér listen
    return lines


def main() -> None:
    """Læser CSV'en, registrerer hvert produkt og kører outbox-relay'en."""
    # Byg applikationen (samme database som API'et, styret af DATABASE_URL)
    container = build_container()
    # Åbn filen med UTF-8 (så æ, ø og å virker)
    with CSV_PATH.open(encoding="utf-8") as f:
        # Læs rækkerne som dictionaries med kolonnenavne som nøgler
        rows = list(csv.DictReader(f, delimiter=";"))
    # Gå rækkerne igennem
    for row in rows:
        # Forsøg at registrere
        try:
            # Send command til handleren
            product_id = container.register.handle(
                RegisterProductData(
                    # SKU
                    sku=row["sku"],
                    # Leverandør
                    supplier_id=row["supplier_id"],
                    # Hvem
                    registered_by="import-script",
                    # Navn (tom tekst -> None)
                    name=row["name"] or None,
                    # Land
                    origin_country=row["origin_country"] or None,
                    # Toldkode
                    customs_code=row["customs_code"] or None,
                    # Stykliste
                    bom=parse_bom(row["bom"]),
                )
            )
            # Skriv resultat
            print(f"Registreret {row['sku']} -> {product_id}")
        # Fejl skrives, men stopper ikke importen
        except DomainError as error:
            # Skriv fejl
            print(f"Sprunget over {row['sku']}: {error}")
    # Kør relay'en, så produkterne valideres og synkroniseres
    published = container.relay.publish_pending()
    # Skriv hvor mange events der blev behandlet
    print(f"Outbox: {published} events behandlet")
    # Skriv dashboardet ud som opsummering
    print(container.queries.dashboard())


# Kør main() når filen startes direkte
if __name__ == "__main__":
    # Start
    main()
