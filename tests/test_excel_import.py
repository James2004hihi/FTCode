"""Tests af import af produkter fra en Excel-fil (.xlsx)."""

# datetime bruges til at lægge en rigtig Excel-dato i en celle
from datetime import datetime
# BytesIO gør en projektmappe i hukommelsen til bytes, der kan uploades
from io import BytesIO

# Workbook bygger Excel-filer i testene; load_workbook læser skabelonen
from openpyxl import Workbook, load_workbook
# pytest giver fixtures
import pytest
# TestClient kalder API'et uden at starte en server
from fastapi.testclient import TestClient

# Selve applikationen
from app.main import app

# MIME-typen for Excel-filer
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Giver en TestClient med en frisk database for hver test."""
    # Egen SQLite-fil for testen
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    # Product Tool fejler aldrig i testene
    monkeypatch.setenv("PRODUCT_TOOL_FAILURE_RATE", "0")
    # Start appen
    with TestClient(app) as test_client:
        # Giv klienten til testen
        yield test_client


def make_xlsx(rows: list[list]) -> bytes:
    """Bygger en Excel-fil i hukommelsen ud fra en liste af rækker."""
    # Ny projektmappe
    workbook = Workbook()
    # Skriv rækkerne i første ark
    for row in rows:
        # Tilføj rækken
        workbook.active.append(row)
    # Gem til bytes
    buffer = BytesIO()
    # Skriv filen
    workbook.save(buffer)
    # Returnér bytes
    return buffer.getvalue()


def upload(client, content: bytes, user: str = "anna.pc"):
    """Uploader en fil til import-endpointet."""
    # Send som formular med fil og brugernavn
    return client.post("/products/import", files={"file": ("produkter.xlsx", content, XLSX)}, data={"registered_by": user})


def test_excel_raekker_fordeles_paa_felterne(client):
    """Danske overskrifter, tal-celler og stykliste bliver til de rigtige felter."""
    # Fil med danske overskrifter; SKU og toldkode er tal, som Excel ofte gemmer dem
    content = make_xlsx([
        # Overskrifter (i anden rækkefølge end skabelonen, og en ukendt kolonne)
        ["Navn", "SKU", "Leverandør", "Oprindelsesland", "Toldkode", "Stykliste", "Kommentar"],
        # Komplet produkt
        ["Græskarlampe", 1000201, "SUP-NINGBO-01", "cn", 94054990, "Plastik:120:g | LED:1:pcs", "ignoreres"],
        # Produkt uden toldkode -> skal markeres som manglende information
        ["Guirlande", "1000202", "SUP-NINGBO-01", "CN", None, "Papir:80,5:g", None],
        # Tom række springes over
        [None, None, None, None, None, None, None],
    ])
    # Upload filen
    response = upload(client, content)
    # Svaret er OK
    assert response.status_code == 200
    # Læs resultatet
    result = response.json()
    # To oprettet, ingen fejl
    assert (result["created"], result["failed"]) == (2, 0)
    # Den ukendte kolonne nævnes
    assert result["ignored_columns"] == ["Kommentar"]
    # Find det første produkt
    first = client.get(f"/products/{result['rows'][0]['product_id']}").json()
    # Felterne er fordelt rigtigt (land med store bogstaver, tal som tekst)
    assert (first["sku"], first["name"], first["origin_country"], first["customs_code"]) == ("1000201", "Græskarlampe", "CN", "94054990")
    # Styklisten har to linjer
    assert [line["material"] for line in first["bom"]] == ["Plastik", "LED"]
    # Det komplette produkt er valideret og synkroniseret
    assert first["validation_status"] == "VALID"
    # Det andet produkt mangler toldkode
    second = client.get(f"/products/{result['rows'][1]['product_id']}").json()
    # Status og manglende felt
    assert second["validation_status"] == "INVALID" and second["missing_fields"] == ["customs_code"]
    # Komma som decimaltegn virker
    assert second["bom"][0]["quantity"] == 80.5


def test_fejl_i_en_raekke_stopper_ikke_de_andre(client):
    """Dubletter og ugyldige rækker får en fejl; gyldige rækker oprettes alligevel."""
    # Fil med blandede rækker
    content = make_xlsx([
        # Engelske overskrifter virker også
        ["sku", "supplier_id", "name", "bom", "deadline"],
        # Gyldig
        ["1000301", "SUP-A", "Lampe", "Plastik:1:g", datetime(2030, 1, 31)],
        # Samme SKU igen -> dublet
        ["1000301", "SUP-A", "Lampe igen", None, None],
        # Forkert SKU
        ["12AB", "SUP-A", "Forkert", None, None],
        # Forkert stykliste-format
        ["1000302", "SUP-A", "Forkert BOM", "Plastik-120-g", None],
        # Ugyldig enhed
        ["1000303", "SUP-A", "Forkert enhed", "Plastik:1:tons", None],
        # Leverandør mangler
        ["1000304", None, "Ingen leverandør", None, None],
    ])
    # Upload
    result = upload(client, content).json()
    # Én oprettet, fem fejl
    assert (result["created"], result["failed"]) == (1, 5)
    # Status for hver række i rækkefølge
    assert [r["status"] for r in result["rows"]] == ["oprettet"] + ["fejl"] * 5
    # Rækkenumrene passer med Excel (overskrift er række 1)
    assert [r["row"] for r in result["rows"]] == [2, 3, 4, 5, 6, 7]
    # Deadline fra Excel-datoen er gemt som slutningen af dagen i dansk tid
    product = client.get(f"/products/{result['rows'][0]['product_id']}").json()
    # 31. januar 2030 kl. 23:59:59 +01:00
    assert product["edit_deadline"].startswith("2030-01-31T23:59:59")


def test_forkert_fil_og_manglende_kolonner_giver_400(client):
    """En fil der ikke er Excel, eller mangler SKU/Leverandør, afvises samlet."""
    # Ikke en Excel-fil
    assert upload(client, b"dette er ikke excel").status_code == 400
    # Excel-fil uden Leverandør-kolonne
    response = upload(client, make_xlsx([["SKU", "Navn"], ["1000401", "Lampe"]]))
    # Afvist med forklaring
    assert response.status_code == 400 and "supplier_id" in response.json()["detail"]
    # Intet er oprettet
    assert client.get("/products").json() == []


def test_skabelonen_kan_hentes_og_indlaeses(client):
    """Skabelonen har de rigtige overskrifter, og dens eksempelrække kan indlæses direkte."""
    # Hent skabelonen
    response = client.get("/products/import/template")
    # Det er en Excel-fil
    assert response.status_code == 200 and response.headers["content-type"] == XLSX
    # Læs overskrifterne
    header = [c.value for c in next(load_workbook(BytesIO(response.content)).active.iter_rows(max_row=1))]
    # SKU og Leverandør er med
    assert header[:2] == ["SKU", "Leverandør"]
    # Upload skabelonen uændret
    result = upload(client, response.content).json()
    # Eksempelrækken oprettes
    assert (result["created"], result["failed"]) == (1, 0)
