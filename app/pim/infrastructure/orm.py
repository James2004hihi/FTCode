"""Databasetabeller for PIM-modulet (datamodellen / ERD).

Ét Product-aggregat gemmes i fire tabeller:
  pim_product            - selve produktet
  pim_bom_line           - styklistens linjer (value object BomLine)
  pim_sync_status        - status pr. system (value object SyncStatus)
  pim_change_log_entry   - ændringsloggen (entitet ChangeLogEntry)

Alle tabeller har præfikset 'pim_', så PIM-modulets data er adskilt fra
andre moduler. I PostgreSQL svarer det til et eget schema pr. context.
Domæneklasserne kender IKKE til disse tabeller - repository'et oversætter.
"""

# Kolonnetyper og fremmednøgler fra SQLAlchemy
from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
# Mapped/mapped_column definerer kolonner; relationship forbinder tabeller
from sqlalchemy.orm import Mapped, mapped_column, relationship

# Fælles basisklasse for tabeller
from app.shared.database import Base


class ProductRow(Base):
    """Tabellen pim_product."""

    # Tabellens navn
    __tablename__ = "pim_product"

    # Primærnøgle: produktets id (UUID som tekst)
    product_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    # SKU - unique=True betyder at databasen også afviser dubletter (ekstra sikkerhed)
    sku: Mapped[str] = mapped_column(String(20), unique=True, nullable=False, index=True)
    # Produktnavn (må være tomt indtil valideret)
    name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # Leverandørens id
    supplier_id: Mapped[str] = mapped_column(String(50), nullable=False)
    # Oprindelsesland
    origin_country: Mapped[str | None] = mapped_column(String(2), nullable=True)
    # Toldkode
    customs_code: Mapped[str | None] = mapped_column(String(10), nullable=True)
    # Redigeringsdeadline
    edit_deadline: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False)
    # Valideringsstatus som tekst ("PENDING", "VALIDATED", "FAILED")
    validation_status: Mapped[str] = mapped_column(String(20), nullable=False)
    # Manglende felter gemt som kommasepareret tekst, fx "name,bom"
    missing_fields: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    # Versionsnummer til optimistisk låsning: hvis to brugere gemmer samtidig, afvises den sidste
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    # Relation til BOM-linjerne; delete-orphan sletter linjer der fjernes fra listen
    bom_lines: Mapped[list["BomLineRow"]] = relationship(cascade="all, delete-orphan", order_by="BomLineRow.position")
    # Relation til synkroniseringsstatus
    sync_statuses: Mapped[list["SyncStatusRow"]] = relationship(cascade="all, delete-orphan")
    # Relation til ændringsloggen, sorteret efter tidspunkt
    change_log: Mapped[list["ChangeLogEntryRow"]] = relationship(cascade="all, delete-orphan", order_by="ChangeLogEntryRow.changed_at")

    # Fortæl SQLAlchemy at 'version' skal bruges til optimistisk låsning
    __mapper_args__ = {"version_id_col": version}


class BomLineRow(Base):
    """Tabellen pim_bom_line."""

    # Tabellens navn
    __tablename__ = "pim_bom_line"

    # Fortløbende id
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # Fremmednøgle til produktet
    product_id: Mapped[str] = mapped_column(ForeignKey("pim_product.product_id"), nullable=False)
    # Linjens placering i listen (så rækkefølgen bevares)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    # Materiale
    material: Mapped[str] = mapped_column(String(100), nullable=False)
    # Mængde
    quantity: Mapped[float] = mapped_column(Float, nullable=False)
    # Enhed
    unit: Mapped[str] = mapped_column(String(10), nullable=False)


class SyncStatusRow(Base):
    """Tabellen pim_sync_status. Sammensat unik nøgle: ét produkt har én status pr. system."""

    # Tabellens navn
    __tablename__ = "pim_sync_status"
    # Hvert produkt må kun have én række pr. system
    __table_args__ = (UniqueConstraint("product_id", "system"),)

    # Fortløbende id
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # Fremmednøgle til produktet
    product_id: Mapped[str] = mapped_column(ForeignKey("pim_product.product_id"), nullable=False)
    # System ("AX" eller "PRODUCT_TOOL")
    system: Mapped[str] = mapped_column(String(20), nullable=False)
    # Status ("NOT_SYNCED", "SUCCEEDED", "FAILED")
    state: Mapped[str] = mapped_column(String(20), nullable=False)
    # Seneste forsøg
    last_attempt_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Antal fejl i træk
    failed_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Seneste fejlbesked
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class ChangeLogEntryRow(Base):
    """Tabellen pim_change_log_entry - rækker tilføjes, men ændres eller slettes aldrig."""

    # Tabellens navn
    __tablename__ = "pim_change_log_entry"

    # Ændringens id
    entry_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    # Fremmednøgle til produktet
    product_id: Mapped[str] = mapped_column(ForeignKey("pim_product.product_id"), nullable=False)
    # Hvem
    changed_by: Mapped[str] = mapped_column(String(100), nullable=False)
    # Hvornår
    changed_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False)
    # Hvilket felt
    changed_field: Mapped[str] = mapped_column(String(50), nullable=False)
    # Gammel værdi
    old_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Ny værdi
    new_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Årsag
    reason: Mapped[str] = mapped_column(Text, nullable=False)
