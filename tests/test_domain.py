"""Tests af domænemodellen - UDEN database, API eller legacy-systemer.

Det viser fordelen ved ports & adapters: forretningsreglerne kan testes
helt isoleret.
"""

# timedelta bruges til at flytte tiden frem og tilbage
from datetime import timedelta

# pytest bruges til at tjekke at fejl kastes
import pytest

# Fejltyper
from app.pim.domain.errors import EditDeadlinePassed, InvalidBomLine, InvalidChange, InvalidSku, ProductNotValidated
# Events
from app.pim.domain.events import ProductDataChanged, ProductDataDeleted, ProductDataRegistered, ProductDataValidated, SyncFailed, ValidationFailed
# Aggregat og status
from app.pim.domain.product import Product, ValidationStatus
# Domain services
from app.pim.domain.services import SkuUniquenessService, ValidationRiskService
# Value objects
from app.pim.domain.value_objects import BomLine, Sku, SyncState, SyncStatus, SyncSystem
# Tid
from app.shared.clock import utcnow


def make_product(**overrides) -> Product:
    """Hjælpefunktion: laver et komplet produkt (felter kan overskrives)."""
    # Standardværdier for et gyldigt produkt
    data = dict(
        # SKU
        sku=Sku("1000001"),
        # Leverandør
        supplier_id="SUP-1",
        # Hvem
        registered_by="tester",
        # Nu
        now=utcnow(),
        # Navn
        name="Græskarlampe",
        # Land
        origin_country="CN",
        # Toldkode
        customs_code="94054990",
        # Stykliste
        bom=[BomLine("Plastik", 120, "g")],
    )
    # Overskriv med de felter testen angiver
    data.update(overrides)
    # Opret produktet
    return Product.register_product_data(**data)


def test_sku_skal_vaere_7_cifre():
    """Value object afviser forkert format."""
    # Gyldig SKU giver ingen fejl
    assert str(Sku("1234567")) == "1234567"
    # For kort SKU giver fejl
    with pytest.raises(InvalidSku):
        # Forsøg at oprette
        Sku("123")


def test_bom_linje_med_negativ_maengde_afvises():
    """BomLine beskytter sig selv mod ugyldige værdier."""
    # Negativ mængde skal give fejl
    with pytest.raises(InvalidBomLine):
        # Forsøg at oprette
        BomLine("Plastik", -1, "g")


def test_value_objects_er_ens_naar_vaerdierne_er_ens():
    """To BOM-linjer med samme værdier er ens (definitionen på et value object)."""
    # Sammenlign to ens linjer
    assert BomLine("Pap", 40, "g") == BomLine("Pap", 40, "g")


def test_syncstatus_aendres_ikke_men_erstattes():
    """succeeded() returnerer en NY status; den gamle er uændret."""
    # Oprindelig status
    old = SyncStatus(system=SyncSystem.AX)
    # Ny status
    new = old.succeeded(utcnow())
    # Den gamle er stadig NOT_SYNCED
    assert old.state == SyncState.NOT_SYNCED
    # Den nye er SUCCEEDED
    assert new.state == SyncState.SUCCEEDED


def test_registrering_udsender_event_og_logger():
    """Registrering giver ProductDataRegistered og en linje i ændringsloggen."""
    # Opret produkt
    product = make_product()
    # Hent events
    events = product.pull_events()
    # Der skal være præcis ét event af den rigtige type
    assert [type(e) for e in events] == [ProductDataRegistered]
    # Ændringsloggen har én linje
    assert len(product.change_log) == 1


def test_komplet_produkt_valideres():
    """Et komplet produkt bliver VALIDATED og udsender ProductDataValidated."""
    # Opret produkt
    product = make_product()
    # Ryd registrerings-eventet
    product.pull_events()
    # Validér
    missing = product.validate_product_data()
    # Intet mangler
    assert missing == []
    # Status er VALIDATED
    assert product.validation_status == ValidationStatus.VALIDATED
    # Rigtigt event
    assert isinstance(product.pull_events()[0], ProductDataValidated)


def test_ufuldstaendigt_produkt_fejler_validering():
    """Manglende felter giver ValidationFailed med listen af det, der mangler."""
    # Produkt uden navn og stykliste
    product = make_product(name=None, bom=[])
    # Ryd events
    product.pull_events()
    # Validér
    missing = product.validate_product_data()
    # Navn og bom mangler
    assert missing == ["name", "bom"]
    # Eventet indeholder samme liste
    event = product.pull_events()[0]
    # Tjek type
    assert isinstance(event, ValidationFailed)
    # Tjek indhold
    assert event.missing_fields == ("name", "bom")


def test_aendring_registreres_med_bruger_tidspunkt_og_aarsag():
    """Sporbarhed: hver ændring logges med hvem, hvad og hvorfor."""
    # Opret og validér
    product = make_product()
    # Validér
    product.validate_product_data()
    # Ryd events
    product.pull_events()
    # Ændr toldkoden
    product.change_product_data(field="customs_code", value="12345678", changed_by="anna", reason="Rettet fejl", now=utcnow())
    # Seneste log-linje
    entry = product.change_log[-1]
    # Tjek indhold
    assert (entry.changed_by, entry.changed_field, entry.old_value, entry.new_value, entry.reason) == ("anna", "customs_code", "94054990", "12345678", "Rettet fejl")
    # Status nulstilles, så data skal valideres igen
    assert product.validation_status == ValidationStatus.PENDING
    # Eventet er udsendt
    assert isinstance(product.pull_events()[0], ProductDataChanged)


