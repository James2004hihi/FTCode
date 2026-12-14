"""Adapter: SQL-implementering af ProductRepository og UnitOfWork.

Her oversættes mellem domænets Product-objekt og databasens tabeller.
Det er den eneste fil i PIM, der ved, hvordan et produkt ligger i databasen.
"""

# select bruges til at lave SQL-forespørgsler
from sqlalchemy import select
# Session er en database-session; sessionmaker laver sessioner
from sqlalchemy.orm import Session, sessionmaker

# Porte som denne fil implementerer
from app.pim.application.ports import ProductRepository, UnitOfWork
# Domæneklasser
from app.pim.domain.entities import ChangeLogEntry
# Produktet (aggregatet) og dets valideringsstatus
from app.pim.domain.product import Product, ValidationStatus
# Små værdiobjekter: stykliste-linje, SKU og synkroniseringsstatus
from app.pim.domain.value_objects import BomLine, Sku, SyncState, SyncStatus, SyncSystem
# Tabelklasser
from app.pim.infrastructure.orm import BomLineRow, ChangeLogEntryRow, ProductRow, SyncStatusRow
# Hjælpefunktion til tidszoner
from app.shared.clock import as_utc
# Funktion der lægger events i outboxen
from app.shared.outbox import add_events_to_outbox

# Navnet på modulet, som skrives på events i outboxen
MODULE_NAME = "pim"


