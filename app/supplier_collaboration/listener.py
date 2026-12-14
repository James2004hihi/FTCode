"""Supplier Collaboration - STUB (ikke fuldt implementeret i MVP'en).

Jf. afsnit 3: Supplier Collaboration indgår i target-designet, men MVP'en
afgrænses til PIM. Modulet modtager dog allerede PIM's 'ValidationFailed'
via outboxen og registrerer en "informationsanmodning" til leverandøren.
I den fulde løsning ville InformationRequest-aggregatet (figur 19) her
sende en e-mail, sætte en deadline og automatisk rykke leverandøren.

Modulet har sin EGEN tabel (præfiks 'sc_') og kender kun produktets id -
ikke PIM's interne model. Det er hele pointen med bounded contexts.
"""

# logging bruges til at skrive hvad der sker
import logging

# Kolonnetyper og select fra SQLAlchemy
from sqlalchemy import JSON, DateTime, Integer, String, delete, select
# IntegrityError kastes hvis en unik nøgle overtrædes
from sqlalchemy.exc import IntegrityError
# Kolonnedefinition og sessionfabrik
from sqlalchemy.orm import Mapped, mapped_column, sessionmaker

# Fælles basisklasse for tabeller
from app.shared.database import Base
# UTC-tid
from app.shared.clock import utcnow

# Logger for modulet
logger = logging.getLogger(__name__)


class InformationRequestRow(Base):
    """Tabellen sc_information_request: anmodninger der skal sendes til leverandøren."""

    # Tabellens navn
    __tablename__ = "sc_information_request"

    # Fortløbende id
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # Id på det event der udløste anmodningen. unique=True gør modtagelsen idempotent:
    # leveres samme event to gange, oprettes der ikke to anmodninger
    source_event_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # Produktet (kun en reference - ikke produktdata)
    product_id: Mapped[str] = mapped_column(String(36), nullable=False)
    # SKU (til visning)
    sku: Mapped[str] = mapped_column(String(20), nullable=False)
    # Leverandøren der skal kontaktes
    supplier_id: Mapped[str] = mapped_column(String(50), nullable=False)
    # Hvad der mangler
    missing_fields: Mapped[list] = mapped_column(JSON, nullable=False)
    # Hvornår anmodningen blev oprettet
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False)


class SupplierCollaborationListener:
    """Lytter på PIM's events og opretter informationsanmodninger."""

    def __init__(self, session_factory: sessionmaker) -> None:
        # Gem sessionfabrikken
        self._session_factory = session_factory

    def on_validation_failed(self, event_id: str, payload: dict) -> None:
        """Reagerer på ValidationFailed fra PIM."""
        # Åbn en session
        with self._session_factory() as session:
            # Tjek om eventet allerede er behandlet (idempotens)
            already = session.scalar(select(InformationRequestRow).where(InformationRequestRow.source_event_id == event_id))
            # Er det behandlet, gør vi intet
            if already is not None:
                # Log og stop
                logger.info("Event %s allerede behandlet - springes over", event_id)
                # Stop
                return
            # Opret anmodningen
            session.add(
                InformationRequestRow(
                    # Eventets id
                    source_event_id=event_id,
                    # Produkt
                    product_id=payload["product_id"],
                    # SKU
                    sku=payload["sku"],
                    # Leverandør
                    supplier_id=payload["supplier_id"],
                    # Manglende felter
                    missing_fields=list(payload["missing_fields"]),
                    # Tidspunkt
                    created_at=utcnow(),
                )
            )
            # Forsøg at gemme
            try:
                # COMMIT
                session.commit()
            # Hvis en anden tråd nåede at gemme samme event samtidig, ignoreres det
            except IntegrityError:
                # Fortryd
                session.rollback()
                # Stop
                return
        # Her ville den rigtige løsning sende en e-mail via EmailPort (figur 19)
        logger.info("[Supplier Collaboration] Anmodning til leverandør %s om %s for SKU %s", payload["supplier_id"], payload["missing_fields"], payload["sku"])

    def on_product_deleted(self, event_id: str, payload: dict) -> None:
        """Reagerer på ProductDataDeleted fra PIM: anmodninger om et slettet produkt fjernes.

        Idempotent: leveres eventet igen, er der bare intet at slette.
        """
        # Åbn en session
        with self._session_factory() as session:
            # DELETE FROM sc_information_request WHERE product_id = :id
            result = session.execute(delete(InformationRequestRow).where(InformationRequestRow.product_id == payload["product_id"]))
            # Gem
            session.commit()
        # Log hvor mange der blev fjernet
        logger.info("[Supplier Collaboration] %s anmodning(er) for slettet SKU %s fjernet", result.rowcount, payload["sku"])

    def list_requests(self) -> list[dict]:
        """Returnerer alle anmodninger (vises i API'et)."""
        # Åbn en session
        with self._session_factory() as session:
            # Hent alle anmodninger, nyeste først
            rows = session.scalars(select(InformationRequestRow).order_by(InformationRequestRow.id.desc())).all()
            # Lav dem om til dictionaries
            return [
                {
                    # Id
                    "id": r.id,
                    # Produkt
                    "product_id": r.product_id,
                    # SKU
                    "sku": r.sku,
                    # Leverandør
                    "supplier_id": r.supplier_id,
                    # Mangler
                    "missing_fields": r.missing_fields,
                    # Tidspunkt
                    "created_at": r.created_at.isoformat(),
                }
                # For hver række
                for r in rows
            ]
