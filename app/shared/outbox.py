"""Outbox-mønsteret: events gemmes sikkert, før de sendes videre.

Problemet: Hvis vi gemmer et produkt og bagefter sender et event, kan
applikationen gå ned midt imellem - så er eventet tabt.

Løsningen: Eventet gemmes i tabellen 'outbox_event' i SAMME transaktion
som produktet. En "relay" læser derefter tabellen og sender eventsene
videre til de moduler, der lytter. Først når det er lykkedes, markeres
eventet som publiceret.

Konsekvens: Et event kan i sjældne tilfælde blive leveret mere end én gang
(at-least-once). Derfor skal de modtagende handlers kunne tåle dubletter.
"""

# logging bruges til at skrive hvad der sker (observability)
import logging
# threading bruges til en lås, så kun én relay kører ad gangen
import threading
# defaultdict er en dictionary der automatisk opretter en tom liste for nye nøgler
from collections import defaultdict
# Callable er typen for en funktion
from typing import Callable

# Kolonnetyper og funktioner fra SQLAlchemy
from sqlalchemy import JSON, DateTime, Integer, String, func, select
# Mapped og mapped_column bruges til at definere kolonner; Session er en database-session
from sqlalchemy.orm import Mapped, Session, mapped_column, sessionmaker

# Fælles basisklasse for tabeller
from app.shared.database import Base
# Basisklassen for events
from app.shared.events import DomainEvent
# Hjælpefunktion til UTC-tid
from app.shared.clock import utcnow

# Logger for dette modul; navnet bliver "app.shared.outbox"
logger = logging.getLogger(__name__)

# En subscriber er en funktion der modtager (event_id, payload) og ikke returnerer noget
Subscriber = Callable[[str, dict], None]


class OutboxEventRow(Base):
    """Tabellen 'outbox_event': events der venter på at blive sendt videre."""

    # Navnet på tabellen i databasen
    __tablename__ = "outbox_event"

    # Fortløbende nummer; bruges til at sende events i den rækkefølge de skete
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # Eventets unikke id (unique=True sikrer at samme event ikke gemmes to gange)
    event_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    # Hvilket modul der udsendte eventet, fx "pim"
    module: Mapped[str] = mapped_column(String(50), nullable=False)
    # Eventets navn, fx "ValidationFailed"
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    # Eventets data gemt som JSON
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    # Hvornår eventet skete
    occurred_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False)
    # Hvornår eventet blev sendt videre; None betyder "venter stadig"
    published_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Antal mislykkede forsøg på at sende eventet videre
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


def add_events_to_outbox(session: Session, module: str, events: list[DomainEvent]) -> None:
    """Lægger events i outboxen. Kaldes i SAMME transaktion som aggregatet gemmes."""
    # Gå alle events igennem
    for event in events:
        # Opret en ny række i outbox-tabellen og tilføj den til sessionen
        session.add(
            OutboxEventRow(
                # Eventets unikke id
                event_id=event.event_id,
                # Modulet der udsendte det
                module=module,
                # Eventets navn
                event_type=event.event_type,
                # Eventets data
                payload=event.payload(),
                # Tidspunktet
                occurred_at=event.occurred_at,
                # Antal forsøg starter på 0
                attempts=0,
            )
        )


def count_pending(session: Session) -> int:
    """Tæller hvor mange events der endnu ikke er sendt videre (bruges på dashboardet)."""
    # SELECT COUNT(*) FROM outbox_event WHERE published_at IS NULL
    return session.scalar(select(func.count()).select_from(OutboxEventRow).where(OutboxEventRow.published_at.is_(None)))


def latest_events(session: Session, event_type: str, limit: int = 20) -> list[dict]:
    """Henter de nyeste events af én type, fx "ProductDataDeleted" (bruges på dashboardet)."""
    # SELECT * FROM outbox_event WHERE event_type = :type ORDER BY id DESC LIMIT :limit
    rows = session.scalars(
        select(OutboxEventRow).where(OutboxEventRow.event_type == event_type).order_by(OutboxEventRow.id.desc()).limit(limit)
    ).all()
    # Returnér tidspunkt og data for hvert event
    return [{"occurred_at": r.occurred_at.isoformat(), **r.payload} for r in rows]


class EventBus:
    """En simpel 'postcentral' inde i applikationen.

    Moduler tilmelder sig de eventtyper, de vil høre om. Da løsningen er en
    modulær monolit, kører det hele i samme proces. Senere kan bussen
    udskiftes med fx RabbitMQ eller Kafka uden at ændre modulerne.
    """

    # Opretter en tom event-bus uden tilmeldte modtagere
    def __init__(self) -> None:
        # Nøgle: eventtype, værdi: liste af funktioner der skal kaldes
        self._subscribers: dict[str, list[Subscriber]] = defaultdict(list)

    def subscribe(self, event_type: str, subscriber: Subscriber) -> None:
        """Tilmelder en funktion til en eventtype."""
        # Tilføj funktionen til listen for den eventtype
        self._subscribers[event_type].append(subscriber)

    def publish(self, event_type: str, event_id: str, payload: dict) -> None:
        """Sender et event til alle der lytter på eventtypen."""
        # Kald hver tilmeldt funktion med eventets id og data
        for subscriber in self._subscribers.get(event_type, []):
            # Selve kaldet; fejler det, kastes undtagelsen videre til relay'en
            subscriber(event_id, payload)


