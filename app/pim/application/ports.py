"""Porte (ports) - de abstrakte grænseflader domænet og applikationslaget bruger.

Ports & adapters-mønsteret: Her beskrives KUN hvad der skal
kunne lade sig gøre (fx "gem et produkt", "send til AX"). HVORDAN det sker,
står i adapterne i infrastructure-mappen. Derfor kan databasen eller AX
udskiftes uden at ændre forretningslogikken.
"""

# ABC og abstractmethod bruges til at lave "skabeloner", som andre klasser skal udfylde
from abc import ABC, abstractmethod

# datetime bruges til registreringstidspunkter
from datetime import datetime

# Product-aggregatet
from app.pim.domain.product import Product
# Risikovurdering og leverandørhistorik
from app.pim.domain.risk import RiskAssessment, SupplierHistory
# Systemerne vi synkroniserer til
from app.pim.domain.value_objects import SyncSystem


class LegacySystemError(Exception):
    """Fejl fra et eksternt system, oversat til VORES fejltype af anti-corruption layer'et."""

    # Ingen ekstra indhold
    pass


class ProductRepository(ABC):
    """Port til at gemme og hente Product-aggregater."""

    @abstractmethod
    def save(self, product: Product) -> None:
        """Gemmer produktet og dets nye events (i outboxen)."""
        # Skal udfyldes af adapteren
        ...

    @abstractmethod
    def delete(self, product: Product) -> None:
        """Sletter produktet (med stykliste, status og ændringslog) og gemmer dets nye events i outboxen."""
        # Skal udfyldes af adapteren
        ...

    @abstractmethod
    def find_by_id(self, product_id: str) -> Product | None:
        """Henter et produkt ud fra id; None hvis det ikke findes."""
        # Skal udfyldes af adapteren
        ...

    @abstractmethod
    def find_all_skus(self) -> list[str]:
        """Returnerer alle SKU'er i brug (bruges af SkuUniquenessService)."""
        # Skal udfyldes af adapteren
        ...

    @abstractmethod
    def list_all(self) -> list[Product]:
        """Returnerer alle produkter (bruges til oversigt og dashboard)."""
        # Skal udfyldes af adapteren
        ...

    @abstractmethod
    def supplier_history(self, product: Product, registered_at: datetime | None) -> SupplierHistory:
        """Leverandørens øvrige produkter registreret FØR dette produkt, og hvor mange der fik valideringsfejl."""
        # Skal udfyldes af adapteren
        ...


class RiskAssessmentRepository(ABC):
    """Port til at gemme og hente risikovurderinger (aggregatet RiskAssessment)."""

    @abstractmethod
    def add(self, assessment: RiskAssessment) -> None:
        """Gemmer en ny vurdering (vurderinger ændres aldrig - der kommer bare en ny)."""
        # Skal udfyldes af adapteren
        ...

    @abstractmethod
    def latest_for_products(self, product_ids: list[str]) -> dict[str, RiskAssessment]:
        """Den nyeste vurdering pr. produkt (produkter uden vurdering er ikke med)."""
        # Skal udfyldes af adapteren
        ...


class UnitOfWork(ABC):
    """Samler alt arbejde i én databasetransaktion: enten gemmes det hele, eller intet."""

    # Repository'et som handlers bruger inden for transaktionen
    products: ProductRepository
    # Repository'et for risikovurderinger
    risk_assessments: RiskAssessmentRepository

    def __enter__(self) -> "UnitOfWork":
        """Kaldes ved 'with uow:' - starter arbejdet."""
        # Returnér sig selv, så man kan skrive 'with uow as u:'
        return self

    def __exit__(self, *args) -> None:
        """Kaldes når 'with'-blokken slutter - ruller tilbage hvis der ikke er commit'et."""
        # Fortryd alt der ikke er gemt
        self.rollback()

    @abstractmethod
    def commit(self) -> None:
        """Gemmer alle ændringer permanent."""
        # Skal udfyldes af adapteren
        ...

    @abstractmethod
    def rollback(self) -> None:
        """Fortryder alle ændringer siden sidste commit."""
        # Skal udfyldes af adapteren
        ...


class LegacySystemPort(ABC):
    """Fælles port for de eksterne systemer."""

    # Hvilket system porten taler med (sættes i underklasserne)
    system: SyncSystem

    @abstractmethod
    def send(self, product: Product) -> None:
        """Sender produktdata til systemet. Kaster LegacySystemError ved fejl."""
        # Skal udfyldes af adapteren
        ...

    @abstractmethod
    def remove(self, sku: str) -> None:
        """Fjerner produktet fra systemet (gør intet, hvis det ikke findes). Kaster LegacySystemError ved fejl."""
        # Skal udfyldes af adapteren
        ...


class AxPort(LegacySystemPort):
    """Port til AX ERP."""

    # Porten taler med AX
    system = SyncSystem.AX


class ProductToolPort(LegacySystemPort):
    """Port til Product Tool."""

    # Porten taler med Product Tool
    system = SyncSystem.PRODUCT_TOOL
