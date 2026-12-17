"""Application services (handlers) - de udfører handlingerne trin for trin.

En handler modtager en command, henter aggregatet gennem en port, lader
aggregatet håndhæve forretningsreglerne og gemmer resultatet. Handlers
indeholder IKKE selv forretningsregler - de "dirigerer" kun.
"""

# logging bruges til at skrive hvad der sker
import logging
# Callable er typen for en funktion
from typing import Callable

# Commands
from app.pim.application.commands import ChangeProductData, DeleteProductData, RegisterProductData
# Porte
from app.pim.application.ports import LegacySystemError, LegacySystemPort, UnitOfWork
# Fejltyper
from app.pim.domain.errors import DuplicateSku, ProductNotFound, ProductNotValidated
# Aggregatet
from app.pim.domain.product import Product
# Risikovurderingen
from app.pim.domain.risk import RiskAssessment
# Domain services: unikke SKU'er og risikovurdering
from app.pim.domain.services import SkuUniquenessService, ValidationRiskService
# Value objects
from app.pim.domain.value_objects import BomLine, Sku, SyncSystem
# Hjælpefunktion til UTC-tid
from app.shared.clock import utcnow

# Logger for dette modul
logger = logging.getLogger(__name__)

# En UnitOfWorkFactory er en funktion der laver en ny UnitOfWork
UnitOfWorkFactory = Callable[[], UnitOfWork]


def _load(uow: UnitOfWork, product_id: str) -> Product:
    """Henter et produkt eller kaster ProductNotFound."""
    # Spørg repository'et
    product = uow.products.find_by_id(product_id)
    # Findes det ikke, kastes fejl
    if product is None:
        # Kast fejl
        raise ProductNotFound(f"Produkt '{product_id}' findes ikke")
    # Returnér produktet
    return product


class RegisterProductDataHandler:
    """Håndterer commandet 'Register Product Data'."""

    # Opretter handleren; den får en fabrik, der kan åbne nye databasetransaktioner
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        # Gem fabrikken til at lave nye transaktioner
        self._uow_factory = uow_factory

    def handle(self, command: RegisterProductData) -> str:
        """Registrerer produktet og returnerer dets id."""
        # Lav SKU value object (validerer formatet)
        sku = Sku(command.sku)
        # Lav BOM-linjer (validerer hver linje)
        bom = [BomLine(material=l["material"], quantity=float(l["quantity"]), unit=l["unit"]) for l in command.bom]
        # Start en transaktion
        with self._uow_factory() as uow:
            # Domain service: tjek at SKU'en ikke allerede er i brug
            if not SkuUniquenessService.is_unique(sku, uow.products.find_all_skus()):
                # Kast fejl
                raise DuplicateSku(f"SKU {sku} findes allerede")
            # Lad aggregatet oprette sig selv
            product = Product.register_product_data(
                # Varenummer
                sku=sku,
                # Leverandør
                supplier_id=command.supplier_id,
                # Hvem
                registered_by=command.registered_by,
                # Hvornår
                now=utcnow(),
                # Navn
                name=command.name,
                # Land
                origin_country=command.origin_country,
                # Toldkode
                customs_code=command.customs_code,
                # Stykliste
                bom=bom,
                # Deadline
                edit_deadline=command.edit_deadline,
            )
            # Gem produktet (og dets events i outboxen)
            uow.products.save(product)
            # Gør det permanent
            uow.commit()
        # Log hændelsen
        logger.info("Produkt registreret: %s (SKU %s)", product.product_id, sku)
        # Returnér det nye id
        return product.product_id


class ValidateProductDataHandler:
    """Håndterer commandet 'Validate Product Data'."""

    # Opretter handleren; den får en fabrik, der kan åbne nye databasetransaktioner
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        # Gem fabrikken
        self._uow_factory = uow_factory

    def handle(self, product_id: str) -> list[str]:
        """Validerer produktet og returnerer listen af manglende felter."""
        # Start en transaktion
        with self._uow_factory() as uow:
            # Hent produktet
            product = _load(uow, product_id)
            # Lad aggregatet validere sig selv
            missing = product.validate_product_data()
            # Gem resultatet og events
            uow.products.save(product)
            # Gør det permanent
            uow.commit()
        # Log resultatet
        logger.info("Validering af %s: %s", product_id, "OK" if not missing else f"mangler {missing}")
        # Returnér listen
        return missing

    def on_event(self, event_id: str, payload: dict) -> None:
        """Policy: Når et produkt registreres eller ændres, valideres det automatisk."""
        # Forsøg at validere produktet i eventet
        try:
            # Kør validering
            self.handle(payload["product_id"])
        # Er produktet slettet i mellemtiden, er der intet at validere (eventual consistency)
        except ProductNotFound:
            # Skriv det i loggen og stop
            logger.info("Springer validering af %s over - produktet er slettet", payload["product_id"])