class SqlProductRepository(ProductRepository):
    """Gemmer og henter Product-aggregater med SQLAlchemy."""

    # Opretter repository'et med den databasesession, det skal bruge
    def __init__(self, session: Session) -> None:
        # Gem sessionen (den deles med UnitOfWork, så alt sker i én transaktion)
        self._session = session

    def save(self, product: Product) -> None:
        """Gemmer produktet OG dets nye events i samme transaktion (outbox-mønsteret)."""
        # Find den eksisterende række, hvis produktet allerede er gemt
        row = self._session.get(ProductRow, product.product_id)
        # Er det et nyt produkt, oprettes en ny række
        if row is None:
            # Ny række med id
            row = ProductRow(product_id=product.product_id)
            # Tilføj den til sessionen
            self._session.add(row)
        # Kopiér de simple felter fra domænet til rækken
        row.sku = str(product.sku)
        # Navn
        row.name = product.name
        # Leverandør
        row.supplier_id = product.supplier_id
        # Land
        row.origin_country = product.origin_country
        # Toldkode
        row.customs_code = product.customs_code
        # Deadline
        row.edit_deadline = product.edit_deadline
        # Status gemmes som tekst
        row.validation_status = product.validation_status.value
        # Manglende felter som kommasepareret tekst
        row.missing_fields = ",".join(product.missing_fields)
        # BOM-linjerne erstattes helt (value objects har ingen identitet, så det er korrekt)
        row.bom_lines = [
            # Én række pr. linje
            BomLineRow(position=i, material=l.material, quantity=l.quantity, unit=l.unit)
            # enumerate giver både nummer (i) og linje (l)
            for i, l in enumerate(product.bom)
        ]
        # Synkroniseringsstatus: opdatér eksisterende rækker eller lav nye
        existing_status = {s.system: s for s in row.sync_statuses}
        # Gå alle statusser igennem
        for system, status in product.sync_statuses.items():
            # Find rækken for systemet, eller lav en ny
            status_row = existing_status.get(system.value)
            # Ny række hvis den ikke findes
            if status_row is None:
                # Opret
                status_row = SyncStatusRow(system=system.value)
                # Tilføj til produktets liste
                row.sync_statuses.append(status_row)
            # Kopiér værdierne
            status_row.state = status.state.value
            # Seneste forsøg
            status_row.last_attempt_at = status.last_attempt_at
            # Antal fejl
            status_row.failed_attempts = status.failed_attempts
            # Fejlbesked
            status_row.last_error = status.last_error
        # Ændringsloggen: tilføj KUN nye rækker (loggen må aldrig omskrives)
        known_ids = {e.entry_id for e in row.change_log}
        # Gå domænets log igennem
        for entry in product.change_log:
            # Spring over hvis den allerede er gemt
            if entry.entry_id in known_ids:
                # Næste
                continue
            # Tilføj ny række
            row.change_log.append(
                ChangeLogEntryRow(
                    # Id
                    entry_id=entry.entry_id,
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
        add_events_to_outbox(self._session, MODULE_NAME, product.pull_events())

    def delete(self, product: Product) -> None:
        """Sletter produktet og gemmer dets events (ProductDataDeleted) i outboxen - i samme transaktion."""
        # Find rækken
        row = self._session.get(ProductRow, product.product_id)
        # Slet den; stykliste, synkroniseringsstatus og ændringslog slettes med (cascade i orm.py)
        if row is not None:
            # DELETE FROM pim_product ... (og de tilhørende rækker)
            self._session.delete(row)
        # Læg eventet i outboxen, så sletningen kan spores og andre moduler kan rydde op
        add_events_to_outbox(self._session, MODULE_NAME, product.pull_events())

    def find_by_id(self, product_id: str) -> Product | None:
        """Henter et produkt ud fra id."""
        # Slå rækken op på primærnøglen
        row = self._session.get(ProductRow, product_id)
        # Oversæt til domæneobjekt (eller None)
        return self._to_domain(row) if row else None

    def find_by_sku(self, sku: str) -> Product | None:
        """Henter et produkt ud fra SKU."""
        # SELECT * FROM pim_product WHERE sku = :sku
        row = self._session.scalar(select(ProductRow).where(ProductRow.sku == sku))
        # Oversæt til domæneobjekt (eller None)
        return self._to_domain(row) if row else None

    def find_all_skus(self) -> list[str]:
        """Returnerer alle SKU'er."""
        # SELECT sku FROM pim_product
        return list(self._session.scalars(select(ProductRow.sku)).all())

    def list_all(self) -> list[Product]:
        """Returnerer alle produkter sorteret efter SKU."""
        # SELECT * FROM pim_product ORDER BY sku
        rows = self._session.scalars(select(ProductRow).order_by(ProductRow.sku)).all()
        # Oversæt hver række
        return [self._to_domain(r) for r in rows]

    @staticmethod
    def _to_domain(row: ProductRow) -> Product:
        """Oversætter databaserækker til et Product-aggregat."""
        # Start med standardstatus for alle systemer
        statuses = {system: SyncStatus(system=system) for system in SyncSystem}
        # Overskriv med det der står i databasen
        for s in row.sync_statuses:
            # Lav value object ud fra rækken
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
            product_id=row.product_id,
            # SKU som value object
            sku=Sku(row.sku),
            # Navn
            name=row.name,
            # Leverandør
            supplier_id=row.supplier_id,
            # Land
            origin_country=row.origin_country,
            # Toldkode
            customs_code=row.customs_code,
            # BOM-linjer som value objects
            bom=[BomLine(material=b.material, quantity=b.quantity, unit=b.unit) for b in row.bom_lines],
            # Deadline (med UTC sikret)
            edit_deadline=as_utc(row.edit_deadline),
            # Status
            validation_status=ValidationStatus(row.validation_status),
            # Manglende felter: split teksten ved komma (tom tekst giver tom liste)
            missing_fields=[f for f in row.missing_fields.split(",") if f],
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
                # For hver række i loggen
                for e in row.change_log
            ],
        )


class SqlUnitOfWork(UnitOfWork):
    """Én databasetransaktion. Produkt og outbox-events gemmes sammen ved commit()."""

    # Opretter UnitOfWork med en fabrik, der kan åbne nye databasesessioner
    def __init__(self, session_factory: sessionmaker) -> None:
        # Gem fabrikken
        self._session_factory = session_factory

    def __enter__(self) -> "SqlUnitOfWork":
        """Åbner en ny session og et repository der bruger den."""
        # Ny session
        self.session: Session = self._session_factory()
        # Repository der deler sessionen
        self.products = SqlProductRepository(self.session)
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
