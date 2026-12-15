"""REST API for Product Information Management.

API'et er en "primær adapter": det oversætter HTTP-kald til commands og
sender dem til handlers. Der er ingen forretningslogik her.
Efter hver ændring startes outbox-relay'en i baggrunden, så events
(fx validering og synkronisering) behandles automatisk.
"""

# datetime bruges til redigeringsdeadline
from datetime import datetime
# Any bruges til værdier af vilkårlig type
from typing import Any

# FastAPI-byggeklodser
from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, Request, Response, UploadFile
# Pydantic bruges til at beskrive og validere JSON-input
from pydantic import BaseModel, Field

# Container-typen
from app.bootstrap import Container
# Commands
from app.pim.application.commands import ChangeProductData, DeleteProductData, RegisterProductData
# Systemer
from app.pim.domain.value_objects import SyncSystem
# Forretningsfejl (fx dublet-SKU), som fanges pr. række ved Excel-import
from app.pim.domain.errors import DomainError
# Læsning af Excel-filer og skabelonen
from app.pim.infrastructure.excel_import import ExcelFileError, build_template, read_products_from_excel

# Router samler alle PIM-endpoints under /products
router = APIRouter(prefix="/products", tags=["Product Information Management"])


def _container(request: Request) -> Container:
    """Henter containeren, som main.py har lagt på app'en ved opstart."""
    # app.state er et sted hvor man kan gemme fælles objekter
    return request.app.state.container


# ----------------------------------------------------------------------
# Input-modeller (hvad klienten skal sende)
# ----------------------------------------------------------------------
class BomLineIn(BaseModel):
    """Én BOM-linje i input."""

    # Materiale, fx "Plastik"
    material: str = Field(examples=["Plastik"])
    # Mængde, fx 120
    quantity: float = Field(examples=[120])
    # Enhed, fx "g"
    unit: str = Field(examples=["g"])


class RegisterProductIn(BaseModel):
    """Input til at registrere et produkt."""

    # SKU (7 cifre)
    sku: str = Field(examples=["1000001"])
    # Leverandør
    supplier_id: str = Field(examples=["SUP-NINGBO-01"])
    # Hvem der registrerer (i en rigtig løsning kommer det fra login)
    registered_by: str = Field(examples=["anna.pc"])
    # Navn (valgfrit)
    name: str | None = Field(default=None, examples=["Halloween græskarlampe"])
    # Land (valgfrit)
    origin_country: str | None = Field(default=None, examples=["CN"])
    # Toldkode (valgfri)
    customs_code: str | None = Field(default=None, examples=["94054990"])
    # Stykliste
    bom: list[BomLineIn] = Field(default_factory=list)
    # Deadline (valgfri)
    edit_deadline: datetime | None = None


class ChangeProductIn(BaseModel):
    """Input til at ændre et felt."""

    # Felt der ændres
    field: str = Field(examples=["customs_code"])
    # Ny værdi (tekst, eller liste af BOM-linjer hvis field = "bom")
    value: Any = Field(examples=["94054990"])
    # Hvem
    changed_by: str = Field(examples=["anna.pc"])
    # Hvorfor
    reason: str = Field(examples=["Leverandøren har sendt korrekt toldkode"])
    # Udvidede rettigheder (i en rigtig løsning afgøres det af brugerens rolle)
    has_extended_rights: bool = False


class DeleteProductIn(BaseModel):
    """Input til at slette et fejlregistreret produkt."""

    # Hvem der sletter
    deleted_by: str = Field(examples=["anna.pc"])
    # Hvorfor
    reason: str = Field(examples=["Registreret med forkert SKU"])
    # Udvidede rettigheder (må slette efter deadline)
    has_extended_rights: bool = False


class SyncIn(BaseModel):
    """Input til manuel synkronisering."""

    # Systemer der skal synkroniseres til; tom = alle
    systems: list[SyncSystem] = Field(default_factory=list)


