"""Tabelbeskrivelser for PIM. De følger db/pim_schema.sql.

Tabellerne ligger i skemaet "pim" i PostgreSQL:
  pim.product            - selve produktet
  pim.bom_line           - styklistens linjer
  pim.sync_status        - status pr. system (AX og Product Tool)
  pim.validation_issue   - felter der mangler ved seneste validering
  pim.change_log_entry   - ændringsloggen (hvem, hvornår, hvad, hvorfor)
  pim.risk_assessment    - risikovurderinger fra ML-modellen

Skemafilen er den egentlige kilde til strukturen (den køres første gang programmet starter).
Disse klasser bruges til at læse og skrive rækkerne. I test-databasen (SQLite) oprettes tabellerne
direkte ud fra disse klasser.
"""

# Kolonnetyper og fremmednøgler fra SQLAlchemy
from sqlalchemy import JSON, Date, DateTime, ForeignKey, Integer, Numeric, String, Text
# JSONB er den rigtige JSON-type i PostgreSQL (i SQLite bruges almindelig JSON)
from sqlalchemy.dialects.postgresql import JSONB
# Mapped og mapped_column beskriver kolonnerne
from sqlalchemy.orm import Mapped, mapped_column
# Fælles basisklasse for tabeller, samt skemanavnet og UUID-kolonnetypen (defineret i database.py)
from app.shared.database import PIM_SCHEMA, UUID_COLUMN, Base


class ProductRow(Base):
    """Tabellen pim.product (aggregate root)."""

    # Tabellens navn
    __tablename__ = "product"
    # Tabellen ligger i skemaet pim
    __table_args__ = {"schema": PIM_SCHEMA}

    # Produktets id
    product_id: Mapped[str] = mapped_column(UUID_COLUMN, primary_key=True)
    # SKU (varenummer), unik
    sku: Mapped[str] = mapped_column(String(7), unique=True, nullable=False)
    # Leverandøren som UUID (se repository.py for hvordan leverandørkoden omregnes)
    supplier_id: Mapped[str] = mapped_column(UUID_COLUMN, nullable=False)
    # Produktnavn
    product_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # Oprindelsesland (to bogstaver)
    origin_country: Mapped[str | None] = mapped_column(String(2), nullable=True)
    # Toldkode (6-10 cifre)
    customs_code: Mapped[str | None] = mapped_column(String(10), nullable=True)
    # Valideringsstatus: NOT_VALIDATED, VALID eller INVALID
    validation_status: Mapped[str] = mapped_column(String(20), nullable=False)
    # Redigeringsdeadline (kun dato i skemaet)
    edit_deadline: Mapped[object] = mapped_column(Date, nullable=False)
    # Versionsnummer til optimistisk låsning
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    # Fortæl SQLAlchemy at 'version' skal bruges til optimistisk låsning
    __mapper_args__ = {"version_id_col": version}


class BomLineRow(Base):
    """Tabellen pim.bom_line: styklistens linjer."""

    # Tabellens navn
    __tablename__ = "bom_line"
    # Tabellen ligger i skemaet pim
    __table_args__ = {"schema": PIM_SCHEMA}

    # Produktet linjen hører til
    product_id: Mapped[str] = mapped_column(UUID_COLUMN, ForeignKey(f"{PIM_SCHEMA}.product.product_id", ondelete="CASCADE"), primary_key=True)
    # Linjens nummer (starter på 1); sammen med product_id unik
    line_no: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Materiale
    material: Mapped[str] = mapped_column(String(200), nullable=False)
    # Mængde (tal med 3 decimaler i databasen, tal i Python)
    quantity: Mapped[float] = mapped_column(Numeric(12, 3, asdecimal=False), nullable=False)
    # Enhed
    unit: Mapped[str] = mapped_column(String(10), nullable=False)


