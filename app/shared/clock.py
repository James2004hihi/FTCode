"""Hjælpefunktioner til tid.

Alle tidspunkter i løsningen gemmes i UTC, så der ikke opstår forvirring
mellem tidszoner (fx København og Shanghai-kontoret).
"""

# datetime bruges til tidspunkter, timezone til at angive UTC
from datetime import datetime, timezone


def utcnow() -> datetime:
    """Returnerer det aktuelle tidspunkt i UTC."""
    # datetime.now(timezone.utc) giver et tidspunkt, der "ved" at det er UTC
    return datetime.now(timezone.utc)


def as_utc(value: datetime | None) -> datetime | None:
    """Sikrer at et tidspunkt har tidszonen UTC.

    SQLite gemmer ikke tidszoner, så tidspunkter læst fra databasen kan
    mangle den. Uden tidszone kan de ikke sammenlignes med utcnow().
    """
    # Hvis der ikke er nogen værdi, returneres None uændret
    if value is None:
        # Intet at konvertere
        return None
    # Hvis tidspunktet mangler tidszone, antager vi at det er UTC
    if value.tzinfo is None:
        # replace() laver en kopi med tidszonen sat til UTC
        return value.replace(tzinfo=timezone.utc)
    # Ellers konverteres det til UTC (hvis det fx var i dansk tid)
    return value.astimezone(timezone.utc)
