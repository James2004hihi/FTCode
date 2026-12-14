"""Domain services i Product Information Management.

En domain service indeholder forretningslogik, der ikke naturligt hører til
ét aggregat. Den er tilstandsløs: den gemmer intet selv, men afgør kun en
regel ud fra det, den får ind (Khononov, 2022).
"""

# Iterable er typen for "noget man kan løbe igennem" (liste, mængde osv.)
from typing import Iterable

# Product-aggregatet og valideringsstatus
from app.pim.domain.product import Product, ValidationStatus
# Value objects
from app.pim.domain.value_objects import Sku, SyncState


class SkuUniquenessService:
    """Reglen om unikke SKU'er kræver kendskab til ALLE produkter - det kan ét produkt ikke vide."""

    @staticmethod
    def is_unique(sku: Sku, existing_skus: Iterable[str]) -> bool:
        """Returnerer True hvis SKU'en ikke allerede er i brug."""
        # Tjek om SKU'ens tekst findes blandt de eksisterende
        return str(sku) not in set(existing_skus)


class ValidationRiskService:
    """Vurderer risikoen for at et produkt fejler i validering/synkronisering.

    I target-designet (figur 18) er dette tænkt som en ML-model trænet på
    historiske data om leverandører og forsinkelser. I MVP'en er det en
    simpel regelbaseret pladsholder, så dashboardet kan vise et risikotal.
    """

    @staticmethod
    def predict_validation_failure(product: Product) -> float:
        """Returnerer en risikoscore mellem 0.0 (lav) og 1.0 (høj)."""
        # Start med ingen risiko
        score = 0.0
        # Hvert manglende felt øger risikoen (der er 4 obligatoriske felter)
        score += 0.15 * len(product.missing_fields)
        # Er valideringen allerede fejlet, er risikoen højere
        if product.validation_status == ValidationStatus.FAILED:
            # Læg 0.2 til
            score += 0.2
        # Fejlede synkroniseringer øger også risikoen
        for status in product.sync_statuses.values():
            # Kun systemer der er fejlet
            if status.state == SyncState.FAILED:
                # Læg 0.1 til pr. fejlet forsøg
                score += 0.1 * status.failed_attempts
        # Begræns scoren til højst 1.0 og rund af til 2 decimaler
        return round(min(score, 1.0), 2)