class ChangeProductDataHandler:
    """Håndterer commandet 'Change Product Data'."""

    # Opretter handleren; den får en fabrik, der kan åbne nye databasetransaktioner
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        # Gem fabrikken
        self._uow_factory = uow_factory

    def handle(self, command: ChangeProductData) -> None:
        """Ændrer ét felt på produktet."""
        # Start en transaktion
        with self._uow_factory() as uow:
            # Hent produktet
            product = _load(uow, command.product_id)
            # Lad aggregatet udføre ændringen (det tjekker deadline, årsag osv.)
            product.change_product_data(
                # Felt
                field=command.field,
                # Ny værdi
                value=command.value,
                # Hvem
                changed_by=command.changed_by,
                # Hvorfor
                reason=command.reason,
                # Hvornår
                now=utcnow(),
                # Rettigheder
                has_extended_rights=command.has_extended_rights,
            )
            # Gem
            uow.products.save(product)
            # Gør det permanent
            uow.commit()
        # Log ændringen (sporbarhed)
        logger.info("Produkt %s: '%s' ændret af %s (%s)", command.product_id, command.field, command.changed_by, command.reason)


class DeleteProductDataHandler:
    """Håndterer commandet 'Delete Product Data': sletter et produkt, der er registreret ved en fejl."""

    # Opretter handleren; den får en fabrik, der kan åbne nye databasetransaktioner
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        # Gem fabrikken
        self._uow_factory = uow_factory

    def handle(self, command: DeleteProductData) -> None:
        """Sletter produktet. AX og Product Tool ryddes op via eventet."""
        # Start en transaktion
        with self._uow_factory() as uow:
            # Hent produktet
            product = _load(uow, command.product_id)
            # Lad aggregatet tjekke reglerne (årsag og deadline) og udsende ProductDataDeleted
            product.delete_product_data(
                # Hvem
                deleted_by=command.deleted_by,
                # Hvorfor
                reason=command.reason,
                # Hvornår
                now=utcnow(),
                # Rettigheder
                has_extended_rights=command.has_extended_rights,
            )
            # Slet produktet og læg eventet i outboxen i SAMME transaktion
            uow.products.delete(product)
            # Gør det permanent
            uow.commit()
        # Log sletningen (sporbarhed)
        logger.info("Produkt %s (SKU %s) slettet af %s (%s)", command.product_id, product.sku, command.deleted_by, command.reason)


class SyncProductDataHandler:
    """Håndterer commandet 'Sync Product Data': sender validerede data til AX og Product Tool."""

    # Efter så mange fejl i træk stopper de automatiske genforsøg
    MAX_SYNC_ATTEMPTS = 3

    # Opretter handleren med transaktionsfabrikken og forbindelserne (porte) til AX og Product Tool
    def __init__(self, uow_factory: UnitOfWorkFactory, ports: list[LegacySystemPort]) -> None:
        # Gem fabrikken
        self._uow_factory = uow_factory
        # Gem portene (AxPort og ProductToolPort) i en dictionary med systemet som nøgle
        self._ports = {port.system: port for port in ports}

    def handle(self, product_id: str, systems: list[SyncSystem] | None = None) -> None:
        """Synkroniserer produktet til de angivne systemer (standard: alle)."""
        # Hvis ingen systemer er angivet, bruges alle
        targets = systems or list(self._ports.keys())
        # Start en transaktion
        with self._uow_factory() as uow:
            # Hent produktet
            product = _load(uow, product_id)
            # Forretningsregel: kun validerede data må synkroniseres
            product.ensure_can_sync()
            # Send til hvert system
            for system in targets:
                # Find porten for systemet
                port = self._ports[system]
                # Forsøg at sende
                try:
                    # Adapteren (anti-corruption layer) oversætter og sender
                    port.send(product)
                # Hvis systemet fejler, registreres fejlen på produktet
                except LegacySystemError as error:
                    # Advarsel i loggen
                    logger.warning("Synkronisering af %s til %s fejlede: %s", product.sku, system.value, error)
                    # Registrér fejlen (udsender SyncFailed)
                    product.record_sync_failure(system, utcnow(), str(error))
                    # Gå videre til næste system
                    continue
                # Lykkedes det, registreres succes (udsender ProductDataSynced)
                product.record_sync_success(system, utcnow())
                # Log succes
                logger.info("Produkt %s synkroniseret til %s", product.sku, system.value)
            # Gem status og events
            uow.products.save(product)
            # Gør det permanent
            uow.commit()

    def on_validated(self, event_id: str, payload: dict) -> None:
        """Policy: Når data er valideret, synkroniseres de automatisk."""
        # Synkronisér til alle systemer
        self._handle_from_event(payload["product_id"], systems=None)

    def on_sync_failed(self, event_id: str, payload: dict) -> None:
        """Policy: Når en synkronisering fejler, prøves igen - dog højst MAX_SYNC_ATTEMPTS gange."""
        # Har vi nået grænsen?
        if payload["failed_attempts"] >= self.MAX_SYNC_ATTEMPTS:
            # Fejl-log så drift/produktkoordinatoren kan reagere (vises også på dashboardet)
            logger.error("Giver op på synkronisering af %s til %s efter %s forsøg", payload["product_id"], payload["system"], payload["failed_attempts"])
            # Stop her
            return
        # Prøv igen, kun for det system der fejlede
        self._handle_from_event(payload["product_id"], systems=[SyncSystem(payload["system"])])

    def on_deleted(self, event_id: str, payload: dict) -> None:
        """Policy: Når et produkt slettes, fjernes det også fra AX og Product Tool.

        Fejler et system, kastes fejlen videre, så outboxen prøver eventet igen
        senere. Det er sikkert, fordi det ikke gør noget at fjerne et produkt to gange.
        """
        # Systemer der fejlede
        errors = []
        # Fjern produktet fra hvert system
        for port in self._ports.values():
            # Forsøg at fjerne
            try:
                # Adapteren (anti-corruption layer) oversætter og kalder systemet
                port.remove(payload["sku"])
            # Fejl samles, så de andre systemer stadig bliver ryddet op
            except LegacySystemError as error:
                # Advarsel i loggen
                logger.warning("Kunne ikke fjerne %s fra %s: %s", payload["sku"], port.system.value, error)
                # Husk fejlen
                errors.append(str(error))
        # Fejlede noget, skal outboxen prøve igen
        if errors:
            # Kast fejl
            raise LegacySystemError("; ".join(errors))
        # Log succes
        logger.info("Produkt %s fjernet fra AX og Product Tool", payload["sku"])

    def _handle_from_event(self, product_id: str, systems: list[SyncSystem] | None) -> None:
        """Kører synkronisering ud fra et event, men springer over hvis produktet ikke længere er valideret.

        Eventual consistency: Produktet kan være ændret, siden eventet blev
        udsendt. Så venter vi blot på det næste ProductDataValidated.
        """
        # Forsøg at synkronisere
        try:
            # Selve synkroniseringen
            self.handle(product_id, systems=systems)
        # Er produktet ikke valideret (længere), er der intet at gøre
        except ProductNotValidated:
            # Skriv det i loggen og stop
            logger.info("Springer synkronisering af %s over - produktet er ikke valideret", product_id)
        # Er produktet slettet i mellemtiden, er der heller intet at gøre
        except ProductNotFound:
            # Skriv det i loggen og stop
            logger.info("Springer synkronisering af %s over - produktet er slettet", product_id)


