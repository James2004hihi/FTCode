"""Entiteter i Product Information Management.

En entitet har sin egen identitet. To ændringer med samme indhold er stadig
to forskellige ændringer, fordi hver ændring skal kunne spores individuelt.
"""

# dataclass laver __init__ automatisk; field bruges til standardværdier
from dataclasses import dataclass, field
# datetime bruges til tidspunktet for ændringen
from datetime import datetime
# uuid bruges til at give hver ændring et unikt id
import uuid


# eq=False betyder at vi selv bestemmer hvornår to entiteter er ens (se __eq__ nedenfor)
@dataclass(eq=False)
class ChangeLogEntry:
    """Én registreret ændring: hvem ændrede hvad, hvornår og hvorfor (sporbarhed)."""

    # Hvem der foretog ændringen
    changed_by: str
    # Hvornår ændringen skete
    changed_at: datetime
    # Hvilket felt der blev ændret, fx "customs_code"
    changed_field: str
    # Værdien før ændringen (som tekst)
    old_value: str | None
    # Værdien efter ændringen (som tekst)
    new_value: str | None
    # Hvorfor ændringen blev foretaget
    reason: str
    # Unikt id for ændringen; genereres automatisk
    entry_id: str = field(default_factory=lambda: str(uuid.uuid4()))

    def __eq__(self, other: object) -> bool:
        """To ændringer er ens, hvis de har samme id (det kendetegner en entitet)."""
        # Sammenlign kun med andre ChangeLogEntry-objekter
        if not isinstance(other, ChangeLogEntry):
            # Andre typer er aldrig ens
            return NotImplemented
        # Sammenlign id'erne
        return self.entry_id == other.entry_id

    def __hash__(self) -> int:
        """Gør at objektet kan bruges i mængder (set); baseret på id."""
        # Hash af id'et
        return hash(self.entry_id)
