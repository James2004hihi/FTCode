"""Value objects i Product Information Management (små, uforanderlige byggesten).

Et value object er defineret alene af sine værdier og kan ikke ændres.
To BOM-linjer med samme materiale, mængde og enhed er fx ens.
Skal en værdi ændres, laves et NYT objekt i stedet.
"""

# re bruges til regulære udtryk (mønstergenkendelse i tekst)
import re
# dataclass laver automatisk __init__, __eq__ osv.; replace laver en kopi med ændrede felter
from dataclasses import dataclass, replace
# datetime bruges til tidspunkter
from datetime import datetime
# Enum bruges til faste valgmuligheder
from enum import Enum

# Fejltyper fra domænet
from app.pim.domain.errors import InvalidBomLine, InvalidSku

# En SKU er præcis 7 cifre (kan tilpasses, hvis det rigtige format er anderledes)
SKU_PATTERN = re.compile(r"^\d{7}$")

# De enheder en BOM-linje må bruge
ALLOWED_UNITS = {"g", "kg", "pcs", "m", "cm", "ml", "l"}


# frozen=True gør objektet uforanderligt
@dataclass(frozen=True)
class Sku:
    """Unikt varenummer på tværs af systemer."""

    # Selve varenummeret som tekst
    value: str

    def __post_init__(self) -> None:
        """Kører automatisk når objektet oprettes; afviser ugyldige SKU'er."""
        # Tjek formatet
        if not self.is_valid_format(self.value):
            # Kast fejl hvis formatet er forkert
            raise InvalidSku(f"SKU '{self.value}' skal bestå af præcis 7 cifre")

    @staticmethod
    def is_valid_format(value: str) -> bool:
        """Returnerer True hvis teksten har det rigtige SKU-format."""
        # Tjek at det er tekst, og at mønsteret passer
        return isinstance(value, str) and bool(SKU_PATTERN.match(value))

    def __str__(self) -> str:
        """Gør at str(sku) blot giver varenummeret."""
        # Returnér værdien
        return self.value


@dataclass(frozen=True)
class BomLine:
    """En linje i styklisten (Bill of Materials): materiale, mængde og enhed."""

    # Materialets navn, fx "Plastik"
    material: str
    # Mængden, fx 120
    quantity: float
    # Enheden, fx "g"
    unit: str

    def __post_init__(self) -> None:
        """Validerer linjen når den oprettes."""
        # Materialet må ikke være tomt
        if not self.material or not self.material.strip():
            # Kast fejl
            raise InvalidBomLine("Materiale skal udfyldes")
        # Mængden skal være større end 0
        if self.quantity is None or self.quantity <= 0:
            # Kast fejl
            raise InvalidBomLine(f"Mængden for '{self.material}' skal være større end 0")
        # Enheden skal være en af de tilladte
        if len(self.material) > 200:
            # Materialet må højst være 200 tegn (skemaet)
            raise InvalidBomLine("Materialets navn må højst være 200 tegn")
        if self.unit not in ALLOWED_UNITS:
            # Kast fejl med listen af gyldige enheder
            raise InvalidBomLine(f"Enheden '{self.unit}' er ikke tilladt. Brug en af: {sorted(ALLOWED_UNITS)}")

    def to_dict(self) -> dict:
        """Returnerer linjen som dictionary (bruges i API-svar og ændringsloggen)."""
        # Byg dictionary med de tre værdier
        return {"material": self.material, "quantity": self.quantity, "unit": self.unit}


class SyncSystem(str, Enum):
    """De eksterne systemer produktdata synkroniseres til."""

    # AX ERP-systemet
    AX = "AX"
    # Product Tool
    PRODUCT_TOOL = "PRODUCT_TOOL"


class SyncState(str, Enum):
    """Resultatet af seneste synkronisering."""

    # Endnu ikke forsøgt
    NOT_SYNCED = "PENDING"
    # Seneste forsøg lykkedes
    SUCCEEDED = "SUCCEEDED"
    # Seneste forsøg fejlede
    FAILED = "FAILED"


@dataclass(frozen=True)
class SyncStatus:
    """Synkroniseringsstatus for ét system (AX eller Product Tool).

    Statussen ændres aldrig - succeeded() og failed() returnerer en NY status,
    som erstatter den gamle.
    """

    # Hvilket system statussen gælder for
    system: SyncSystem
    # Resultatet af seneste forsøg
    state: SyncState = SyncState.NOT_SYNCED
    # Tidspunktet for seneste forsøg
    last_attempt_at: datetime | None = None
    # Antal fejlede forsøg i træk (nulstilles ved succes)
    failed_attempts: int = 0
    # Fejlbesked fra seneste fejl
    last_error: str | None = None

    def succeeded(self, at: datetime) -> "SyncStatus":
        """Returnerer en ny status der siger 'lykkedes'."""
        # replace() laver en kopi med de angivne felter ændret
        return replace(self, state=SyncState.SUCCEEDED, last_attempt_at=at, failed_attempts=0, last_error=None)

    def failed(self, at: datetime, error: str) -> "SyncStatus":
        """Returnerer en ny status der siger 'fejlede' og tæller forsøg op."""
        # Kopi med fejlstatus og et forsøg mere
        return replace(self, state=SyncState.FAILED, last_attempt_at=at, failed_attempts=self.failed_attempts + 1, last_error=error)
