"""Commands - brugerens ønsker til systemet (blå sedler i Event Stormingen).

En command er en simpel datapakke. Den indeholder ingen logik; den sendes
til en handler, som udfører den.
"""

# dataclass laver automatisk __init__ ud fra felterne
from dataclasses import dataclass, field
# datetime bruges til redigeringsdeadline
from datetime import datetime


@dataclass(frozen=True)
class RegisterProductData:
    """Command: Registrér nye produktdata."""

    # Varenummer
    sku: str
    # Leverandørens id
    supplier_id: str
    # Hvem der registrerer
    registered_by: str
    # Produktnavn (valgfrit ved registrering)
    name: str | None = None
    # Oprindelsesland (valgfrit)
    origin_country: str | None = None
    # Toldkode (valgfri)
    customs_code: str | None = None
    # Stykliste som liste af dictionaries: {"material", "quantity", "unit"}
    bom: list[dict] = field(default_factory=list)
    # Redigeringsdeadline (valgfri; ellers 30 dage)
    edit_deadline: datetime | None = None


@dataclass(frozen=True)
class ChangeProductData:
    """Command: Ændr ét felt på et produkt."""

    # Produktets id
    product_id: str
    # Feltet der ændres
    field: str
    # Den nye værdi
    value: object
    # Hvem der ændrer
    changed_by: str
    # Hvorfor
    reason: str
    # Om brugeren har udvidede rettigheder (må ændre efter deadline)
    has_extended_rights: bool = False


@dataclass(frozen=True)
class DeleteProductData:
    """Command: Slet et produkt, der er registreret ved en fejl."""

    # Produktets id
    product_id: str
    # Hvem der sletter
    deleted_by: str
    # Hvorfor
    reason: str
    # Om brugeren har udvidede rettigheder (må slette efter deadline)
    has_extended_rights: bool = False
