"""Domain services i Product Information Management.

En domain service indeholder forretningslogik, der ikke naturligt hører til
ét aggregat. Den er tilstandsløs: den gemmer intet selv, men afgør kun en
regel ud fra det, den får ind.
"""

# datetime bruges til registreringstidspunktet
from datetime import datetime
# Iterable er typen for "noget man kan løbe igennem" (liste, mængde osv.)
from typing import Iterable

# Product-aggregatet
from app.pim.domain.product import Product
# Risikomodellen og dens byggesten
from app.pim.domain.risk import RiskAssessment, RiskFeatures, RiskModel, SupplierHistory
# Value object for SKU
from app.pim.domain.value_objects import Sku


class SkuUniquenessService:
    """Reglen om unikke SKU'er kræver kendskab til ALLE produkter - det kan ét produkt ikke vide."""

    @staticmethod
    def is_unique(sku: Sku, existing_skus: Iterable[str]) -> bool:
        """Returnerer True hvis SKU'en ikke allerede er i brug."""
        # Tjek om SKU'ens tekst findes blandt de eksisterende
        return str(sku) not in set(existing_skus)


class ValidationRiskService:
    """Vurderer risikoen for at et nyt produkt får valideringsfejl (machine learning).

    Bruger den logistiske regression, der er trænet i ml/ (se ml/README.md). Servicen samler
    produktets features, beregner scoren og laver en RiskAssessment, som gemmes.
    Scoren PRIORITERER kun arbejdet - det er koordinatoren, der beslutter.
    """

    def __init__(self, model: RiskModel) -> None:
        """Opretter servicen med en trænet model."""
        # Gem modellen
        self.model = model

    @staticmethod
    def registered_at(product: Product) -> datetime | None:
        """Hvornår produktet blev registreret (ændringslogens "*"-post); None hvis ukendt."""
        # Tidspunkter for registreringsposter
        times = [e.changed_at for e in product.change_log if e.changed_field == "*"]
        # Den tidligste, eller None
        return min(times) if times else None

    def features(self, product: Product, history: SupplierHistory) -> RiskFeatures:
        """Samler de features modellen skal bruge for produktet."""
        # Registreringstidspunkt
        registered = self.registered_at(product)
        # Dage fra registrering til deadline (ukendt hvis registreringstidspunktet mangler)
        days = None if registered is None else (product.edit_deadline - registered).total_seconds() / 86400
        # Byg features
        return RiskFeatures.from_history(
            # Leverandørens historik
            history,
            # Grænsen for ny leverandør (fra modellen, så den er den samme som i træningen)
            new_supplier_min_products=self.model.new_supplier_min_products,
            # Antal styklistelinjer
            bom_line_count=len(product.bom),
            # Dage til deadline
            days_to_deadline=days,
            # Land
            origin_country=product.origin_country,
        )

    def assess(self, product: Product, history: SupplierHistory, now: datetime) -> RiskAssessment:
        """Beregner risikoscoren og returnerer en ny RiskAssessment."""
        # Features
        features = self.features(product, history)
        # Opret vurderingen
        return RiskAssessment(
            # Produktet
            product_id=product.product_id,
            # Scoren fra modellen
            risk_score=self.model.predict(features),
            # Modelversionen
            model_version=self.model.version,
            # Features gemmes, så scoren kan forklares bagefter
            features=features.as_dict(),
            # Tidspunkt
            scored_at=now,
        )
