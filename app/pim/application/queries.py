"""Læse-forespørgsler (queries) til API'et og dashboardet.

Queries ændrer intet - de læser kun. De laver aggregatet om til simple
dictionaries, som API'et kan sende som JSON.
"""

# Counter tæller hvor mange gange hver værdi forekommer
from collections import Counter
# Callable er typen for en funktion
from typing import Callable

# sessionmaker bruges til at tælle ventende events i outboxen
from sqlalchemy.orm import sessionmaker

# Port for transaktioner
from app.pim.application.ports import UnitOfWork
# Fejltype
from app.pim.domain.errors import ProductNotFound
# Aggregat og status
from app.pim.domain.product import Product, ValidationStatus
# Risikovurdering og model
from app.pim.domain.risk import RiskAssessment, RiskModel
# Value objects
from app.pim.domain.value_objects import SyncState, SyncSystem
# Tæller ventende outbox-events
from app.shared.outbox import count_pending, latest_events


def risk_to_dict(assessment: RiskAssessment | None, model: RiskModel | None) -> dict:
    """Den nyeste risikovurdering som JSON-felter (None-værdier hvis produktet ikke er vurderet)."""
    # Ingen vurdering endnu
    if assessment is None:
        # Tomme felter
        return {"risk_score": None, "high_risk": None, "risk_model_version": None, "risk_scored_at": None, "risk_features": None}
    # Felterne
    return {
        # Scoren 0-1
        "risk_score": assessment.risk_score,
        # Over modellens grænse? (None hvis modellen ikke er indlæst)
        "high_risk": model.is_high_risk(assessment.risk_score) if model else None,
        # Hvilken modelversion der gav scoren
        "risk_model_version": assessment.model_version,
        # Hvornår
        "risk_scored_at": assessment.scored_at.isoformat(),
        # De features scoren byggede på (forklaring til koordinatoren)
        "risk_features": assessment.features,
    }


def product_to_dict(product: Product, assessment: RiskAssessment | None = None, model: RiskModel | None = None) -> dict:
    """Laver et produkt om til en dictionary (JSON-svar), inkl. nyeste risikovurdering."""
    # Byg dictionary
    return {
        # Id
        "product_id": product.product_id,
        # SKU
        "sku": str(product.sku),
        # Navn
        "name": product.name,
        # Leverandør
        "supplier_id": product.supplier_id,
        # Land
        "origin_country": product.origin_country,
        # Toldkode
        "customs_code": product.customs_code,
        # Stykliste
        "bom": [l.to_dict() for l in product.bom],
        # Deadline som tekst
        "edit_deadline": product.edit_deadline.isoformat(),
        # Valideringsstatus
        "validation_status": product.validation_status.value,
        # Manglende felter
        "missing_fields": product.missing_fields,
        # Synkroniseringsstatus pr. system
        "sync_status": {
            # Nøgle: systemets navn
            s.system.value: {
                # Status
                "state": s.state.value,
                # Seneste forsøg
                "last_attempt_at": s.last_attempt_at.isoformat() if s.last_attempt_at else None,
                # Antal fejl
                "failed_attempts": s.failed_attempts,
                # Fejlbesked
                "last_error": s.last_error,
            }
            # For hver status
            for s in product.sync_statuses.values()
        },
        # Nyeste risikovurdering fra ML-modellen (gemt i risk_assessment)
        **risk_to_dict(assessment, model),
    }


