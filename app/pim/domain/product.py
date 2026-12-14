"""Product - aggregate root i Product Information Management (produktet og dets regler).

Product er den ENESTE indgang til at registrere, validere, ændre, slette og
synkronisere produktdata. Alle forretningsregler håndhæves her, så de
ikke kan omgås. Filen kender intet til database, API
eller AX/Product Tool - derfor kan den testes helt isoleret.
"""

# json bruges til at gemme gamle/nye værdier som tekst i ændringsloggen
import json
# re bruges til at tjekke formatet på landekode og toldkode
import re
# datetime og timedelta bruges til tidspunkter og deadlines
from datetime import datetime, timedelta
# Enum bruges til valideringsstatus
from enum import Enum
# uuid bruges til at give nye produkter et id
import uuid

# Basisklassen for events
from app.shared.events import DomainEvent
# Ændringslog-entiteten
from app.pim.domain.entities import ChangeLogEntry
# Fejltyper
from app.pim.domain.errors import EditDeadlinePassed, InvalidChange, ProductNotValidated
# Events som produktet kan udsende
from app.pim.domain.events import (
    ProductDataChanged,
    ProductDataDeleted,
    ProductDataRegistered,
    ProductDataSynced,
    ProductDataValidated,
    SyncFailed,
    ValidationFailed,
)
# Value objects
from app.pim.domain.value_objects import BomLine, Sku, SyncStatus, SyncSystem

# Standard redigeringsdeadline, hvis ingen er angivet: 30 dage efter registrering
DEFAULT_EDIT_WINDOW = timedelta(days=30)

# Landekode: to store bogstaver, fx "CN" eller "DK"
COUNTRY_PATTERN = re.compile(r"^[A-Z]{2}$")
# Toldkode (HS-kode): 6 til 10 cifre
CUSTOMS_CODE_PATTERN = re.compile(r"^\d{6,10}$")

# De felter der må ændres via change_product_data (SKU er identitet og må ikke ændres)
EDITABLE_FIELDS = {"name", "supplier_id", "origin_country", "customs_code", "bom"}


class ValidationStatus(str, Enum):
    """Hvor produktet er i valideringen."""

    # Venter på validering (fx efter registrering eller ændring)
    PENDING = "NOT_VALIDATED"
    # Produktdata overholder reglerne
    VALIDATED = "VALID"
    # Der mangler information eller noget er forkert
    FAILED = "INVALID"



# Største længde for navne, materialer og brugernavne (skemaet: varchar(200), varchar(200) og varchar(100))
MAX_NAME_LENGTH = 200
MAX_USER_LENGTH = 100


def _check_stored_values(*, by: str, name: str | None = None, origin_country: str | None = None, customs_code: str | None = None, **_ignored) -> None:
    """Afviser værdier der ikke kan gemmes i databasen (fx for lang tekst eller forkert landekode).

    Kun de felter, der er angivet, kontrolleres. Værdier der er None springes over.
    """
    # Brugernavnet må ikke være for langt
    if by is not None and len(str(by)) > MAX_USER_LENGTH:
        # Kast fejl
        raise InvalidChange(f"Brugernavnet må højst være {MAX_USER_LENGTH} tegn")
    # Navnet må ikke være for langt
    if name is not None and len(str(name)) > MAX_NAME_LENGTH:
        # Kast fejl
        raise InvalidChange(f"Navnet må højst være {MAX_NAME_LENGTH} tegn")
    # Landekoden skal være to bogstaver (tomt er tilladt)
    if origin_country and not COUNTRY_PATTERN.match(str(origin_country).upper()):
        # Kast fejl
        raise InvalidChange(f"Oprindelsesland '{origin_country}' skal være to bogstaver, fx CN eller DK")
    # Toldkoden skal være 6-10 cifre (tomt er tilladt)
    if customs_code and not CUSTOMS_CODE_PATTERN.match(str(customs_code)):
        # Kast fejl
        raise InvalidChange(f"Toldkode '{customs_code}' skal være 6-10 cifre")

