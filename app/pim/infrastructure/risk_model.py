"""Indlæser den trænede risikomodel fra JSON-filen, som ml/train.py eksporterer."""

# json læser filen
import json
# logging skriver advarsler
import logging
# os læser miljøvariabler
import os
# Path håndterer filstier
from pathlib import Path

# Domænets model
from app.pim.domain.risk import RiskModel

# Logger for dette modul
logger = logging.getLogger(__name__)

# Standardplacering: ved siden af denne fil (kopieres med ind i Docker-imaget)
DEFAULT_MODEL_PATH = Path(__file__).resolve().parent / "risk_model.json"


def load_risk_model(path: str | Path | None = None) -> RiskModel | None:
    """Indlæser modellen. Returnerer None (og appen kører videre uden risikoscore), hvis filen mangler.

    Stien kan sættes med parameteren eller miljøvariablen RISK_MODEL_PATH.
    """
    # Parameter, ellers miljøvariabel, ellers standard
    model_path = Path(path or os.getenv("RISK_MODEL_PATH") or DEFAULT_MODEL_PATH)
    # Findes filen ikke, kører appen uden model
    if not model_path.exists():
        # Advarsel i loggen
        logger.warning("Ingen risikomodel fundet i %s - risikoscore er slået fra", model_path)
        # Ingen model
        return None
    # Læs og byg modellen
    model = RiskModel.from_dict(json.loads(model_path.read_text(encoding="utf-8")))
    # Skriv i loggen, hvilken version der bruges
    logger.info("Risikomodel %s indlæst", model.version)
    # Returnér
    return model
