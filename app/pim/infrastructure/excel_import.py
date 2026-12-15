"""Læser en Excel-fil (.xlsx) med produkter og fordeler kolonnerne ud på produktets felter.

Første række i første ark skal være overskrifter. Hver af de følgende rækker er ét produkt.
Overskrifterne må være på dansk eller engelsk (fx "Toldkode" eller "customs_code"), og store/små
bogstaver er ligegyldige. Kolonnen med styklisten har formatet

    materiale:mængde:enhed | materiale:mængde:enhed

fx "Plastik:120:g | LED:1:pcs". Linjer kan også stå på hver sin linje i cellen (Alt+Enter i Excel).
"""

# dataclass giver en simpel klasse til resultatet af én række
from dataclasses import dataclass, field
# date og datetime bruges til deadline-kolonnen
from datetime import date, datetime
# BytesIO gør de uploadede bytes til en "fil" i hukommelsen, som openpyxl kan læse
from io import BytesIO
# re bruges til at splitte styklisten
import re
# zipfile: en .xlsx-fil er en zip-fil, så en ødelagt fil giver BadZipFile
import zipfile

# openpyxl læser og skriver Excel-filer (bruger defusedxml automatisk, når den er installeret)
from openpyxl import Workbook, load_workbook
# Fejl som openpyxl kaster, når filen ikke er en gyldig Excel-fil
from openpyxl.utils.exceptions import InvalidFileException

# Command som hver række bliver lavet om til
from app.pim.application.commands import RegisterProductData
# Omregning fra en dato til slutningen af dagen i dansk tid (samme regel som i databasen)
from app.pim.infrastructure.repository import date_to_deadline

# Største tilladte filstørrelse (5 MB), så en kæmpe fil ikke kan lægge serveren ned
MAX_FILE_BYTES = 5 * 1024 * 1024
# Største antal produktrækker i én fil
MAX_ROWS = 5000

# Hvilke overskrifter der betyder hvilket felt (alle skrevet med små bogstaver)
HEADER_ALIASES = {
    # SKU / varenummer
    "sku": "sku", "varenummer": "sku", "varenr": "sku", "varenr.": "sku",
    # Leverandør
    "supplier_id": "supplier_id", "supplier": "supplier_id", "leverandør": "supplier_id", "leverandor": "supplier_id",
    # Produktnavn
    "name": "name", "navn": "name", "produktnavn": "name", "product_name": "name",
    # Oprindelsesland
    "origin_country": "origin_country", "oprindelsesland": "origin_country", "land": "origin_country",
    # Toldkode
    "customs_code": "customs_code", "toldkode": "customs_code", "hs_code": "customs_code", "hs-kode": "customs_code",
    # Stykliste
    "bom": "bom", "stykliste": "bom", "materialer": "bom",
    # Redigeringsdeadline
    "edit_deadline": "edit_deadline", "deadline": "edit_deadline", "redigeringsdeadline": "edit_deadline",
}
# Kolonner der skal findes i filen
REQUIRED_COLUMNS = ("sku", "supplier_id")
# Kolonnerne i skabelonen, i den rækkefølge de vises
TEMPLATE_HEADERS = ["SKU", "Leverandør", "Navn", "Oprindelsesland", "Toldkode", "Stykliste", "Redigeringsdeadline"]
# Et eksempel på en udfyldt række i skabelonen
TEMPLATE_EXAMPLE = ["1000101", "SUP-NINGBO-01", "Halloween græskarlampe", "CN", "94054990", "Plastik:120:g | LED:1:pcs", ""]


class ExcelFileError(ValueError):
    """Filen kan ikke læses som helhed (fx forkert filtype eller manglende kolonner)."""


@dataclass
class ParsedRow:
    """Resultatet af at læse én række: enten en command eller en fejlbesked."""

    # Rækkens nummer i Excel (overskriften er række 1)
    row_number: int
    # SKU som tekst (til visning, også når rækken fejler)
    sku: str | None
    # Command klar til registrering (None hvis rækken ikke kunne læses)
    command: RegisterProductData | None = None
    # Fejlbesked hvis rækken ikke kunne læses
    error: str | None = None


@dataclass
class ParsedFile:
    """Alle læste rækker og hvilke kolonner der blev genkendt eller ignoreret."""

    # De læste rækker
    rows: list[ParsedRow] = field(default_factory=list)
    # Overskrifter der ikke blev genkendt (de springes over)
    ignored_columns: list[str] = field(default_factory=list)


