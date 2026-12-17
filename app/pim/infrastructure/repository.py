"""Adapter: SQL-implementering af ProductRepository og UnitOfWork.

Her oversættes mellem domænets Product-objekt og databasens tabeller i skemaet pim.
Det er den eneste fil i PIM, der ved, hvordan et produkt ligger i databasen.

Tre ting oversættes her:
  - Leverandøren: domænet bruger en kode (fx "SUP-NINGBO-01"), databasen bruger et UUID.
    Koden omregnes til et fast UUID, så samme kode altid giver samme UUID.
  - Valideringsstatus og synkroniseringsstatus: domænets navne oversættes til skemaets værdier.
  - Redigeringsdeadline: domænet bruger tidspunkt, skemaet bruger kun dato.
"""

# date og datetime bruges til at omregne deadlines
from datetime import date, datetime, time
# ZoneInfo giver dansk tid (med sommer- og vintertid)
from zoneinfo import ZoneInfo
# uuid bruges til at lave faste UUID'er til leverandørkoder
import uuid

# select og delete bruges til forespørgsler
from sqlalchemy import delete, func, select
# Session er en database-session; sessionmaker laver sessioner
from sqlalchemy.orm import Session, sessionmaker

# Porte som denne fil implementerer
from app.pim.application.ports import ProductRepository, RiskAssessmentRepository, UnitOfWork
# Domæneklasser
from app.pim.domain.entities import ChangeLogEntry
from app.pim.domain.product import Product, ValidationStatus
# Risikovurdering og leverandørhistorik
from app.pim.domain.risk import RiskAssessment, SupplierHistory
from app.pim.domain.value_objects import BomLine, Sku, SyncState, SyncStatus, SyncSystem
# Tabelklasser
from app.pim.infrastructure.orm import (
    BomLineRow,
    ChangeLogEntryRow,
    ProductRow,
    RiskAssessmentRow,
    SyncStatusRow,
    ValidationIssueRow,
)
# Funktion der lægger events i outboxen
from app.shared.outbox import OutboxEventRow, add_events_to_outbox
# Hjælpefunktion til tidszoner
from app.shared.clock import as_utc

# Fast navnerum: samme leverandørkode giver altid det samme UUID
SUPPLIER_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "pim/supplier")

def supplier_to_uuid(supplier_id: str) -> str:
    """Giver leverandøren som UUID. Er værdien allerede et UUID, bruges den som den er."""
    # Prøv at læse værdien som UUID
    try:
        # Hvis det lykkes, er det allerede et UUID
        return str(uuid.UUID(supplier_id))
    # Er det en leverandørkode (fx "SUP-NINGBO-01"), laves den om til et fast UUID
    except ValueError:
        # Samme kode giver altid samme UUID
        return str(uuid.uuid5(SUPPLIER_NAMESPACE, supplier_id))


# Deadlines gemmes som dato uden tid; datoen tolkes i dansk tid (Europe/Copenhagen)
LOCAL_TIMEZONE = ZoneInfo("Europe/Copenhagen")


def deadline_to_date(deadline: datetime) -> date:
    """Domænets deadline (tidspunkt) bliver til en dato i dansk tid."""
    # Omregn til dansk tid og tag datoen
    return deadline.astimezone(LOCAL_TIMEZONE).date()


def date_to_deadline(day: date) -> datetime:
    """Databasens dato bliver til et tidspunkt: slutningen af dagen i dansk tid."""
    # Kl. 23:59:59 dansk tid den dag (gemt med tidszone, så sammenligninger med UTC virker)
    return datetime.combine(day, time(23, 59, 59), tzinfo=LOCAL_TIMEZONE)