class Product:
    """Aggregate root for produktdata."""

    def __init__(
        self,
        *,
        product_id: str,
        sku: Sku,
        name: str | None,
        supplier_id: str,
        origin_country: str | None,
        customs_code: str | None,
        bom: list[BomLine],
        edit_deadline: datetime,
        validation_status: ValidationStatus = ValidationStatus.PENDING,
        missing_fields: list[str] | None = None,
        sync_statuses: dict[SyncSystem, SyncStatus] | None = None,
        change_log: list[ChangeLogEntry] | None = None,
    ) -> None:
        """Opretter et Product-objekt. Bruges af register_product_data og af repository'et ved indlæsning."""
        # Produktets interne id
        self.product_id = product_id
        # Varenummer (value object)
        self.sku = sku
        # Produktnavn
        self.name = name
        # Leverandørens id
        self.supplier_id = supplier_id
        # Oprindelsesland (ISO-landekode)
        self.origin_country = origin_country
        # Toldkode (HS-kode)
        self.customs_code = customs_code
        # Styklisten; list() laver en kopi så ingen udefra kan ændre vores liste
        self.bom = list(bom)
        # Frist hvorefter data låses for ændringer
        self.edit_deadline = edit_deadline
        # Status for validering
        self.validation_status = validation_status
        # Hvilke felter der manglede ved seneste validering
        self.missing_fields = list(missing_fields or [])
        # Synkroniseringsstatus pr. system; hvis intet er angivet, starter begge som "ikke synkroniseret"
        self.sync_statuses = dict(sync_statuses or {system: SyncStatus(system=system) for system in SyncSystem})
        # Ændringsloggen
        self.change_log = list(change_log or [])
        # Events der er sket, men endnu ikke gemt i outboxen
        self._pending_events: list[DomainEvent] = []

    # ------------------------------------------------------------------
    # Registrering
    # ------------------------------------------------------------------
    @classmethod
    def register_product_data(
        cls,
        *,
        sku: Sku,
        supplier_id: str,
        registered_by: str,
        now: datetime,
        name: str | None = None,
        origin_country: str | None = None,
        customs_code: str | None = None,
        bom: list[BomLine] | None = None,
        edit_deadline: datetime | None = None,
    ) -> "Product":
        """Registrerer et nyt produkt ÉT sted (i stedet for både AX og Product Tool).

        Data må gerne være ufuldstændige her - leverandøren har måske ikke
        sendt det hele endnu. Det fanges i valideringen bagefter.
        """
        # Disse regler kræves af databasen (skemaet), så ugyldige værdier afvises med det samme
        _check_stored_values(name=name, origin_country=origin_country, customs_code=customs_code, by=registered_by)
        # Leverandøren skal kendes, ellers kan vi ikke følge op
        if not supplier_id or not supplier_id.strip():
            # Kast fejl
            raise InvalidChange("supplier_id skal udfyldes")
        # Opret selve produktet
        product = cls(
            # Nyt unikt id
            product_id=str(uuid.uuid4()),
            # Varenummer
            sku=sku,
            # Navn
            name=name,
            # Leverandør
            supplier_id=supplier_id,
            # Oprindelsesland gemmes med store bogstaver, hvis det er angivet
            origin_country=origin_country.upper() if origin_country else None,
            # Toldkode
            customs_code=customs_code,
            # Stykliste (tom liste hvis ingen er angivet)
            bom=bom or [],
            # Deadline: den angivne, ellers 30 dage frem
            edit_deadline=edit_deadline or now + DEFAULT_EDIT_WINDOW,
        )
        # Registreringen logges også i ændringsloggen, så hele historikken kan ses
        product.change_log.append(
            ChangeLogEntry(
                # Hvem
                changed_by=registered_by,
                # Hvornår
                changed_at=now,
                # "*" betyder hele produktet
                changed_field="*",
                # Der var intet før
                old_value=None,
                # Kort beskrivelse af hvad der blev oprettet
                new_value=f"Registreret med SKU {sku}",
                # Årsag
                reason="Første registrering",
            )
        )
        # Udsend eventet "ProductDataRegistered"
        product._record(ProductDataRegistered(product_id=product.product_id, sku=str(sku), registered_by=registered_by))
        # Returnér det nye produkt
        return product

    # ------------------------------------------------------------------
    # Validering
    # ------------------------------------------------------------------
    def validate_product_data(self) -> list[str]:
        """Kontrollerer om produktdata er komplette og overholder reglerne.

        Returnerer listen af felter der mangler/er forkerte (tom liste = OK).
        """
        # Find de felter der ikke er i orden
        missing = self._find_missing_fields()
        # Hvis intet mangler, er produktet valideret
        if not missing:
            # Opdatér status
            self.validation_status = ValidationStatus.VALIDATED
            # Ryd listen af manglende felter
            self.missing_fields = []
            # Udsend "ProductDataValidated" - det starter synkroniseringen
            self._record(ProductDataValidated(product_id=self.product_id, sku=str(self.sku)))
        # Ellers er valideringen fejlet
        else:
            # Opdatér status
            self.validation_status = ValidationStatus.FAILED
            # Gem hvad der mangler
            self.missing_fields = missing
            # Udsend "ValidationFailed" - Supplier Collaboration kan så kontakte leverandøren
            self._record(
                ValidationFailed(
                    # Produktets id
                    product_id=self.product_id,
                    # SKU
                    sku=str(self.sku),
                    # Leverandør der skal kontaktes
                    supplier_id=self.supplier_id,
                    # De manglende felter (tuple fordi events ikke må ændres)
                    missing_fields=tuple(missing),
                )
            )
        # Returnér listen
        return missing

    def _find_missing_fields(self) -> list[str]:
        """Forretningsreglerne for et komplet produkt."""
        # Liste som fyldes med problemer
        missing: list[str] = []
        # Navn skal være udfyldt
        if not self.name or not self.name.strip():
            # Tilføj til listen
            missing.append("name")
        # Oprindelsesland skal være en gyldig landekode
        if not self.origin_country or not COUNTRY_PATTERN.match(self.origin_country):
            # Tilføj til listen
            missing.append("origin_country")
        # Toldkode skal være 6-10 cifre
        if not self.customs_code or not CUSTOMS_CODE_PATTERN.match(self.customs_code):
            # Tilføj til listen
            missing.append("customs_code")
        # Der skal være mindst én BOM-linje
        if not self.bom:
            # Tilføj til listen
            missing.append("bom")
        # Returnér resultatet
        return missing

    # ------------------------------------------------------------------
    # Ændring
    # ------------------------------------------------------------------
    def change_product_data(
        self,
        *,
        field: str,
        value,
        changed_by: str,
        reason: str,
        now: datetime,
        has_extended_rights: bool = False,
    ) -> None:
        """Ændrer ét felt og registrerer bruger, tidspunkt og årsag (sporbarhed)."""
        # Feltet skal være et af dem, der må ændres
        if field not in EDITABLE_FIELDS:
            # Kast fejl med listen over tilladte felter
            raise InvalidChange(f"Feltet '{field}' kan ikke ændres. Tilladte felter: {sorted(EDITABLE_FIELDS)}")
        # Der skal altid angives en årsag
        if not reason or not reason.strip():
            # Kast fejl
            raise InvalidChange("Der skal angives en årsag til ændringen")
        # Efter deadline kræves udvidede rettigheder (fx IT eller en leder)
        if now > self.edit_deadline and not has_extended_rights:
            # Kast fejl
            raise EditDeadlinePassed(
                f"Redigeringsdeadline ({self.edit_deadline.isoformat()}) er overskredet. Kræver udvidede rettigheder."
            )
        # Samme krav til databasen som ved registrering
        _check_stored_values(**{field: value}, by=changed_by)
        # Gem den gamle værdi som tekst til loggen
        old_value = self._value_as_text(field)
        # BOM kommer som en liste af dictionaries og skal laves om til BomLine-objekter
        if field == "bom":
            # Opret en BomLine for hver linje (BomLine validerer selv)
            self.bom = [BomLine(material=l["material"], quantity=float(l["quantity"]), unit=l["unit"]) for l in value]
        # Oprindelsesland gemmes med store bogstaver
        elif field == "origin_country":
            # Store bogstaver, eller None hvis tom
            self.origin_country = value.upper() if value else None
        # Øvrige felter sættes direkte
        else:
            # setattr sætter attributten med navnet i "field"
            setattr(self, field, value)
        # Registrér ændringen i loggen
        self.change_log.append(
            ChangeLogEntry(
                # Hvem
                changed_by=changed_by,
                # Hvornår
                changed_at=now,
                # Hvilket felt
                changed_field=field,
                # Før
                old_value=old_value,
                # Efter
                new_value=self._value_as_text(field),
                # Hvorfor
                reason=reason,
            )
        )
        # Ændrede data skal valideres igen, før de må synkroniseres
        self.validation_status = ValidationStatus.PENDING
        # Udsend "ProductDataChanged"
        self._record(ProductDataChanged(product_id=self.product_id, changed_field=field, changed_by=changed_by, reason=reason))

    # ------------------------------------------------------------------
    # Sletning
    # ------------------------------------------------------------------
    def delete_product_data(
        self,
        *,
        deleted_by: str,
        reason: str,
        now: datetime,
        has_extended_rights: bool = False,
    ) -> None:
        """Markerer et fejlregistreret produkt til sletning (selve sletningen sker i repository'et).

        Samme regler som ved ændringer: der skal altid angives en årsag, og efter
        redigeringsdeadline kræves udvidede rettigheder.
        """
        # Der skal altid angives en årsag, så sletningen kan spores
        if not reason or not reason.strip():
            # Kast fejl
            raise InvalidChange("Der skal angives en årsag til sletningen")
        # Efter deadline kræves udvidede rettigheder
        if now > self.edit_deadline and not has_extended_rights:
            # Kast fejl
            raise EditDeadlinePassed(
                f"Redigeringsdeadline ({self.edit_deadline.isoformat()}) er overskredet. Sletning kræver udvidede rettigheder."
            )
        # Udsend "ProductDataDeleted" - eventet er sporet efter sletningen, når produktet er væk
        self._record(
            ProductDataDeleted(
                # Produktets id
                product_id=self.product_id,
                # SKU
                sku=str(self.sku),
                # Navn
                name=self.name,
                # Leverandør
                supplier_id=self.supplier_id,
                # Hvem
                deleted_by=deleted_by,
                # Hvorfor
                reason=reason.strip(),
            )
        )

    def _value_as_text(self, field: str) -> str | None:
        """Laver et felts værdi om til tekst, så den kan gemmes i ændringsloggen."""
        # BOM laves om til JSON-tekst
        if field == "bom":
            # json.dumps laver listen om til tekst
            return json.dumps([line.to_dict() for line in self.bom], ensure_ascii=False)
        # Hent værdien
        value = getattr(self, field)
        # None forbliver None, alt andet laves om til tekst
        return None if value is None else str(value)

    # ------------------------------------------------------------------
    # Synkronisering
    # ------------------------------------------------------------------
    def ensure_can_sync(self) -> None:
        """Forretningsregel: Data må kun synkroniseres til AX/Product Tool, når de er validerede."""
        # Tjek status
        if self.validation_status != ValidationStatus.VALIDATED:
            # Kast fejl
            raise ProductNotValidated(f"Produkt {self.sku} er ikke valideret og kan ikke synkroniseres")

    def record_sync_success(self, system: SyncSystem, at: datetime) -> None:
        """Registrerer at overførslen til et system lykkedes."""
        # Tjek at det overhovedet var tilladt at synkronisere
        self.ensure_can_sync()
        # Erstat den gamle status med en ny (value objects ændres ikke)
        self.sync_statuses[system] = self.sync_statuses[system].succeeded(at)
        # Udsend "ProductDataSynced"
        self._record(ProductDataSynced(product_id=self.product_id, system=system.value))

    def record_sync_failure(self, system: SyncSystem, at: datetime, error: str) -> None:
        """Registrerer at overførslen til et system fejlede."""
        # Erstat den gamle status med en ny fejlstatus
        self.sync_statuses[system] = self.sync_statuses[system].failed(at, error)
        # Udsend "SyncFailed" med antal forsøg, så retry-politikken ved hvornår den skal stoppe
        self._record(
            SyncFailed(
                # Produktets id
                product_id=self.product_id,
                # Systemet
                system=system.value,
                # Fejlbeskeden
                reason=error,
                # Antal fejlede forsøg
                failed_attempts=self.sync_statuses[system].failed_attempts,
            )
        )

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------
    def _record(self, event: DomainEvent) -> None:
        """Gemmer et event midlertidigt, indtil repository'et lægger det i outboxen."""
        # Tilføj eventet til listen
        self._pending_events.append(event)

    def pull_events(self) -> list[DomainEvent]:
        """Henter og tømmer listen af nye events (kaldes af repository'et ved gem)."""
        # Tag en kopi af listen
        events = list(self._pending_events)
        # Tøm listen så eventsene ikke gemmes to gange
        self._pending_events.clear()
        # Returnér kopien
        return events