def _cell_text(value) -> str | None:
    """Gør en celleværdi til tekst. Tomme celler giver None."""
    # Tom celle
    if value is None:
        # Intet indhold
        return None
    # Hele tal gemt som kommatal i Excel (fx 1000001.0) skrives uden ".0"
    if isinstance(value, float) and value.is_integer():
        # Lav om til heltal
        value = int(value)
    # Lav om til tekst og fjern mellemrum i enderne
    text = str(value).strip()
    # Tom tekst behandles som tom celle
    return text or None


def _sku_text(value) -> str | None:
    """SKU som tekst. Excel fjerner foranstillede nuller fra tal, så de sættes på igen."""
    # Tal (int eller helt kommatal) fra Excel
    if isinstance(value, (int, float)) and not isinstance(value, bool) and float(value).is_integer():
        # Fyld op med nuller til 7 cifre (fx 12345 -> 0012345)
        return str(int(value)).zfill(7)
    # Ellers almindelig tekst
    return _cell_text(value)


def parse_bom(text: str | None) -> list[dict]:
    """Laver 'Plastik:120:g | LED:1:pcs' om til en liste af BOM-dictionaries."""
    # Tom celle giver tom stykliste
    if not text:
        # Ingen linjer
        return []
    # Liste der fyldes op
    lines = []
    # Split ved | eller linjeskift, og spring tomme stykker over
    for part in [p.strip() for p in re.split(r"[|\n]", text) if p.strip()]:
        # Split ved kolon i materiale, mængde og enhed
        pieces = [p.strip() for p in part.split(":")]
        # Der skal være præcis tre dele
        if len(pieces) != 3:
            # Forklar formatet
            raise ValueError(f"Styklistelinjen '{part}' skal have formatet materiale:mængde:enhed")
        # Pak delene ud
        material, quantity, unit = pieces
        # Mængden må skrives med komma som decimaltegn (dansk Excel)
        try:
            # Lav om til tal
            amount = float(quantity.replace(",", "."))
        # Ikke et tal
        except ValueError:
            # Forklar fejlen
            raise ValueError(f"Mængden '{quantity}' for '{material}' er ikke et tal") from None
        # Tilføj linjen (enheden med små bogstaver, fx "G" -> "g")
        lines.append({"material": material, "quantity": amount, "unit": unit.lower()})
    # Returnér listen
    return lines


def _deadline(value) -> datetime | None:
    """Deadline-kolonnen: en Excel-dato eller tekst som 2027-01-31. Tom giver standard (30 dage)."""
    # Tom celle
    if value is None or value == "":
        # Brug standarddeadline
        return None
    # Excel-dato kommer som datetime
    if isinstance(value, datetime):
        # Slutningen af dagen i dansk tid
        return date_to_deadline(value.date())
    # Ren dato
    if isinstance(value, date):
        # Slutningen af dagen i dansk tid
        return date_to_deadline(value)
    # Tekst: prøv både 2027-01-31 og 31-01-2027
    text = str(value).strip()
    # Prøv formaterne ét ad gangen
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%Y"):
        # Forsøg
        try:
            # Lykkes det, er det slutningen af dagen i dansk tid
            return date_to_deadline(datetime.strptime(text, fmt).date())
        # Prøv næste format
        except ValueError:
            # Videre
            continue
    # Intet format passede
    raise ValueError(f"Deadline '{text}' er ikke en dato (brug fx 2027-01-31)")