class AssessValidationRiskHandler:
    """Beregner og gemmer en risikovurdering, hver gang et produkt er blevet valideret.

    Lytter på ProductDataValidated og ValidationFailed. Vurderingen er kun en prioritering
    til koordinatoren - den ændrer ikke produktet og stopper ikke synkroniseringen.
    """

    def __init__(self, uow_factory: UnitOfWorkFactory, service: ValidationRiskService | None) -> None:
        """Gemmer fabrikken og servicen (None = ingen model indlæst)."""
        # Fabrik til transaktioner
        self._uow_factory = uow_factory
        # Risikoservicen med den trænede model
        self._service = service

    @property
    def enabled(self) -> bool:
        """True hvis der er en model at vurdere med."""
        # Der er en service
        return self._service is not None

    def handle(self, product_id: str) -> RiskAssessment | None:
        """Vurderer ét produkt og gemmer vurderingen. Returnerer None, hvis der ingen model er."""
        # Uden model gøres intet
        if self._service is None:
            # Ingen vurdering
            return None
        # Åbn en transaktion
        with self._uow_factory() as uow:
            # Hent produktet
            product = _load(uow, product_id)
            # Leverandørens historik før produktet blev registreret
            history = uow.products.supplier_history(product, self._service.registered_at(product))
            # Beregn vurderingen
            assessment = self._service.assess(product, history, utcnow())
            # Gem den
            uow.risk_assessments.add(assessment)
            # Gem permanent
            uow.commit()
        # Returnér vurderingen
        return assessment

    def on_event(self, event_id: str, payload: dict) -> None:
        """Policy: et produkt er valideret (med eller uden fejl) -> vurdér risikoen."""
        # Prøv at vurdere
        try:
            # Vurdér produktet
            self.handle(payload["product_id"])
        # Produktet er slettet i mellemtiden
        except ProductNotFound:
            # Intet at vurdere
            logger.info("Springer risikovurdering af %s over - produktet er slettet", payload["product_id"])

    def rescore_all(self) -> int:
        """Vurderer alle produkter igen (fx når en ny modelversion er trænet). Returnerer antal vurderinger."""
        # Uden model gøres intet
        if self._service is None:
            # Ingen vurderinger
            return 0
        # Hent alle produkt-id'er
        with self._uow_factory() as uow:
            # Id'erne
            product_ids = [p.product_id for p in uow.products.list_all()]
        # Vurdér hvert produkt i sin egen transaktion
        for product_id in product_ids:
            # Vurdér
            self.handle(product_id)
        # Antal
        return len(product_ids)

