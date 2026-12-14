"""Composition root - her kobles alle dele af løsningen sammen.

Det er KUN her, at vi bestemmer hvilke konkrete adaptere portene får
(fx SQL-database og AX-adapter). Vil man udskifte en teknologi, ændres
det her - ikke i domænet.
"""

# dataclass bruges til at samle alle dele i ét objekt
from dataclasses import dataclass
# os bruges til at læse miljøvariabler
import os

# Engine-typen fra SQLAlchemy
from sqlalchemy.engine import Engine
# sessionmaker-typen
from sqlalchemy.orm import sessionmaker

# Simulerede legacy-systemer
from app.legacy_simulators.systems import AxErpSimulator, ProductToolSimulator
# Handlers
from app.pim.application.handlers import (
    ChangeProductDataHandler,
    DeleteProductDataHandler,
    RegisterProductDataHandler,
    SyncProductDataHandler,
    ValidateProductDataHandler,
)
# Læse-forespørgsler
from app.pim.application.queries import ProductQueries
# Anti-corruption layer-adaptere
from app.pim.infrastructure.legacy_adapters import AxAdapter, ProductToolAdapter
# Database-adapteren (UnitOfWork)
from app.pim.infrastructure.repository import SqlUnitOfWork
# Databaseopsætning
from app.shared.database import create_db_engine, create_session_factory, create_tables, get_database_url
# Outbox og event-bus
from app.shared.outbox import EventBus, OutboxRelay
# Supplier Collaboration-stubben
from app.supplier_collaboration.listener import SupplierCollaborationListener


@dataclass
class Container:
    """Samler alle de færdigt opsatte dele, så API og scripts kan bruge dem."""

    # Databaseforbindelsen
    engine: Engine
    # Sessionfabrikken
    session_factory: sessionmaker
    # Simuleret AX
    ax: AxErpSimulator
    # Simuleret Product Tool
    product_tool: ProductToolSimulator
    # Handler: registrér
    register: RegisterProductDataHandler
    # Handler: validér
    validate: ValidateProductDataHandler
    # Handler: ændr
    change: ChangeProductDataHandler
    # Handler: slet
    delete: DeleteProductDataHandler
    # Handler: synkronisér
    sync: SyncProductDataHandler
    # Læse-forespørgsler
    queries: ProductQueries
    # Outbox-relay
    relay: OutboxRelay
    # Supplier Collaboration
    supplier_collaboration: SupplierCollaborationListener


def build_container(
    database_url: str | None = None,
    product_tool_failure_rate: float | None = None,
    product_tool_latency: float | None = None,
) -> Container:
    """Bygger hele applikationen. Parametre kan overskrive miljøvariabler (bruges i tests)."""
    # Database-adresse: parameter, ellers miljøvariabel/standard
    url = database_url or get_database_url()
    # Opret forbindelse
    engine = create_db_engine(url)
    # Opret tabeller hvis de mangler
    create_tables(engine)
    # Sessionfabrik
    session_factory = create_session_factory(engine)

    # Fejlrate for Product Tool: parameter, ellers miljøvariabel, ellers 0
    failure_rate = product_tool_failure_rate if product_tool_failure_rate is not None else float(os.getenv("PRODUCT_TOOL_FAILURE_RATE", "0"))
    # Forsinkelse for Product Tool: parameter, ellers miljøvariabel, ellers 0
    latency = product_tool_latency if product_tool_latency is not None else float(os.getenv("PRODUCT_TOOL_LATENCY_SECONDS", "0"))
    # Opret simuleret AX
    ax = AxErpSimulator()
    # Opret simuleret Product Tool
    product_tool = ProductToolSimulator(failure_rate=failure_rate, latency_seconds=latency)

    # Funktion der laver en ny UnitOfWork (en ny transaktion) hver gang den kaldes
    def uow_factory() -> SqlUnitOfWork:
        # Ny UnitOfWork med vores sessionfabrik
        return SqlUnitOfWork(session_factory)

    # Opret handlers
    register = RegisterProductDataHandler(uow_factory)
    # Validering
    validate = ValidateProductDataHandler(uow_factory)
    # Ændring
    change = ChangeProductDataHandler(uow_factory)
    # Sletning
    delete = DeleteProductDataHandler(uow_factory)
    # Synkronisering med de to adaptere (anti-corruption layer)
    sync = SyncProductDataHandler(uow_factory, [AxAdapter(ax), ProductToolAdapter(product_tool)])
    # Supplier Collaboration-stub
    supplier_collaboration = SupplierCollaborationListener(session_factory)

    # Opret event-bussen
    bus = EventBus()
    # Policy: når et produkt registreres -> validér automatisk
    bus.subscribe("ProductDataRegistered", validate.on_event)
    # Policy: når et produkt ændres -> validér igen
    bus.subscribe("ProductDataChanged", validate.on_event)
    # Policy: når data er valideret -> synkronisér til AX og Product Tool
    bus.subscribe("ProductDataValidated", sync.on_validated)
    # Policy: når synkronisering fejler -> prøv igen (op til 3 gange)
    bus.subscribe("SyncFailed", sync.on_sync_failed)
    # Supplier Collaboration lytter på manglende information (og kontakter leverandøren)
    bus.subscribe("ValidationFailed", supplier_collaboration.on_validation_failed)
    # Policy: når et produkt slettes -> Supplier Collaboration fjerner sine anmodninger om det
    bus.subscribe("ProductDataDeleted", supplier_collaboration.on_product_deleted)
    # Policy: når et produkt slettes -> fjern det også fra AX og Product Tool
    bus.subscribe("ProductDataDeleted", sync.on_deleted)

    # Returnér den samlede container
    return Container(
        # Database
        engine=engine,
        # Sessioner
        session_factory=session_factory,
        # AX
        ax=ax,
        # Product Tool
        product_tool=product_tool,
        # Handlers
        register=register,
        # Validering
        validate=validate,
        # Ændring
        change=change,
        # Sletning
        delete=delete,
        # Synkronisering
        sync=sync,
        # Forespørgsler
        queries=ProductQueries(uow_factory, session_factory),
        # Relay der sender outbox-events ud på bussen
        relay=OutboxRelay(session_factory, bus),
        # Supplier Collaboration
        supplier_collaboration=supplier_collaboration,
    )
