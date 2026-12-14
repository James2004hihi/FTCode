"""Basisklassen for domain events.

Et domain event beskriver noget, der ER sket i forretningen (datid),
fx "ProductDataValidated". Andre moduler kan reagere på events uden at
kende det modul, der udsendte dem (Khononov, 2022).
"""

# dataclass laver automatisk __init__ osv.; field bruges til standardværdier; fields til at løbe felterne igennem
from dataclasses import dataclass, field, fields
# datetime bruges til tidspunktet hvor eventet skete
from datetime import datetime
# Enum bruges til at genkende enum-værdier, når eventet skal laves om til JSON
from enum import Enum
# uuid bruges til at give hvert event et unikt id
import uuid

# Vores egen hjælpefunktion til at få tiden i UTC
from app.shared.clock import utcnow


# frozen=True betyder at et event ikke kan ændres, når det først er oprettet (det er jo sket)
# kw_only=True betyder at felterne skal angives med navn, fx ProductDataRegistered(product_id="...")
@dataclass(frozen=True, kw_only=True)
class DomainEvent:
    """Fælles felter for alle domain events."""

    # Unikt id for eventet; bruges til at sikre at samme event ikke behandles to gange
    event_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    # Hvornår eventet skete
    occurred_at: datetime = field(default_factory=utcnow)

    @property
    def event_type(self) -> str:
        """Navnet på eventet, fx 'ProductDataValidated'."""
        # Klassens navn bruges som eventtype
        return type(self).__name__

    def payload(self) -> dict:
        """Eventets data som en JSON-venlig dictionary (gemmes i outboxen)."""
        # Tom dictionary som vi fylder op
        data: dict = {}
        # Løb alle felter igennem på eventet
        for f in fields(self):
            # event_id og occurred_at gemmes i egne kolonner i outboxen, så de springes over her
            if f.name in ("event_id", "occurred_at"):
                # Gå videre til næste felt
                continue
            # Hent feltets værdi
            value = getattr(self, f.name)
            # Gør værdien JSON-venlig og gem den
            data[f.name] = _to_json_value(value)
        # Returnér den færdige dictionary
        return data


def _to_json_value(value):
    """Konverterer Python-værdier til noget, der kan gemmes som JSON."""
    # Tidspunkter laves om til tekst i ISO-format, fx "2026-12-14T10:00:00+00:00"
    if isinstance(value, datetime):
        # isoformat() giver standardformatet
        return value.isoformat()
    # Enums gemmes som deres tekstværdi, fx "AX"
    if isinstance(value, Enum):
        # .value er den tekst, enum'en står for
        return value.value
    # Tuples og lister laves om til lister, og hvert element konverteres også
    if isinstance(value, (list, tuple)):
        # List comprehension: kør funktionen på hvert element
        return [_to_json_value(v) for v in value]
    # Alt andet (tekst, tal, bool, None) kan gemmes direkte
    return value