class SqlProductRepository(ProductRepository):
    """Gemmer og henter Product-aggregater med SQLAlchemy."""

    # Gem sessionen; den deles med UnitOfWork, så alt sker i én transaktion
    def __init__(self, session: Session) -> None:
        # Gem sessionen
        self._session = session

    def save(self, product: Product) -> None:
        """Gemmer produktet OG dets nye events i samme transaktion (outbox-mønsteret)."""
        # Produktets id som tekst
        pid = product.product_id
        # Find produktets række, hvis det allerede er gemt
        row = self._session.get(ProductRow, pid)
        # Er det et nyt produkt, oprettes en ny række
        if row is None:
            # Ny række med id
            row = ProductRow(product_id=pid)
            # Tilføj den til sessionen
            self._session.add(row)
        # SKU
        row.sku = str(product.sku)
        # Leverandør som UUID
        row.supplier_id = supplier_to_uuid(product.supplier_id)
        # Navn
        row.product_name = product.name
        # Oprindelsesland
        row.origin_country = product.origin_country
        # Toldkode
        row.customs_code = product.customs_code
        # Deadline som dato
        row.edit_deadline = deadline_to_date(product.edit_deadline)
        # Valideringsstatus (enum'ens værdi er den samme som i skemaet)
        row.validation_status = product.validation_status.value
        # Gem rækken, så den har en version og kan bruges af de andre tabeller
        self._session.flush()

        # Styklisten erstattes helt (værdiobjekter har ingen identitet)
        self._session.execute(delete(BomLineRow).where(BomLineRow.product_id == pid))
        # Én række pr. linje; linjenumrene starter på 1
        for number, line in enumerate(product.bom, start=1):
            # Tilføj linjen
            self._session.add(BomLineRow(product_id=pid, line_no=number, material=line.material, quantity=line.quantity, unit=line.unit))

        # Synkroniseringsstatus: opdatér eksisterende rækker eller lav nye
        for system, status in product.sync_statuses.items():
            # Find rækken for systemet
            status_row = self._session.get(SyncStatusRow, (pid, system.value))
            # Findes den ikke, oprettes den
            if status_row is None:
                # Ny række
                status_row = SyncStatusRow(product_id=pid, system=system.value)
                # Tilføj den
                self._session.add(status_row)
            # Status (enum'ens værdi er den samme som i skemaet)
            status_row.state = status.state.value
            # Seneste forsøg
            status_row.last_attempt_at = status.last_attempt_at
            # Antal fejl i træk
            status_row.failed_attempts = status.failed_attempts
            # Seneste fejlbesked
            status_row.last_error = status.last_error

        # Manglende felter erstattes helt (de beskriver kun seneste validering)
        self._session.execute(delete(ValidationIssueRow).where(ValidationIssueRow.product_id == pid))
        # Gem hvert manglende felt
        for field_name in product.missing_fields:
            # Tilføj én række pr. felt
            self._session.add(ValidationIssueRow(product_id=pid, field_name=field_name, kind="MISSING"))

        # Ændringsloggen: tilføj KUN nye rækker (loggen må aldrig omskrives)
        known_ids = set(self._session.scalars(select(ChangeLogEntryRow.entry_id).where(ChangeLogEntryRow.product_id == pid)).all())
        # Gå domænets log igennem
        for entry in product.change_log:
            # Spring over hvis den allerede er gemt
            if entry.entry_id in known_ids:
                # Næste
                continue
            # Tilføj den nye række
            self._session.add(
                ChangeLogEntryRow(
                    # Id
                    entry_id=entry.entry_id,
                    # Produkt
                    product_id=pid,
                    # Hvem
                    changed_by=entry.changed_by,
                    # Hvornår
                    changed_at=entry.changed_at,
                    # Felt
                    changed_field=entry.changed_field,
                    # Før
                    old_value=entry.old_value,
                    # Efter
                    new_value=entry.new_value,
                    # Årsag
                    reason=entry.reason,
                )
            )

        # Læg aggregatets nye events i outboxen - i SAMME transaktion
        add_events_to_outbox(self._session, product.pull_events())

    def delete(self, product: Product) -> None:
        """Sletter produktet og gemmer dets events (ProductDataDeleted) i outboxen - i samme transaktion."""
        # Produktets id
        pid = product.product_id
        # Slet de tilhørende rækker først (så fremmednøglerne ikke driller).
        # risk_assessment har ON DELETE RESTRICT, så produktets vurderinger skal slettes eksplicit her.
        for model in (BomLineRow, SyncStatusRow, ValidationIssueRow, ChangeLogEntryRow, RiskAssessmentRow):
            # DELETE FROM <tabel> WHERE product_id = :id
            self._session.execute(delete(model).where(model.product_id == pid))
        # Slet selve produktet
        self._session.execute(delete(ProductRow).where(ProductRow.product_id == pid))
        # Læg eventet i outboxen, så sletningen kan spores og andre dele kan rydde op
        add_events_to_outbox(self._session, product.pull_events())

    def find_by_id(self, product_id: str) -> Product | None:
        """Henter et produkt ud fra id."""
        # Slå rækken op på primærnøglen
        row = self._session.get(ProductRow, product_id)
        # Findes den ikke, er der intet at returnere
        if row is None:
            # None
            return None
        # Hent de tilhørende rækker og oversæt til et domæneobjekt
        return self._to_domain(row, self._load_children([product_id]))

    def find_all_skus(self) -> list[str]:
        """Returnerer alle SKU'er."""
        # SELECT sku FROM product
        return list(self._session.scalars(select(ProductRow.sku)).all())

    def list_all(self) -> list[Product]:
        """Returnerer alle produkter sorteret efter SKU."""
        # SELECT * FROM product ORDER BY sku
        rows = self._session.scalars(select(ProductRow).order_by(ProductRow.sku)).all()
        # Hent alle tilhørende rækker på én gang (hurtigere end at hente dem for hvert produkt)
        children = self._load_children([r.product_id for r in rows])
        # Oversæt hver række
        return [self._to_domain(r, children) for r in rows]

    def supplier_history(self, product: Product, registered_at: datetime | None) -> SupplierHistory:
        """Leverandørens andre produkter registreret før dette, og hvor mange der har fået en valideringsfejl.

        "Fik en valideringsfejl" = der findes et ValidationFailed-event i outboxen for produktet.
        Kun produkter registreret FØR dette produkt tæller (ligesom i træningen), så en ny vurdering
        ikke bruger viden fra fremtiden. Produkter uden registreringspost regnes som ældre.
        """
        # Registreringstidspunkt pr. produkt (ændringslogens "*"-post)
        registered = (
            # SELECT product_id, MIN(changed_at) FROM change_log_entry WHERE changed_field = '*' GROUP BY product_id
            select(ChangeLogEntryRow.product_id, func.min(ChangeLogEntryRow.changed_at).label("at"))
            # Kun registreringsposter
            .where(ChangeLogEntryRow.changed_field == "*")
            # Én pr. produkt
            .group_by(ChangeLogEntryRow.product_id)
            # Bruges som deltabel
            .subquery()
        )
        # Leverandørens andre produkter
        query = (
            # Produktets id
            select(ProductRow.product_id)
            # Koblet til registreringstidspunktet (kan mangle)
            .outerjoin(registered, registered.c.product_id == ProductRow.product_id)
            # Samme leverandør (leverandørkoden gemmes som UUID)
            .where(ProductRow.supplier_id == supplier_to_uuid(product.supplier_id))
            # Ikke produktet selv
            .where(ProductRow.product_id != product.product_id)
        )
        # Kendes registreringstidspunktet, tælles kun produkter registreret før
        if registered_at is not None:
            # Uden registreringspost, eller registreret tidligere
            query = query.where((registered.c.at.is_(None)) | (registered.c.at < registered_at))
        # Id'erne
        others = list(self._session.scalars(query).all())
        # Ingen andre produkter -> tom historik
        if not others:
            # Ny leverandør uden historik
            return SupplierHistory(product_count=0, failed_count=0)
        # Antal af dem med mindst ét ValidationFailed-event
        failed = self._session.scalar(
            # SELECT COUNT(DISTINCT aggregate_id) FROM outbox_event WHERE ...
            select(func.count(func.distinct(OutboxEventRow.aggregate_id)))
            # Kun valideringsfejl
            .where(OutboxEventRow.event_type == "ValidationFailed")
            # Kun leverandørens andre produkter
            .where(OutboxEventRow.aggregate_id.in_(others))
        )
        # Svartider registreres ikke i PIM endnu, så de er ukendte
        return SupplierHistory(product_count=len(others), failed_count=int(failed or 0))

    def _load_children(self, product_ids: list[str]) -> dict:
        """Henter styklister, status, manglende felter og ændringslog for de angivne produkter."""
        # Hvis der ikke er nogen produkter, er der intet at hente
        if not product_ids:
            # Tomme resultater
            return {"bom": {}, "sync": {}, "issues": {}, "log": {}}
        # Samlingen der skal returneres
        result: dict = {"bom": {}, "sync": {}, "issues": {}, "log": {}}
        # Styklisten sorteret efter linjenummer
        for r in self._session.scalars(select(BomLineRow).where(BomLineRow.product_id.in_(product_ids)).order_by(BomLineRow.line_no)):
            # Læg linjen i produktets liste
            result["bom"].setdefault(r.product_id, []).append(r)
        # Synkroniseringsstatus
        for r in self._session.scalars(select(SyncStatusRow).where(SyncStatusRow.product_id.in_(product_ids))):
            # Læg status i produktets liste
            result["sync"].setdefault(r.product_id, []).append(r)
        # Manglende felter sorteret efter navn
        for r in self._session.scalars(select(ValidationIssueRow).where(ValidationIssueRow.product_id.in_(product_ids)).order_by(ValidationIssueRow.field_name)):
            # Læg feltet i produktets liste
            result["issues"].setdefault(r.product_id, []).append(r)
        # Ændringsloggen sorteret efter tidspunkt
        for r in self._session.scalars(select(ChangeLogEntryRow).where(ChangeLogEntryRow.product_id.in_(product_ids)).order_by(ChangeLogEntryRow.changed_at)):
            # Læg ændringen i produktets liste
            result["log"].setdefault(r.product_id, []).append(r)
        # Returnér alle samlingerne
        return result

    @staticmethod
    def _to_domain(row: ProductRow, children: dict) -> Product:
        """Oversætter databaserækker til et Product-aggregat."""
        # Produktets id
        pid = row.product_id
        # Start med standardstatus for alle systemer
        statuses = {system: SyncStatus(system=system) for system in SyncSystem}
        # Overskriv med det der står i databasen
        for s in children["sync"].get(pid, []):
            # Lav værdiobjekt ud fra rækken
            statuses[SyncSystem(s.system)] = SyncStatus(
                # System
                system=SyncSystem(s.system),
                # Status
                state=SyncState(s.state),
                # Tidspunkt (med UTC sikret)
                last_attempt_at=as_utc(s.last_attempt_at),
                # Antal fejl
                failed_attempts=s.failed_attempts,
                # Fejlbesked
                last_error=s.last_error,
            )
        # Byg selve produktet
        return Product(
            # Id
            product_id=pid,
            # SKU som værdiobjekt
            sku=Sku(row.sku),
            # Navn
            name=row.product_name,
            # Leverandør (UUID)
            supplier_id=str(row.supplier_id),
            # Land
            origin_country=row.origin_country,
            # Toldkode
            customs_code=row.customs_code,
            # Styklisten som værdiobjekter
            bom=[BomLine(material=b.material, quantity=b.quantity, unit=b.unit) for b in children["bom"].get(pid, [])],
            # Deadline (dato omregnet til tidspunkt)
            edit_deadline=date_to_deadline(row.edit_deadline),
            # Valideringsstatus
            validation_status=ValidationStatus(row.validation_status),
            # Manglende felter
            missing_fields=[i.field_name for i in children["issues"].get(pid, [])],
            # Synkroniseringsstatus
            sync_statuses=statuses,
            # Ændringslog som entiteter
            change_log=[
                ChangeLogEntry(
                    # Id
                    entry_id=e.entry_id,
                    # Hvem
                    changed_by=e.changed_by,
                    # Hvornår
                    changed_at=as_utc(e.changed_at),
                    # Felt
                    changed_field=e.changed_field,
                    # Før
                    old_value=e.old_value,
                    # Efter
                    new_value=e.new_value,
                    # Årsag
                    reason=e.reason,
                )
                # For hver ændring
                for e in children["log"].get(pid, [])
            ],
        )