class OutboxRelay:
    """Læser outboxen og sender ventende events videre via EventBus."""

    # Efter så mange mislykkede forsøg opgives et event (det logges som fejl)
    MAX_ATTEMPTS = 5

    # Opretter relay'en med adgang til databasen og bussen, som events sendes ud på
    def __init__(self, session_factory: sessionmaker, bus: EventBus) -> None:
        # Gem fabrikken så vi kan åbne nye sessioner
        self._session_factory = session_factory
        # Gem bussen som events sendes ud på
        self._bus = bus
        # Lås så kun én relay kører ad gangen. Uden den ville flere samtidige requests
        # behandle de samme events parallelt (konflikter i optimistisk låsning og for mange forbindelser)
        self._lock = threading.Lock()

    def publish_pending(self, max_rounds: int = 20) -> int:
        """Sender alle ventende events videre. Returnerer antal sendte events.

        Et event kan føre til nye events (fx Validated -> Synced), derfor
        køres der flere "runder", indtil der ikke er flere ventende.
        """
        # Vent på at en eventuel anden relay bliver færdig, før vi går i gang
        with self._lock:
            # Tæller for hvor mange events der er sendt i alt
            published_total = 0
            # Gentag op til max_rounds gange (sikkerhed mod uendelige løkker)
            for _ in range(max_rounds):
                # Send én runde og se hvor mange der blev sendt
                published = self._publish_one_round()
                # Læg dem til totalen
                published_total += published
                # Hvis intet blev sendt, er vi færdige
                if published == 0:
                    # Stop løkken
                    break
            # Returnér totalen
            return published_total

    def _publish_one_round(self) -> int:
        """Sender de events, der venter lige nu."""
        # Åbn en session for at finde ventende events
        with self._session_factory() as session:
            # Find events der ikke er publiceret og ikke har brugt alle forsøg, ældste først
            rows = session.scalars(
                select(OutboxEventRow)
                # Kun ikke-publicerede
                .where(OutboxEventRow.published_at.is_(None))
                # Kun dem der ikke er opgivet
                .where(OutboxEventRow.attempts < self.MAX_ATTEMPTS)
                # I den rækkefølge de blev gemt
                .order_by(OutboxEventRow.id)
            ).all()
            # Gem kun de oplysninger vi skal bruge, så sessionen kan lukkes
            pending = [(r.id, r.event_id, r.event_type, r.payload) for r in rows]

        # Tæller for denne runde
        published = 0
        # Gå de ventende events igennem et ad gangen
        for row_id, event_id, event_type, payload in pending:
            # Forsøg at sende eventet til modtagerne
            try:
                # Skriv i loggen hvad der sendes
                logger.info("Publicerer %s (%s)", event_type, event_id)
                # Send eventet via bussen
                self._bus.publish(event_type, event_id, payload)
            # Hvis en modtager fejler, gemmes forsøget, og eventet prøves igen senere
            except Exception:  # noqa: BLE001 - vi vil fange alle fejl her
                # Skriv fejlen i loggen med hele stacktracen
                logger.exception("Fejl ved publicering af %s (%s)", event_type, event_id)
                # Registrér det mislykkede forsøg
                self._mark_failed_attempt(row_id)
                # Gå videre til næste event
                continue
            # Lykkedes det, markeres eventet som publiceret
            self._mark_published(row_id)
            # Tæl op
            published += 1
        # Returnér hvor mange der blev sendt i denne runde
        return published

    def _mark_published(self, row_id: int) -> None:
        """Sætter published_at på et event, så det ikke sendes igen."""
        # Ny session til opdateringen
        with self._session_factory() as session:
            # Hent rækken
            row = session.get(OutboxEventRow, row_id)
            # Sæt tidspunktet for publicering
            row.published_at = utcnow()
            # Gem ændringen
            session.commit()

    def _mark_failed_attempt(self, row_id: int) -> None:
        """Tæller antal forsøg op på et event, der fejlede."""
        # Ny session til opdateringen
        with self._session_factory() as session:
            # Hent rækken
            row = session.get(OutboxEventRow, row_id)
            # Tæl forsøg op med 1
            row.attempts += 1
            # Hvis grænsen er nået, skrives det tydeligt i loggen
            if row.attempts >= self.MAX_ATTEMPTS:
                # Fejl-log så drift kan opdage problemet før brugerne gør
                logger.error("Event %s opgivet efter %s forsøg", row.event_id, row.attempts)
            # Gem ændringen
            session.commit()