def read_products_from_excel(content: bytes, registered_by: str) -> ParsedFile:
    """Læser Excel-filens første ark og laver hver række om til en registrerings-command."""
    # For stor fil afvises med det samme
    if len(content) > MAX_FILE_BYTES:
        # Forklar grænsen
        raise ExcelFileError("Filen er for stor (højst 5 MB)")
    # Åbn filen; read_only er hurtigt og bruger lidt hukommelse, data_only giver formlernes resultater
    try:
        # Læs projektmappen fra bytes
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
    # Ikke en gyldig .xlsx-fil
    except (InvalidFileException, zipfile.BadZipFile, KeyError, OSError):
        # Forklar fejlen
        raise ExcelFileError("Filen kan ikke læses. Gem den som Excel-projektmappe (.xlsx) og prøv igen") from None
    # Sørg for at filen lukkes igen, uanset hvad der sker
    try:
        # Første (aktive) ark
        sheet = workbook.active
        # Alle rækker som værdier
        all_rows = sheet.iter_rows(values_only=True)
        # Første række er overskrifterne
        header = next(all_rows, None)
        # Tom fil
        if not header:
            # Forklar fejlen
            raise ExcelFileError("Arket er tomt. Første række skal være overskrifter")
        # Hvilket felt hver kolonne hører til (None = ignoreres)
        columns: list[str | None] = []
        # Resultat-objektet
        result = ParsedFile()
        # Gå overskrifterne igennem
        for title in header:
            # Overskriften som små bogstaver uden mellemrum i enderne
            key = (_cell_text(title) or "").lower()
            # Find feltet (eller None)
            column = HEADER_ALIASES.get(key)
            # Ukendt, men ikke tom, overskrift noteres
            if column is None and key:
                # Gem den oprindelige tekst
                result.ignored_columns.append(_cell_text(title))
            # Gem kolonnens felt
            columns.append(column)
        # Find påkrævede kolonner, der mangler
        missing = [name for name in REQUIRED_COLUMNS if name not in columns]
        # Mangler der nogen, kan filen ikke bruges
        if missing:
            # Forklar hvilke
            raise ExcelFileError(f"Filen mangler kolonnen/kolonnerne: {', '.join(missing)} (fx 'SKU' og 'Leverandør')")
        # Gå datarækkerne igennem; Excel-rækkenummer starter på 2
        for row_number, values in enumerate(all_rows, start=2):
            # Lav rækken om til felt -> værdi (første kolonne vinder ved dubletter)
            data: dict = {}
            # Gå cellerne igennem
            for column, value in zip(columns, values):
                # Kun genkendte kolonner, og kun første gang
                if column and column not in data:
                    # Gem værdien
                    data[column] = value
            # Helt tomme rækker springes over
            if all(_cell_text(v) is None for v in data.values()):
                # Næste række
                continue
            # For mange rækker
            if len(result.rows) >= MAX_ROWS:
                # Forklar grænsen
                raise ExcelFileError(f"Filen har for mange rækker (højst {MAX_ROWS})")
            # SKU til visning
            sku = _sku_text(data.get("sku"))
            # Prøv at lave rækken om til en command
            try:
                # Leverandøren skal være udfyldt
                supplier = _cell_text(data.get("supplier_id"))
                # SKU skal være udfyldt
                if not sku:
                    # Forklar fejlen
                    raise ValueError("SKU mangler")
                # Leverandør skal være udfyldt
                if not supplier:
                    # Forklar fejlen
                    raise ValueError("Leverandør mangler")
                # Landekoden med store bogstaver (fx "cn" -> "CN")
                country = _cell_text(data.get("origin_country"))
                # Byg command'en
                command = RegisterProductData(
                    # SKU
                    sku=sku,
                    # Leverandør
                    supplier_id=supplier,
                    # Hvem der indlæste filen
                    registered_by=registered_by,
                    # Navn
                    name=_cell_text(data.get("name")),
                    # Oprindelsesland
                    origin_country=country.upper() if country else None,
                    # Toldkode (tal fra Excel bliver til tekst)
                    customs_code=_cell_text(data.get("customs_code")),
                    # Stykliste
                    bom=parse_bom(_cell_text(data.get("bom"))),
                    # Deadline (None = standard)
                    edit_deadline=_deadline(data.get("edit_deadline")),
                )
                # Gem den læste række
                result.rows.append(ParsedRow(row_number=row_number, sku=sku, command=command))
            # Rækken kunne ikke læses
            except ValueError as error:
                # Gem fejlen for rækken; de andre rækker fortsætter
                result.rows.append(ParsedRow(row_number=row_number, sku=sku, error=str(error)))
        # Returnér resultatet
        return result
    # Luk altid filen
    finally:
        # Frigiv filen
        workbook.close()


def build_template() -> bytes:
    """Laver en tom Excel-skabelon med de rigtige overskrifter og én eksempelrække."""
    # Ny projektmappe
    workbook = Workbook()
    # Første ark
    sheet = workbook.active
    # Navngiv arket
    sheet.title = "Produkter"
    # Overskrifter
    sheet.append(TEMPLATE_HEADERS)
    # Eksempelrække
    sheet.append(TEMPLATE_EXAMPLE)
    # Gør alle celler til tekst-format, så Excel ikke fjerner nuller i SKU og toldkode
    for column in sheet.iter_cols(min_row=1, max_row=200, max_col=len(TEMPLATE_HEADERS)):
        # Hver celle i kolonnen
        for cell in column:
            # "@" er Excels tekstformat
            cell.number_format = "@"
    # Bredere kolonner, så teksten kan ses
    for letter, width in zip("ABCDEFG", (12, 20, 30, 16, 14, 40, 20)):
        # Sæt bredden
        sheet.column_dimensions[letter].width = width
    # Skriv til hukommelsen
    buffer = BytesIO()
    # Gem projektmappen
    workbook.save(buffer)
    # Returnér bytes
    return buffer.getvalue()