class SqlRiskAssessmentRepository(RiskAssessmentRepository):
    """Gemmer og henter risikovurderinger i tabellen pim.risk_assessment."""

    def __init__(self, session: Session) -> None:
        """Gemmer sessionen."""
        # Sessionen deles med resten af transaktionen
        self._session = session

    def add(self, assessment: RiskAssessment) -> None:
        """Gemmer en ny vurdering."""
        # INSERT INTO risk_assessment ...
        self._session.add(
            RiskAssessmentRow(
                # Id
                assessment_id=assessment.assessment_id,
                # Produkt
                product_id=assessment.product_id,
                # Score
                risk_score=assessment.risk_score,
                # Version
                model_version=assessment.model_version,
                # Features
                features=assessment.features,
                # Tidspunkt
                scored_at=assessment.scored_at,
            )
        )

    def latest_for_products(self, product_ids: list[str]) -> dict[str, RiskAssessment]:
        """Den nyeste vurdering pr. produkt."""
        # Ingen produkter -> intet at hente
        if not product_ids:
            # Tom ordbog
            return {}
        # Alle vurderinger for produkterne, ældste først (så den nyeste overskriver de ældre nedenfor)
        rows = self._session.scalars(
            # SELECT * FROM risk_assessment WHERE product_id IN (...) ORDER BY scored_at
            select(RiskAssessmentRow).where(RiskAssessmentRow.product_id.in_(product_ids)).order_by(RiskAssessmentRow.scored_at)
        ).all()
        # Resultatet
        latest: dict[str, RiskAssessment] = {}
        # For hver række
        for r in rows:
            # Oversæt til domæneobjekt; senere rækker overskriver tidligere
            latest[r.product_id] = RiskAssessment(
                # Produkt
                product_id=r.product_id,
                # Score
                risk_score=float(r.risk_score),
                # Version
                model_version=r.model_version,
                # Features
                features=r.features,
                # Tidspunkt (SQLite gemmer uden tidszone, så det rettes til UTC)
                scored_at=as_utc(r.scored_at),
                # Id
                assessment_id=r.assessment_id,
            )
        # Returnér
        return latest


class SqlUnitOfWork(UnitOfWork):
    """Én databasetransaktion. Produkt og outbox-events gemmes sammen ved commit()."""

    # Gem fabrikken, som laver nye sessioner
    def __init__(self, session_factory: sessionmaker) -> None:
        # Gem fabrikken
        self._session_factory = session_factory

    def __enter__(self) -> "SqlUnitOfWork":
        """Åbner en ny session og et repository der bruger den."""
        # Ny session
        self.session: Session = self._session_factory()
        # Repository der deler sessionen
        self.products = SqlProductRepository(self.session)
        # Repository for risikovurderinger (samme session = samme transaktion)
        self.risk_assessments = SqlRiskAssessmentRepository(self.session)
        # Returnér sig selv
        return self

    def __exit__(self, *args) -> None:
        """Ruller tilbage hvad der ikke er gemt og lukker sessionen."""
        # Fortryd ikke-gemte ændringer
        self.rollback()
        # Luk sessionen
        self.session.close()

    def commit(self) -> None:
        """Gemmer permanent."""
        # COMMIT
        self.session.commit()

    def rollback(self) -> None:
        """Fortryder ikke-gemte ændringer."""
        # ROLLBACK
        self.session.rollback()