# ----------------------------------------------------------------------
# Endpoints
# ----------------------------------------------------------------------
@router.post("", status_code=201)
def register_product(body: RegisterProductIn, request: Request, background: BackgroundTasks) -> dict:
    """Use case: Register product data (valideres og synkroniseres automatisk bagefter)."""
    # Hent containeren
    c = _container(request)
    # Lav command og send til handleren
    product_id = c.register.handle(
        RegisterProductData(
            # SKU
            sku=body.sku,
            # Leverandør
            supplier_id=body.supplier_id,
            # Hvem
            registered_by=body.registered_by,
            # Navn
            name=body.name,
            # Land
            origin_country=body.origin_country,
            # Toldkode
            customs_code=body.customs_code,
            # Stykliste som dictionaries
            bom=[l.model_dump() for l in body.bom],
            # Deadline
            edit_deadline=body.edit_deadline,
        )
    )
    # Kør outbox-relay'en efter svaret er sendt (validering -> synkronisering)
    background.add_task(c.relay.publish_pending)
    # Returnér id
    return {"product_id": product_id}


@router.get("")
def list_products(request: Request) -> list[dict]:
    """Oversigt over alle produkter."""
    # Hent via queries
    return _container(request).queries.list_products()


@router.get("/{product_id}")
def get_product(product_id: str, request: Request) -> dict:
    """Ét produkt med status."""
    # Hent via queries
    return _container(request).queries.get_product(product_id)


@router.patch("/{product_id}")
def change_product(product_id: str, body: ChangeProductIn, request: Request, background: BackgroundTasks) -> dict:
    """Use case: Change product data (registreres i ændringsloggen og valideres igen)."""
    # Hent containeren
    c = _container(request)
    # Lav command og send til handleren
    c.change.handle(
        ChangeProductData(
            # Produkt
            product_id=product_id,
            # Felt
            field=body.field,
            # Værdi
            value=body.value,
            # Hvem
            changed_by=body.changed_by,
            # Hvorfor
            reason=body.reason,
            # Rettigheder
            has_extended_rights=body.has_extended_rights,
        )
    )
    # Kør relay'en i baggrunden
    background.add_task(c.relay.publish_pending)
    # Kvittering
    return {"status": "changed"}


@router.delete("/{product_id}")
def delete_product(product_id: str, body: DeleteProductIn, request: Request, background: BackgroundTasks) -> dict:
    """Use case: Delete product data (et produkt der er registreret ved en fejl).

    Fjernes også fra AX og Product Tool, og leverandøranmodninger om produktet slettes.
    Hvem, hvornår og hvorfor gemmes i eventet ProductDataDeleted og vises på dashboardet.
    """
    # Hent containeren
    c = _container(request)
    # Lav command og send til handleren
    c.delete.handle(
        DeleteProductData(
            # Produkt
            product_id=product_id,
            # Hvem
            deleted_by=body.deleted_by,
            # Hvorfor
            reason=body.reason,
            # Rettigheder
            has_extended_rights=body.has_extended_rights,
        )
    )
    # Kør relay'en i baggrunden (rydder op i AX, Product Tool og Supplier Collaboration)
    background.add_task(c.relay.publish_pending)
    # Kvittering
    return {"status": "deleted"}


@router.post("/{product_id}/validate")
def validate_product(product_id: str, request: Request, background: BackgroundTasks) -> dict:
    """Use case: Validate product data (manuelt)."""
    # Hent containeren
    c = _container(request)
    # Validér
    missing = c.validate.handle(product_id)
    # Kør relay'en i baggrunden
    background.add_task(c.relay.publish_pending)
    # Returnér resultat
    return {"valid": not missing, "missing_fields": missing}


