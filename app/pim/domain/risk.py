"""Risikovurdering af nye produkter (machine learning-delen af PIM).

Modellen er en logistisk regression, der er trænet i projektet ml/ (se ml/README.md).
Træningen sker uden for applikationen; her bruger vi kun de tal, træningen eksporterer
(risk_model.json). Beregningen er ren Python, så domænet ikke afhænger af scikit-learn.

Modellen PRIORITERER kun: den giver koordinatoren en score mellem 0 og 1, men det er
koordinatoren, der beslutter, hvad der skal ske med produktet.
"""

# math giver exp() til den logistiske funktion
import math
# dataclass laver __init__ automatisk; field bruges til standardværdier
from dataclasses import dataclass, field
# datetime bruges til tidspunkter
from datetime import datetime
# uuid laver unikke id'er til vurderingerne
import uuid
# Any bruges til JSON-data, hvor værdierne kan være af forskellig type
from typing import Any

# Teksten der bruges, når oprindelseslandet ikke er kendt (samme som i træningen)
UNKNOWN_COUNTRY = "UKENDT"


@dataclass(frozen=True)
class SupplierHistory:
    """Hvad PIM ved om en leverandør ud fra dens tidligere produkter."""

    # Antal tidligere produkter fra leverandøren
    product_count: int
    # Hvor mange af dem der fik en valideringsfejl
    failed_count: int
    # Gennemsnitlig svartid på anmodninger i dage (None = ukendt; PIM registrerer ikke svar endnu)
    avg_response_days: float | None = None


@dataclass(frozen=True)
class RiskFeatures:
    """De oplysninger modellen bruger om ét produkt (samme navne som i træningsdata)."""

    # Leverandørens tidligere fejlrate (None hvis leverandøren er ny)
    supplier_fail_rate: float | None
    # Leverandørens gennemsnitlige svartid i dage (None = ukendt)
    supplier_avg_response_days: float | None
    # Om leverandøren er ny (for kort historik til en pålidelig fejlrate)
    supplier_is_new: bool
    # Antal linjer i styklisten
    bom_line_count: int
    # Dage fra registrering til redigeringsdeadline (None = ukendt registreringstidspunkt)
    days_to_deadline: float | None
    # Oprindelsesland (None = ukendt)
    origin_country: str | None

    @classmethod
    def from_history(
        cls,
        history: SupplierHistory,
        *,
        new_supplier_min_products: int,
        bom_line_count: int,
        days_to_deadline: float | None,
        origin_country: str | None,
    ) -> "RiskFeatures":
        """Bygger features ud fra leverandørhistorik og produktets egne data."""
        # Leverandøren er ny, hvis den har for få tidligere produkter
        is_new = history.product_count < new_supplier_min_products
        # Fejlraten bruges kun, når der er historik nok; ellers er den ukendt
        fail_rate = None if is_new else history.failed_count / history.product_count
        # Saml alle features
        return cls(
            # Fejlrate
            supplier_fail_rate=fail_rate,
            # Svartid
            supplier_avg_response_days=history.avg_response_days,
            # Ny leverandør
            supplier_is_new=is_new,
            # Styklistelinjer
            bom_line_count=bom_line_count,
            # Dage til deadline
            days_to_deadline=days_to_deadline,
            # Land (tom tekst regnes som ukendt)
            origin_country=origin_country or None,
        )

    def as_dict(self) -> dict[str, Any]:
        """Features som ordbog; gemmes i risk_assessment.features, så en score altid kan forklares."""
        # Alle felter, plus den afledte "stykliste mangler"
        return {
            # Fejlrate
            "supplier_fail_rate": self.supplier_fail_rate,
            # Svartid
            "supplier_avg_response_days": self.supplier_avg_response_days,
            # Ny leverandør som 0/1
            "supplier_is_new": int(self.supplier_is_new),
            # Styklistelinjer
            "bom_line_count": self.bom_line_count,
            # 1 hvis der slet ingen stykliste er
            "stykliste_mangler": int(self.bom_line_count == 0),
            # Dage til deadline (1 decimal er rigeligt; None hvis ukendt)
            "days_to_deadline": None if self.days_to_deadline is None else round(self.days_to_deadline, 1),
            # Land, eller "UKENDT"
            "origin_country": self.origin_country or UNKNOWN_COUNTRY,
        }


