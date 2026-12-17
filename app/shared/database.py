"""Opsætning af databaseforbindelsen.

Databasen er PostgreSQL hos Neon. Adressen står i miljøvariablen DATABASE_URL.
Er den ikke sat (fx når API'et startes direkte med Python), læses den fra
filen .env.local i projektmappen, som "neon init" har lavet.
Testene sætter selv DATABASE_URL til en midlertidig SQLite-fil.
"""

# os bruges til at læse miljøvariabler
import os
# Path bruges til at finde .env.local uafhængigt af styresystem
from pathlib import Path

# create_engine laver forbindelsen til databasen
from sqlalchemy import String, create_engine
# Engine er typen for en databaseforbindelse
from sqlalchemy.engine import Engine
# UUID-typen i PostgreSQL
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
# DeclarativeBase er basisklassen for tabeller; sessionmaker laver "sessioner" (en samtale med databasen)
from sqlalchemy.orm import DeclarativeBase, sessionmaker

# Filen med Neon-forbindelsen (i projektmappen, to niveauer over denne fil)
ENV_LOCAL_PATH = Path(__file__).resolve().parent.parent.parent / ".env.local"
# Skemafilen med hele strukturen for PIM (i mappen db i projektmappen)
PIM_SCHEMA_FILE = Path(__file__).resolve().parent.parent.parent / "db" / "pim_schema.sql"
# Skemaet alle PIM-tabeller ligger i
PIM_SCHEMA = "pim"
# UUID-kolonner: i PostgreSQL bruges den rigtige uuid-type, i SQLite (tests) bruges tekst.
# as_uuid=False betyder at værdierne altid kommer ud som tekst, ligesom resten af koden forventer.
UUID_COLUMN = String(36).with_variant(PG_UUID(as_uuid=False), "postgresql")


class Base(DeclarativeBase):
    """Fælles basisklasse for alle tabeller i løsningen."""

    # Ingen ekstra indhold; klassen samler blot alle tabeldefinitioner ét sted
    pass


def _read_env_local(key: str) -> str | None:
    """Finder en værdi (fx DATABASE_URL) i .env.local. Returnerer None, hvis den ikke findes."""
    # Ingen fil, ingen værdi
    if not ENV_LOCAL_PATH.exists():
        # Ingen fil betyder ingen værdi
        return None
    # Gå filen igennem linje for linje (formatet er NAVN=værdi eller NAVN="værdi")
    for line in ENV_LOCAL_PATH.read_text(encoding="utf-8").splitlines():
        # Del linjen ved det første lighedstegn
        name, _, value = line.strip().partition("=")
        # Er det den værdi, vi leder efter, fjernes eventuelle anførselstegn
        if name.strip() == key:
            # Returnér værdien uden anførselstegn omkring
            return value.strip().strip('"').strip("'")
    # Værdien stod ikke i filen
    return None


def get_database_url() -> str:
    """Finder database-adressen: først miljøvariablen DATABASE_URL, ellers .env.local."""
    # Miljøvariablen vinder (Docker og testene sætter den)
    url = os.getenv("DATABASE_URL") or _read_env_local("DATABASE_URL")
    # Uden adresse kan løsningen ikke køre, så vi forklarer tydeligt hvad der mangler
    if not url:
        # Stop programmet med en forklaring
        raise RuntimeError(
            "DATABASE_URL mangler. Kør 'neon init' i projektmappen (se README), så .env.local bliver lavet."
        )
    # Neon og andre udbydere giver adressen som "postgresql://" eller "postgres://".
    # SQLAlchemy skal have at vide, at driveren er psycopg (version 3), så vi retter starten.
    for prefix in ("postgresql://", "postgres://"):
        # Kun hvis adressen starter med en af de korte former
        if url.startswith(prefix):
            # Erstat starten med den fulde form
            return "postgresql+psycopg://" + url[len(prefix):]
    # Ellers bruges adressen som den er (fx SQLite eller en der allerede har +psycopg)
    return url


def create_db_engine(database_url: str) -> Engine:
    """Opretter forbindelsen til databasen."""
    # Opret forbindelsen (det sker længere nede; her samler vi bare indstillingerne)
    # Ekstra indstillinger til forbindelsen
    connect_args = {}
    # SQLite kræver denne indstilling, når flere tråde (fx webserveren) bruger samme forbindelse
    if database_url.startswith("sqlite"):
        # Tillad brug fra flere tråde
        connect_args["check_same_thread"] = False
    # Neons "pooler"-adresse går gennem PgBouncer, som ikke altid tåler psycopg's
    # automatiske prepared statements. Dem slår vi fra for en sikkerheds skyld.
    if database_url.startswith("postgresql") and "-pooler." in database_url:
        # None betyder: forbered aldrig forespørgsler på serveren
        connect_args["prepare_threshold"] = None
    # Opret selve forbindelsen
    # pool_pre_ping tester forbindelsen før brug: Neon lukker forbindelser, der har ligget ubrugt hen,
    # og uden testen fejler første forespørgsel bagefter med "SSL connection has been closed"
    engine = create_engine(database_url, connect_args=connect_args, pool_pre_ping=True)
    # SQLite kender ikke skemaer. Derfor fjernes skemanavnet "pim" når der bruges SQLite (fx i tests)
    if database_url.startswith("sqlite"):
        # Erstat skemaet med "intet skema"
        engine = engine.execution_options(schema_translate_map={PIM_SCHEMA: None})
    # Returnér forbindelsen
    return engine


def create_session_factory(engine: Engine) -> sessionmaker:
    """Laver en 'fabrik' der kan oprette nye database-sessioner."""
    # expire_on_commit=False betyder at objekter stadig kan læses efter commit
    return sessionmaker(bind=engine, expire_on_commit=False)


def create_tables(engine: Engine) -> None:
    """Opretter strukturen i databasen, hvis den ikke allerede findes."""
    # I PostgreSQL bruges skemafilen db/pim_schema.sql, så databasen får præcis den struktur, der er beskrevet der
    if engine.dialect.name == "postgresql":
        # Tjek om skemaet pim allerede findes
        with engine.begin() as connection:
            # Spørg databasen om skemaet findes
            exists = connection.exec_driver_sql(
                "SELECT 1 FROM information_schema.schemata WHERE schema_name = %(name)s", {"name": PIM_SCHEMA}
            ).first()
        # Findes skemaet ikke, køres hele skemafilen
        if exists is None:
            # Læs filen
            script = PIM_SCHEMA_FILE.read_text(encoding="utf-8")
            # Kør alle sætningerne i filen i én transaktion
            with engine.begin() as connection:
                connection.exec_driver_sql(script)
        # Færdig for PostgreSQL
        return
    # Importerne her sørger for at alle tabelklasser er "registreret" hos Base, før tabellerne oprettes
    import app.pim.infrastructure.orm  # noqa: F401  (PIM-tabeller)
    # Outbox-tabellen
    import app.shared.outbox  # noqa: F401
    # create_all opretter kun tabeller, der mangler (bruges i SQLite til tests)
    Base.metadata.create_all(engine)