@router.post("/{product_id}/sync")
def sync_product(product_id: str, body: SyncIn, request: Request, background: BackgroundTasks) -> dict:
    """Use case: Sync product data (manuelt, fx efter fejl)."""
    # Hent containeren
    c = _container(request)
    # Synkronisér (tom liste betyder alle systemer)
    c.sync.handle(product_id, systems=body.systems or None)
    # Kør relay'en i baggrunden
    background.add_task(c.relay.publish_pending)
    # Returnér den nye status
    return c.queries.get_product(product_id)["sync_status"]


@router.get("/{product_id}/changelog")
def get_change_log(product_id: str, request: Request) -> list[dict]:
    """Use case: View change history - hvem har ændret hvad, hvornår og hvorfor."""
    # Hent via queries
    return _container(request).queries.get_change_log(product_id)


# MIME-typen for Excel-filer (.xlsx)
XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.post("/import")
async def import_products_from_excel(
    request: Request,
    background: BackgroundTasks,
    # Excel-filen der uploades
    file: UploadFile = File(..., description="Excel-fil (.xlsx). Første række er overskrifter, fx SKU, Leverandør, Navn, Oprindelsesland, Toldkode, Stykliste"),
    # Hvem der indlæser filen (gemmes som registered_by på hvert produkt)
    registered_by: str = Form(..., examples=["anna.pc"]),
) -> dict:
    """Use case: Indlæs produkter fra en Excel-fil. Hver række registreres som et produkt."""
    # Læs filen (højst lidt over grænsen, så en kæmpe fil ikke fylder hukommelsen)
    content = await file.read(5 * 1024 * 1024 + 1)
    # Lav rækkerne om til commands
    try:
        # Læs og fordel kolonnerne på felterne
        parsed = read_products_from_excel(content, registered_by.strip() or "excel-import")
    # Filen kan ikke bruges som helhed
    except ExcelFileError as error:
        # 400 Bad Request med forklaringen
        raise HTTPException(status_code=400, detail=str(error)) from None
    # Hent containeren
    c = _container(request)
    # Resultat pr. række
    results = []
    # Gå de læste rækker igennem
    for row in parsed.rows:
        # Rækken kunne ikke læses
        if row.command is None:
            # Notér fejlen
            results.append({"row": row.row_number, "sku": row.sku, "status": "fejl", "error": row.error})
            # Næste række
            continue
        # Prøv at registrere produktet; én fejl stopper ikke resten
        try:
            # Send command til handleren (samme regler som ved registrering i formularen)
            product_id = c.register.handle(row.command)
            # Notér at produktet blev oprettet
            results.append({"row": row.row_number, "sku": row.sku, "status": "oprettet", "product_id": product_id})
        # Forretningsregel brudt (fx SKU findes allerede, ugyldig enhed)
        except (DomainError, ValueError) as error:
            # Notér fejlen
            results.append({"row": row.row_number, "sku": row.sku, "status": "fejl", "error": str(error)})
    # Kør outbox-relay'en efter svaret, så de nye produkter valideres og synkroniseres
    background.add_task(c.relay.publish_pending)
    # Opsummering og detaljer
    return {
        # Antal oprettede produkter
        "created": sum(1 for r in results if r["status"] == "oprettet"),
        # Antal rækker med fejl
        "failed": sum(1 for r in results if r["status"] == "fejl"),
        # Overskrifter der ikke blev genkendt
        "ignored_columns": parsed.ignored_columns,
        # Resultat pr. række
        "rows": results,
    }


@router.get("/import/template")
def download_import_template() -> Response:
    """Henter en tom Excel-skabelon med de rigtige kolonner og én eksempelrække."""
    # Send skabelonen som fil, der downloades
    return Response(
        # Filens indhold
        content=build_template(),
        # Excel-typen
        media_type=XLSX_MEDIA_TYPE,
        # Fortæl browseren at den skal gemmes med et filnavn
        headers={"Content-Disposition": 'attachment; filename="pim_import_skabelon.xlsx"'},
    )