@dataclass(frozen=True)
class NumericFeature:
    """Én numerisk feature i modellen: hvordan den udfyldes, skaleres og vægtes."""

    # Featurens navn (nøgle i RiskFeatures.as_dict)
    name: str
    # Medianen fra træningen; bruges når værdien mangler
    median: float
    # Gennemsnit fra træningen (til standardisering)
    mean: float
    # Standardafvigelse fra træningen (til standardisering)
    scale: float
    # Modellens vægt (koefficient) for den standardiserede værdi
    coef: float


@dataclass(frozen=True)
class RiskModel:
    """Den trænede logistiske regression som rene tal."""

    # Modelversion, fx "logreg-2026-12-16" (gemmes ved hver vurdering)
    version: str
    # Grænse over hvilken et produkt markeres som "høj risiko"
    threshold: float
    # Skæringspunkt (intercept) i den logistiske regression
    intercept: float
    # De numeriske features
    numeric: tuple[NumericFeature, ...]
    # Vægt pr. oprindelsesland; et land modellen ikke kender, får vægten 0
    country_coefs: dict[str, float]
    # Under så mange tidligere produkter regnes en leverandør som ny
    new_supplier_min_products: int = 5

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RiskModel":
        """Bygger modellen ud fra indholdet af risk_model.json."""
        # Opret modellen
        return cls(
            # Version
            version=str(data["version"]),
            # Grænseværdi
            threshold=float(data["threshold"]),
            # Intercept
            intercept=float(data["intercept"]),
            # Numeriske features i samme rækkefølge som i filen
            numeric=tuple(NumericFeature(**feature) for feature in data["numeric_features"]),
            # Landevægte
            country_coefs={k: float(v) for k, v in data["country_coefs"].items()},
            # Grænsen for ny leverandør
            new_supplier_min_products=int(data.get("new_supplier_min_products", 5)),
        )

    def predict(self, features: RiskFeatures) -> float:
        """Returnerer sandsynligheden (0-1) for at produktet får en valideringsfejl."""
        # Featureværdierne som ordbog
        values = features.as_dict()
        # Start i interceptet
        z = self.intercept
        # Læg hver numerisk features bidrag til
        for feature in self.numeric:
            # Værdien, eller medianen hvis den mangler (samme som træningens imputer)
            raw = values.get(feature.name)
            # Mangler værdien, bruges medianen
            x = feature.median if raw is None else float(raw)
            # Standardisér og gang med vægten
            z += feature.coef * (x - feature.mean) / feature.scale
        # Læg landets vægt til (ukendte lande giver 0, som OneHotEncoder med handle_unknown="ignore")
        z += self.country_coefs.get(values["origin_country"], 0.0)
        # Den logistiske funktion gør log-odds til en sandsynlighed
        return 1.0 / (1.0 + math.exp(-z))

    def is_high_risk(self, score: float) -> bool:
        """True hvis scoren er over modellens grænse."""
        # Sammenlign med grænsen
        return score >= self.threshold


@dataclass(eq=False)
class RiskAssessment:
    """Én gemt risikovurdering af et produkt (tabellen pim.risk_assessment)."""

    # Produktet der er vurderet
    product_id: str
    # Scoren 0-1 (gemmes med 4 decimaler)
    risk_score: float
    # Hvilken modelversion der gav scoren
    model_version: str
    # De features scoren blev beregnet ud fra
    features: dict[str, Any]
    # Tidspunktet for vurderingen
    scored_at: datetime
    # Unikt id
    assessment_id: str = field(default_factory=lambda: str(uuid.uuid4()))

    def __post_init__(self) -> None:
        """Runder scoren, så den passer til kolonnen numeric(5,4)."""
        # 4 decimaler
        self.risk_score = round(float(self.risk_score), 4)