def test_aendring_kraever_aarsag():
    """Uden årsag afvises ændringen."""
    # Opret produkt
    product = make_product()
    # Tom årsag skal give fejl
    with pytest.raises(InvalidChange):
        # Forsøg at ændre
        product.change_product_data(field="name", value="X", changed_by="anna", reason="", now=utcnow())


def test_aendring_efter_deadline_kraever_udvidede_rettigheder():
    """Efter redigeringsdeadline låses data - medmindre man har udvidede rettigheder."""
    # Produkt med deadline i går
    product = make_product(edit_deadline=utcnow() - timedelta(days=1))
    # Uden rettigheder: fejl
    with pytest.raises(EditDeadlinePassed):
        # Forsøg at ændre
        product.change_product_data(field="name", value="Nyt navn", changed_by="anna", reason="Stavefejl", now=utcnow())
    # Med rettigheder: OK
    product.change_product_data(field="name", value="Nyt navn", changed_by="leder", reason="Stavefejl", now=utcnow(), has_extended_rights=True)
    # Navnet er ændret
    assert product.name == "Nyt navn"


def test_sletning_udsender_event_med_bruger_og_aarsag():
    """Sletning udsender ProductDataDeleted, så det kan spores, selvom produktet er væk."""
    # Opret produkt og tøm events fra registreringen
    product = make_product()
    # Fjern eventet fra registreringen, så kun sletningens event er tilbage
    product.pull_events()
    # Slet
    product.delete_product_data(deleted_by="anna", reason="Registreret med forkert SKU", now=utcnow())
    # Ét event med hvem og hvorfor
    events = product.pull_events()
    # Præcis ét event, og det er ProductDataDeleted
    assert len(events) == 1 and isinstance(events[0], ProductDataDeleted)
    # Hvem der slettede
    assert events[0].deleted_by == "anna"
    # Hvorfor
    assert events[0].reason == "Registreret med forkert SKU"
    # Hvilket produkt
    assert events[0].sku == "1000001"


def test_sletning_kraever_aarsag():
    """Uden årsag afvises sletningen."""
    # Opret produkt
    product = make_product()
    # Tom årsag (også kun mellemrum) skal give fejl
    with pytest.raises(InvalidChange):
        # Forsøg at slette
        product.delete_product_data(deleted_by="anna", reason="   ", now=utcnow())


def test_sletning_efter_deadline_kraever_udvidede_rettigheder():
    """Efter redigeringsdeadline må kun brugere med udvidede rettigheder slette."""
    # Produkt med deadline i går
    product = make_product(edit_deadline=utcnow() - timedelta(days=1))
    # Uden rettigheder: fejl
    with pytest.raises(EditDeadlinePassed):
        # Forsøg at slette
        product.delete_product_data(deleted_by="anna", reason="Fejlregistrering", now=utcnow())
    # Med rettigheder: OK (eventet udsendes)
    product.delete_product_data(deleted_by="leder", reason="Fejlregistrering", now=utcnow(), has_extended_rights=True)
    # Det sidste event er ProductDataDeleted
    assert isinstance(product.pull_events()[-1], ProductDataDeleted)


def test_sku_kan_ikke_aendres():
    """SKU er produktets identitet og står ikke på listen over redigerbare felter."""
    # Opret produkt
    product = make_product()
    # Forsøg at ændre SKU giver fejl
    with pytest.raises(InvalidChange):
        # Forsøg
        product.change_product_data(field="sku", value="9999999", changed_by="anna", reason="test", now=utcnow())


def test_kan_ikke_synkronisere_foer_validering():
    """Forretningsregel: kun validerede data må sendes til AX og Product Tool."""
    # Opret produkt (ikke valideret)
    product = make_product()
    # Skal give fejl
    with pytest.raises(ProductNotValidated):
        # Forsøg
        product.record_sync_success(SyncSystem.AX, utcnow())


def test_sync_fejl_taeller_forsoeg():
    """Hver fejl tæller op og udsender SyncFailed."""
    # Opret og validér
    product = make_product()
    # Validér
    product.validate_product_data()
    # Ryd events
    product.pull_events()
    # To fejl i træk
    product.record_sync_failure(SyncSystem.PRODUCT_TOOL, utcnow(), "timeout")
    # Anden fejl
    product.record_sync_failure(SyncSystem.PRODUCT_TOOL, utcnow(), "timeout")
    # Tæller er 2
    assert product.sync_statuses[SyncSystem.PRODUCT_TOOL].failed_attempts == 2
    # Begge events er SyncFailed
    assert all(isinstance(e, SyncFailed) for e in product.pull_events())


def test_sku_uniqueness_service():
    """Domain service afgør unikhed ud fra listen af eksisterende SKU'er."""
    # Ny SKU er unik
    assert SkuUniquenessService.is_unique(Sku("1000002"), ["1000001"])
    # Eksisterende SKU er ikke unik
    assert not SkuUniquenessService.is_unique(Sku("1000001"), ["1000001"])


def test_risikoscore_er_hoejere_for_ufuldstaendige_produkter():
    """Pladsholderen for ML-modellen giver højere risiko når data mangler."""
    # Komplet produkt
    good = make_product()
    # Validér
    good.validate_product_data()
    # Ufuldstændigt produkt
    bad = make_product(sku=Sku("1000002"), name=None, bom=[], customs_code=None)
    # Validér
    bad.validate_product_data()
    # Sammenlign scorer
    assert ValidationRiskService.predict_validation_failure(bad) > ValidationRiskService.predict_validation_failure(good)