class ProductQueries:
    """Læse-forespørgsler på produkter."""

    # Opretter forespørgslerne med adgang til databasen
    def __init__(self, uow_factory: Callable[[], UnitOfWork], session_factory: sessionmaker, risk_model: RiskModel | None = None) -> None:
        # Gem fabrikken til transaktioner
        self._uow_factory = uow_factory
        # Gem sessionfabrikken (til outbox-optælling)
        self._session_factory = session_factory
        # Risikomodellen (bruges kun til grænsen for "høj risiko")
        self._risk_model = risk_model

    def list_products(self) -> list[dict]:
        """Alle produkter."""
        # Åbn en transaktion (kun læsning)
        with self._uow_factory() as uow:
            # Alle produkter
            products = uow.products.list_all()
            # Nyeste vurdering pr. produkt
            risks = uow.risk_assessments.latest_for_products([p.product_id for p in products])
            # Konvertér
            return [product_to_dict(p, risks.get(p.product_id), self._risk_model) for p in products]

    def get_product(self, product_id: str) -> dict:
        """Ét produkt."""
        # Åbn en transaktion
        with self._uow_factory() as uow:
            # Hent produktet
            product = uow.products.find_by_id(product_id)
            # Findes det ikke, kastes fejl
            if product is None:
                # Kast fejl
                raise ProductNotFound(f"Produkt '{product_id}' findes ikke")
            # Nyeste vurdering
            risk = uow.risk_assessments.latest_for_products([product_id]).get(product_id)
            # Konvertér
            return product_to_dict(product, risk, self._risk_model)

    def get_change_log(self, product_id: str) -> list[dict]:
        """Ændringshistorik for et produkt (use case 'View change history')."""
        # Åbn en transaktion
        with self._uow_factory() as uow:
            # Hent produktet
            product = uow.products.find_by_id(product_id)
            # Findes det ikke, kastes fejl
            if product is None:
                # Kast fejl
                raise ProductNotFound(f"Produkt '{product_id}' findes ikke")
            # Konvertér hver ændring
            return [
                {
                    # Id
                    "entry_id": e.entry_id,
                    # Hvem
                    "changed_by": e.changed_by,
                    # Hvornår
                    "changed_at": e.changed_at.isoformat(),
                    # Felt
                    "changed_field": e.changed_field,
                    # Før
                    "old_value": e.old_value,
                    # Efter
                    "new_value": e.new_value,
                    # Årsag
                    "reason": e.reason,
                }
                # For hver ændring
                for e in product.change_log
            ]

    def list_supplier_requests(self) -> list[dict]:
        """Leverandøranmodninger: de produkter der stadig mangler information.

        Der er ingen egen tabel til dem. En anmodning er et produkt, der er ugyldigt
        (INVALID), og tidspunktet er seneste ValidationFailed-event for produktet.
        Slettes produktet, forsvinder anmodningen automatisk.
        """
        # Hent alle produkter og find dem, der mangler information
        with self._uow_factory() as uow:
            # Alle produkter
            products = uow.products.list_all()
        # Produkter med status INVALID, samlet på id
        invalid = {p.product_id: p for p in products if p.validation_status == ValidationStatus.INVALID}
        # Ingen ugyldige produkter -> ingen anmodninger
        if not invalid:
            # Tom liste
            return []
        # Hent de seneste ValidationFailed-events (nyeste først)
        with self._session_factory() as session:
            # Events fra outboxen
            events = latest_events(session, "ValidationFailed", limit=1000)
        # Hvilke produkter vi allerede har en anmodning for
        seen: set[str] = set()
        # Resultatet
        requests: list[dict] = []
        # Gå events igennem (nyeste først)
        for event in events:
            # Produktets id i eventet
            pid = event["product_id"]
            # Kun ugyldige produkter, og kun første (seneste) gang for hvert produkt
            if pid in invalid and pid not in seen:
                # Markér som set
                seen.add(pid)
                # Produktet
                product = invalid[pid]
                # Tilføj anmodningen
                requests.append(
                    {
                        # Produktets id
                        "product_id": pid,
                        # SKU
                        "sku": str(product.sku),
                        # Leverandør
                        "supplier_id": product.supplier_id,
                        # Det der mangler
                        "missing_fields": product.missing_fields,
                        # Hvornår anmodningen opstod
                        "created_at": event["occurred_at"],
                    }
                )
        # Returnér listen
        return requests

    def dashboard(self) -> dict:
        """Samlet overblik: status, synkronisering, risiko og ventende events (observability)."""
        # Åbn en transaktion
        with self._uow_factory() as uow:
            # Hent alle produkter
            products = uow.products.list_all()
            # Nyeste risikovurdering pr. produkt
            risks = uow.risk_assessments.latest_for_products([p.product_id for p in products])
        # Tæl produkter pr. valideringsstatus
        by_status = Counter(p.validation_status.value for p in products)
        # Tæl synkroniseringsstatus pr. system
        sync = {
            # For hvert system: tæl hvor mange der har hver status
            system.value: dict(Counter(p.sync_statuses[system].state.value for p in products))
            # For hvert system
            for system in SyncSystem
        }
        # Produkter hvor mindst én synkronisering er fejlet (skal have opmærksomhed)
        failed_syncs = [
            # SKU og system
            {"sku": str(p.sku), "system": s.system.value, "failed_attempts": s.failed_attempts, "last_error": s.last_error}
            # For hvert produkt
            for p in products
            # Og hver status
            for s in p.sync_statuses.values()
            # Kun de fejlede
            if s.state == SyncState.FAILED
        ]
        # Produkter med højest risiko (top 5) - kun dem der er vurderet
        risky = sorted(
            # SKU, score og om den er over grænsen
            (
                {"sku": str(p.sku), "product_id": p.product_id, **risk_to_dict(risks[p.product_id], self._risk_model)}
                # For hvert produkt
                for p in products
                # Kun vurderede produkter
                if p.product_id in risks
            ),
            # Sortér efter score
            key=lambda x: x["risk_score"],
            # Højeste først
            reverse=True,
        )[:5]
        # Tæl ventende events i outboxen
        with self._session_factory() as session:
            # Antal
            pending = count_pending(session)
            # De seneste sletninger (eventsene er sporet efter produkter, der ikke findes længere)
            deleted = latest_events(session, "ProductDataDeleted", limit=10)
        # Byg svaret
        return {
            # Antal produkter i alt
            "products_total": len(products),
            # Antal pr. status (sikrer at alle statusser er med, også dem med 0)
            "by_validation_status": {s.value: by_status.get(s.value, 0) for s in ValidationStatus},
            # Synkronisering pr. system
            "sync": sync,
            # Fejlede synkroniseringer
            "failed_syncs": failed_syncs,
            # Højeste risici
            "highest_risk": risky,
            # Antal produkter over modellens grænse (det koordinatoren bør kigge på først)
            "high_risk_total": sum(1 for r in risks.values() if self._risk_model and self._risk_model.is_high_risk(r.risk_score)),
            # Hvilken model der bruges (None = ingen model indlæst)
            "risk_model_version": self._risk_model.version if self._risk_model else None,
            # Ventende events (hvis tallet vokser, er relay'en gået i stå)
            "outbox_pending_events": pending,
            # Senest slettede produkter: hvem, hvornår og hvorfor
            "recently_deleted": deleted,
        }
