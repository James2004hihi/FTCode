"""Domain events som Product-aggregatet udsender (beskeder om noget, der er sket)."""

# dataclass bruges til at definere eventsene kort
from dataclasses import dataclass

# Basisklassen med event_id og occurred_at
from app.shared.events import DomainEvent


# Alle events er frozen (kan ikke ændres) og kw_only (felter angives med navn)
@dataclass(frozen=True, kw_only=True)
class ProductDataRegistered(DomainEvent):
    """Et produkt er registreret. Lyttes på af ValidateProductDataHandler."""

    # Produktets id
    product_id: str
    # Produktets SKU
    sku: str
    # Hvem der registrerede det
    registered_by: str


@dataclass(frozen=True, kw_only=True)
class ProductDataValidated(DomainEvent):
    """Produktdata overholder reglerne. Lyttes på af SyncProductDataHandler."""

    # Produktets id
    product_id: str
    # Produktets SKU
    sku: str


@dataclass(frozen=True, kw_only=True)
class ValidationFailed(DomainEvent):
    """Valideringen fejlede. Lyttes på af Supplier Collaboration (leverandøropfølgning)."""

    # Produktets id
    product_id: str
    # Produktets SKU
    sku: str
    # Leverandøren der skal kontaktes
    supplier_id: str
    # De felter der mangler eller er forkerte
    missing_fields: tuple[str, ...]


@dataclass(frozen=True, kw_only=True)
class ProductDataSynced(DomainEvent):
    """Data er sendt til AX eller Product Tool. Bruges af dashboardet."""

    # Produktets id
    product_id: str
    # Hvilket system (AX eller PRODUCT_TOOL)
    system: str


@dataclass(frozen=True, kw_only=True)
class SyncFailed(DomainEvent):
    """Overførslen fejlede. Lyttes på af retry-politikken (nyt forsøg)."""

    # Produktets id
    product_id: str
    # Hvilket system der fejlede
    system: str
    # Fejlbeskeden
    reason: str
    # Antal fejlede forsøg i træk
    failed_attempts: int


@dataclass(frozen=True, kw_only=True)
class ProductDataDeleted(DomainEvent):
    """Et fejlregistreret produkt er slettet. Lyttes på af SyncProductDataHandler
    (fjerner det fra AX og Product Tool) og Supplier Collaboration (fjerner anmodninger).

    Eventet bliver liggende i outboxen, så man stadig kan se hvem der slettede hvad
    og hvorfor, selvom produktet og dets ændringslog er væk.
    """

    # Produktets id
    product_id: str
    # Produktets SKU
    sku: str
    # Navnet (så man kan se hvad der blev slettet)
    name: str | None
    # Leverandøren
    supplier_id: str
    # Hvem der slettede
    deleted_by: str
    # Hvorfor
    reason: str


@dataclass(frozen=True, kw_only=True)
class ProductDataChanged(DomainEvent):
    """En rettelse er registreret med bruger, tidspunkt og årsag. Udløser ny validering."""

    # Produktets id
    product_id: str
    # Det ændrede felt
    changed_field: str
    # Hvem der ændrede
    changed_by: str
    # Hvorfor
    reason: str
