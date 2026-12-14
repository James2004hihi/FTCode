"""Simulerede legacy-systemer: AX ERP og Product Tool.

VIGTIGT: Disse klasser er IKKE en del af vores løsning. De forestiller de
eksisterende systemer i virksomheden, som programmet ikke har adgang til
(de bruger opdigtede data). De har bevidst HVER DERES datamodel med
andre feltnavne end vores - netop derfor har vi brug for et anti-corruption
layer (app/pim/infrastructure/legacy_adapters.py), der oversætter.
"""

# random bruges til at simulere at Product Tool fejler ("fryser") en gang imellem
import random
# threading.Lock sikrer at to tråde ikke skriver samtidig
import threading
# time bruges til at simulere at Product Tool er langsomt
import time


class AxUnavailableError(Exception):
    """AX's egen fejltype (vi oversætter den til vores egen i adapteren)."""

    # Ingen ekstra indhold
    pass


class ProductToolTimeout(Exception):
    """Product Tools egen fejltype, når systemet 'fryser'."""

    # Ingen ekstra indhold
    pass


class AxErpSimulator:
    """Forestiller AX ERP. Gemmer varer med AX's feltnavne (ItemId, ItemName, ...)."""

    # Opretter et tomt AX, der kører normalt
    def __init__(self) -> None:
        # Varer gemt i hukommelsen: nøgle = ItemId
        self.items: dict[str, dict] = {}
        # Lås så kun én tråd skriver ad gangen
        self._lock = threading.Lock()
        # Hvis True, svarer AX ikke (bruges i tests og demo)
        self.is_down = False

    def upsert_item(self, item: dict) -> None:
        """Opretter eller opdaterer en vare i AX."""
        # Er systemet nede, kastes AX's egen fejl
        if self.is_down:
            # Kast fejl
            raise AxUnavailableError("AX AOS service unavailable")
        # AX kræver et ItemId
        if "ItemId" not in item:
            # Kast fejl
            raise ValueError("ItemId mangler")
        # Skriv varen under låsen
        with self._lock:
            # Gem en kopi
            self.items[item["ItemId"]] = dict(item)

    def delete_item(self, item_id: str) -> None:
        """Sletter en vare i AX (gør intet, hvis den ikke findes)."""
        # Er systemet nede, kastes AX's egen fejl
        if self.is_down:
            # Kast fejl
            raise AxUnavailableError("AX AOS service unavailable")
        # Slet under låsen
        with self._lock:
            # pop med standardværdi fejler ikke, hvis varen ikke findes
            self.items.pop(item_id, None)


class ProductToolSimulator:
    """Forestiller Product Tool. Bruger andre feltnavne (article_number, title, ...).

    Kan konfigureres til at være langsomt og fejle tilfældigt, så vi kan
    vise fejlhåndtering og genforsøg.
    """

    # Opretter et tomt Product Tool med den ønskede fejlrate og forsinkelse
    def __init__(self, failure_rate: float = 0.0, latency_seconds: float = 0.0) -> None:
        # Artikler gemt i hukommelsen: nøgle = article_number
        self.articles: dict[str, dict] = {}
        # Sandsynlighed (0.0 - 1.0) for at et kald fejler
        self.failure_rate = failure_rate
        # Kunstig forsinkelse pr. kald i sekunder
        self.latency_seconds = latency_seconds
        # Lås så kun én tråd skriver ad gangen
        self._lock = threading.Lock()

    def put_article(self, article: dict) -> None:
        """Opretter eller opdaterer en artikel i Product Tool."""
        # Simulér at systemet er langsomt
        if self.latency_seconds:
            # Vent
            time.sleep(self.latency_seconds)
        # Simulér at systemet fryser en gang imellem
        if random.random() < self.failure_rate:
            # Kast Product Tools egen fejl
            raise ProductToolTimeout("Product Tool did not respond (timeout)")
        # Skriv artiklen under låsen
        with self._lock:
            # Gem en kopi
            self.articles[article["article_number"]] = dict(article)

    def delete_article(self, article_number: str) -> None:
        """Sletter en artikel i Product Tool (gør intet, hvis den ikke findes)."""
        # Simulér at systemet er langsomt
        if self.latency_seconds:
            # Vent
            time.sleep(self.latency_seconds)
        # Simulér at systemet fryser en gang imellem
        if random.random() < self.failure_rate:
            # Kast Product Tools egen fejl
            raise ProductToolTimeout("Product Tool did not respond (timeout)")
        # Slet under låsen
        with self._lock:
            # pop med standardværdi fejler ikke, hvis artiklen ikke findes
            self.articles.pop(article_number, None)
