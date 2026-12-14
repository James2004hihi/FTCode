"""Anti-corruption layer (ACL) mod AX ERP og Product Tool: oversætter mellem systemerne.

Adapterne implementerer portene AxPort og ProductToolPort. De:
  1. oversætter VORES Product-model til legacy-systemets datamodel,
  2. kalder systemet,
  3. oversætter systemets fejl til VORES fejltype (LegacySystemError).

Ændrer AX eller Product Tool sig, er det kun denne fil, der skal rettes -
domænemodellen påvirkes ikke.
"""

# Porte og fejltypen fra applikationslaget
from app.pim.application.ports import AxPort, LegacySystemError, ProductToolPort
# Product-aggregatet
from app.pim.domain.product import Product
# De simulerede systemer og deres egne fejltyper
from app.legacy_simulators.systems import (
    AxErpSimulator,
    AxUnavailableError,
    ProductToolSimulator,
    ProductToolTimeout,
)


class AxAdapter(AxPort):
    """Adapter der sender produktdata til AX ERP."""

    # Opretter adapteren med forbindelsen til AX
    def __init__(self, ax: AxErpSimulator) -> None:
        # Gem forbindelsen til AX (i virkeligheden fx en HTTP-klient)
        self._ax = ax

    def send(self, product: Product) -> None:
        """Oversætter og sender produktet til AX."""
        # Oversæt til AX's datamodel
        item = self.translate(product)
        # Forsøg at sende
        try:
            # Kald AX
            self._ax.upsert_item(item)
        # AX's egne fejl oversættes til vores fejltype
        except (AxUnavailableError, ValueError) as error:
            # Kast vores egen fejl videre (med den oprindelige som årsag)
            raise LegacySystemError(f"AX: {error}") from error

    def remove(self, sku: str) -> None:
        """Fjerner varen fra AX (AX kalder SKU for ItemId)."""
        # Forsøg at slette
        try:
            # Kald AX
            self._ax.delete_item(sku)
        # AX's egne fejl oversættes til vores fejltype
        except AxUnavailableError as error:
            # Kast vores egen fejl videre
            raise LegacySystemError(f"AX: {error}") from error

    @staticmethod
    def translate(product: Product) -> dict:
        """PIM-model -> AX-model. Feltnavnene er AX's, ikke vores."""
        # Byg AX-varen
        return {
            # AX kalder SKU for ItemId
            "ItemId": str(product.sku),
            # AX kalder navnet for ItemName
            "ItemName": product.name,
            # AX kalder leverandøren for VendAccount
            "VendAccount": product.supplier_id,
            # AX kalder oprindelseslandet for OrigCountryRegionId
            "OrigCountryRegionId": product.origin_country,
            # AX kalder toldkoden for TaxTariffCode
            "TaxTariffCode": product.customs_code,
            # AX's stykliste har egne feltnavne
            "BOM": [{"ItemId": l.material, "BOMQty": l.quantity, "UnitId": l.unit} for l in product.bom],
        }


class ProductToolAdapter(ProductToolPort):
    """Adapter der sender produktdata til Product Tool."""

    # Opretter adapteren med forbindelsen til Product Tool
    def __init__(self, product_tool: ProductToolSimulator) -> None:
        # Gem forbindelsen til Product Tool
        self._pt = product_tool

    def send(self, product: Product) -> None:
        """Oversætter og sender produktet til Product Tool."""
        # Oversæt til Product Tools datamodel
        article = self.translate(product)
        # Forsøg at sende
        try:
            # Kald Product Tool
            self._pt.put_article(article)
        # Product Tools egen timeout-fejl oversættes til vores fejltype
        except ProductToolTimeout as error:
            # Kast vores egen fejl videre
            raise LegacySystemError(f"Product Tool: {error}") from error

    def remove(self, sku: str) -> None:
        """Fjerner artiklen fra Product Tool (Product Tool kalder SKU for article_number)."""
        # Forsøg at slette
        try:
            # Kald Product Tool
            self._pt.delete_article(sku)
        # Product Tools egen timeout-fejl oversættes til vores fejltype
        except ProductToolTimeout as error:
            # Kast vores egen fejl videre
            raise LegacySystemError(f"Product Tool: {error}") from error

    @staticmethod
    def translate(product: Product) -> dict:
        """PIM-model -> Product Tool-model."""
        # Byg Product Tool-artiklen
        return {
            # Product Tool kalder SKU for article_number
            "article_number": str(product.sku),
            # Navnet hedder title
            "title": product.name,
            # Leverandøren hedder supplier
            "supplier": product.supplier_id,
            # Landet hedder country_of_origin
            "country_of_origin": product.origin_country,
            # Toldkoden hedder hs_code
            "hs_code": product.customs_code,
            # Styklisten hedder materials med egne feltnavne
            "materials": [{"name": l.material, "amount": l.quantity, "unit": l.unit} for l in product.bom],
        }