class SyncStatusRow(Base):
    """Tabellen pim.sync_status: én række pr. produkt og system."""

    # Tabellens navn
    __tablename__ = "sync_status"
    # Tabellen ligger i skemaet pim
    __table_args__ = {"schema": PIM_SCHEMA}

    # Produktet
    product_id: Mapped[str] = mapped_column(UUID_COLUMN, ForeignKey(f"{PIM_SCHEMA}.product.product_id", ondelete="CASCADE"), primary_key=True)
    # Systemet: AX eller PRODUCT_TOOL
    system: Mapped[str] = mapped_column(String(20), primary_key=True)
    # Status: PENDING, SUCCEEDED eller FAILED
    state: Mapped[str] = mapped_column(String(20), nullable=False)
    # Seneste forsøg
    last_attempt_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Antal fejl i træk (tilføjet i forhold til skemafilen)
    failed_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Seneste fejlbesked (tilføjet i forhold til skemafilen)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class ValidationIssueRow(Base):
    """Tabellen pim.validation_issue: de felter der mangler ved seneste validering."""

    # Tabellens navn
    __tablename__ = "validation_issue"
    # Tabellen ligger i skemaet pim
    __table_args__ = {"schema": PIM_SCHEMA}

    # Produktet
    product_id: Mapped[str] = mapped_column(UUID_COLUMN, ForeignKey(f"{PIM_SCHEMA}.product.product_id", ondelete="CASCADE"), primary_key=True)
    # Feltets navn, fx "customs_code"
    field_name: Mapped[str] = mapped_column(String(50), primary_key=True)
    # Årsagen: MISSING (mangler) eller INVALID (ugyldig)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)


class ChangeLogEntryRow(Base):
    """Tabellen pim.change_log_entry: rækker tilføjes, men ændres eller slettes ikke."""

    # Tabellens navn
    __tablename__ = "change_log_entry"
    # Tabellen ligger i skemaet pim
    __table_args__ = {"schema": PIM_SCHEMA}

    # Ændringens id
    entry_id: Mapped[str] = mapped_column(UUID_COLUMN, primary_key=True)
    # Produktet ændringen hører til
    product_id: Mapped[str] = mapped_column(UUID_COLUMN, ForeignKey(f"{PIM_SCHEMA}.product.product_id", ondelete="CASCADE"), nullable=False)
    # Hvem
    changed_by: Mapped[str] = mapped_column(String(100), nullable=False)
    # Hvornår
    changed_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False)
    # Hvilket felt
    changed_field: Mapped[str] = mapped_column(String(50), nullable=False)
    # Værdien før (tom hvis den ikke fandtes)
    old_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Værdien efter
    new_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Årsag
    reason: Mapped[str] = mapped_column(Text, nullable=False)


class RiskAssessmentRow(Base):
    """Tabellen pim.risk_assessment: én række pr. risikovurdering (aggregatet RiskAssessment)."""

    # Tabellens navn
    __tablename__ = "risk_assessment"
    # Tabellen ligger i skemaet pim
    __table_args__ = {"schema": PIM_SCHEMA}

    # Vurderingens id
    assessment_id: Mapped[str] = mapped_column(UUID_COLUMN, primary_key=True)
    # Produktet (ON DELETE RESTRICT i skemaet: vurderingerne slettes derfor eksplicit, når produktet slettes)
    product_id: Mapped[str] = mapped_column(UUID_COLUMN, ForeignKey(f"{PIM_SCHEMA}.product.product_id", ondelete="RESTRICT"), nullable=False, index=True)
    # Scoren 0-1 med 4 decimaler; asdecimal=False giver en almindelig float tilbage
    risk_score: Mapped[float] = mapped_column(Numeric(5, 4, asdecimal=False), nullable=False)
    # Modelversion, fx "logreg-2026-12-16"
    model_version: Mapped[str] = mapped_column(String(20), nullable=False)
    # De features scoren blev beregnet ud fra
    features: Mapped[dict] = mapped_column(JSONB().with_variant(JSON(), "sqlite"), nullable=False)
    # Hvornår vurderingen blev lavet
    scored_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False)

