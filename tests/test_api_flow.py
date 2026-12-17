"""End-to-end tests: API -> handlers -> database -> outbox -> legacy-adaptere.

Hver test får sin egen SQLite-fil (tmp_path), så testene ikke påvirker hinanden.
"""

# timedelta bruges til deadlines
from datetime import timedelta

# pytest-fixtures
import pytest
# TestClient kalder API'et uden at starte en rigtig server
from fastapi.testclient import TestClient

# Byg-funktionen
# Selve FastAPI-app'en
from app.main import app
# Tid
from app.shared.clock import utcnow

# Et komplet, gyldigt produkt som udgangspunkt
COMPLETE = {
    # SKU
    "sku": "1000001",
    # Leverandør
    "supplier_id": "SUP-NINGBO-01",
    # Hvem
    "registered_by": "anna.pc",
    # Navn
    "name": "Halloween græskarlampe",
    # Land
    "origin_country": "CN",
    # Toldkode
    "customs_code": "94054990",
    # Stykliste
    "bom": [{"material": "Plastik", "quantity": 120, "unit": "g"}],
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Giver en TestClient med en frisk database for hver test."""
    # Peg DATABASE_URL på en midlertidig SQLite-fil
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    # Product Tool fejler ikke, medmindre testen selv beder om det
    monkeypatch.setenv("PRODUCT_TOOL_FAILURE_RATE", "0")
    # 'with' kører app'ens opstart (lifespan), som bygger containeren
    with TestClient(app) as test_client:
        # Giv klienten til testen
        yield test_client


def test_registrering_valideres_og_synkroniseres_automatisk(client):
    """Ét input -> data havner i BÅDE AX og Product Tool i hvert systems eget format."""
    # Registrér produktet
    response = client.post("/products", json=COMPLETE)
    # 201 Created
    assert response.status_code == 201
    # Hent id
    product_id = response.json()["product_id"]
    # Hent produktet (baggrundsopgaven med outbox-relay'en er kørt i TestClient)
    product = client.get(f"/products/{product_id}").json()
    # Det er valideret
    assert product["validation_status"] == "VALID"
    # Synkroniseret til AX
    assert product["sync_status"]["AX"]["state"] == "SUCCEEDED"
    # Synkroniseret til Product Tool
    assert product["sync_status"]["PRODUCT_TOOL"]["state"] == "SUCCEEDED"
    # AX har varen med AX's feltnavne (anti-corruption layer har oversat)
    assert client.get("/legacy/ax").json()["1000001"]["TaxTariffCode"] == "94054990"
    # Product Tool har artiklen med sine egne feltnavne
    assert client.get("/legacy/product-tool").json()["1000001"]["hs_code"] == "94054990"


def test_manglende_information_giver_leverandoeranmodning(client):
    """ValidationFailed giver en leverandøranmodning via outboxen."""
    # Produkt uden toldkode
    incomplete = {**COMPLETE, "customs_code": None}
    # Registrér
    product_id = client.post("/products", json=incomplete).json()["product_id"]
    # Hent produktet
    product = client.get(f"/products/{product_id}").json()
    # Valideringen er fejlet
    assert product["validation_status"] == "INVALID"
    # Det er IKKE sendt til AX
    assert product["sync_status"]["AX"]["state"] == "PENDING"
    # Der er nu en leverandøranmodning
    requests = client.get("/supplier-collaboration/requests").json()
    # Én anmodning om toldkoden
    assert requests[0]["missing_fields"] == ["customs_code"]


def test_dublet_sku_afvises(client):
    """SkuUniquenessService afviser samme SKU to gange (409 Conflict)."""
    # Første gang OK
    client.post("/products", json=COMPLETE)
    # Anden gang afvises
    assert client.post("/products", json=COMPLETE).status_code == 409


def test_ugyldig_sku_giver_422(client):
    """Forkert SKU-format afvises af value object'et."""
    # SKU med bogstaver
    response = client.post("/products", json={**COMPLETE, "sku": "ABC"})
    # 422 Unprocessable
    assert response.status_code == 422


def test_rettelse_logges_og_synkroniseres_igen(client):
    """Ændring -> ændringslog -> ny validering -> ny synkronisering."""
    # Produkt uden navn (fejler validering)
    product_id = client.post("/products", json={**COMPLETE, "name": None}).json()["product_id"]
    # Ret navnet
    response = client.patch(
        f"/products/{product_id}",
        json={"field": "name", "value": "Græskarlampe", "changed_by": "anna.pc", "reason": "Leverandør sendte navn"},
    )
    # OK
    assert response.status_code == 200
    # Nu er produktet valideret og synkroniseret
    assert client.get(f"/products/{product_id}").json()["sync_status"]["AX"]["state"] == "SUCCEEDED"
    # Ændringsloggen viser hvem, hvad og hvorfor
    log = client.get(f"/products/{product_id}/changelog").json()
    # Seneste linje
    assert (log[-1]["changed_by"], log[-1]["changed_field"], log[-1]["reason"]) == ("anna.pc", "name", "Leverandør sendte navn")


def test_aendring_efter_deadline_giver_403(client):
    """Redigeringsdeadline håndhæves af systemet."""
    # Produkt med deadline i går
    body = {**COMPLETE, "edit_deadline": (utcnow() - timedelta(days=1)).isoformat()}
    # Registrér
    product_id = client.post("/products", json=body).json()["product_id"]
    # Forsøg at ændre uden rettigheder
    change = {"field": "name", "value": "X", "changed_by": "anna.pc", "reason": "test"}
    # 403 Forbidden
    assert client.patch(f"/products/{product_id}", json=change).status_code == 403
    # Med udvidede rettigheder: OK
    assert client.patch(f"/products/{product_id}", json={**change, "has_extended_rights": True}).status_code == 200


def test_product_tool_nede_giver_genforsoeg_og_vises_paa_dashboard(client):
    """Product Tool fejler altid -> 3 forsøg -> giver op -> synligt på dashboardet."""
    # Få Product Tool til at fejle hver gang
    client.app.state.container.product_tool.failure_rate = 1.0
    # Registrér
    product_id = client.post("/products", json=COMPLETE).json()["product_id"]
    # Hent produktet
    product = client.get(f"/products/{product_id}").json()
    # AX lykkedes stadig
    assert product["sync_status"]["AX"]["state"] == "SUCCEEDED"
    # Product Tool fejlede
    assert product["sync_status"]["PRODUCT_TOOL"]["state"] == "FAILED"
    # Præcis 3 forsøg (MAX_SYNC_ATTEMPTS)
    assert product["sync_status"]["PRODUCT_TOOL"]["failed_attempts"] == 3
    # Dashboardet viser fejlen
    dashboard = client.get("/dashboard").json()
    # Én fejlet synkronisering
    assert dashboard["failed_syncs"][0]["system"] == "PRODUCT_TOOL"
    # Ingen events hænger i outboxen
    assert dashboard["outbox_pending_events"] == 0


def _delete(client, product_id, **extra):
    """Hjælper: DELETE med body (TestClient.delete kan ikke sende JSON)."""
    # Standard-input til sletning
    body = {"deleted_by": "anna.pc", "reason": "Registreret ved en fejl", **extra}
    # Send forespørgslen
    return client.request("DELETE", f"/products/{product_id}", json=body)


def test_sletning_fjerner_produktet_overalt_og_spores_paa_dashboardet(client):
    """Slet -> væk fra PIM, AX, Product Tool og leverandøranmodningerne, men synligt på dashboardet."""
    # Et komplet produkt (synkroniseres til AX og Product Tool)
    complete_id = client.post("/products", json=COMPLETE).json()["product_id"]
    # Et ufuldstændigt produkt (giver en leverandøranmodning)
    incomplete_id = client.post("/products", json={**COMPLETE, "sku": "1000002", "customs_code": None}).json()["product_id"]
    # Forudsætninger: data ligger i AX og der er en anmodning
    assert "1000001" in client.get("/legacy/ax").json()
    # Der er én leverandøranmodning (for produktet uden toldkode)
    assert len(client.get("/supplier-collaboration/requests").json()) == 1
    # Slet begge
    assert _delete(client, complete_id).status_code == 200
    # Slet også det ufuldstændige produkt (med en anden årsag)
    assert _delete(client, incomplete_id, reason="Forkert leverandør").status_code == 200
    # Produkterne findes ikke længere
    assert client.get(f"/products/{complete_id}").status_code == 404
    # Produktlisten er tom
    assert client.get("/products").json() == []
    # Fjernet fra AX og Product Tool (via ProductDataDeleted-policyen)
    assert "1000001" not in client.get("/legacy/ax").json()
    # Og fra Product Tool
    assert "1000001" not in client.get("/legacy/product-tool").json()
    # Leverandøranmodningen er væk sammen med produktet
    assert client.get("/supplier-collaboration/requests").json() == []
    # Dashboardet viser hvem der slettede hvad og hvorfor (nyeste først)
    dashboard = client.get("/dashboard").json()
    # Listen over slettede produkter
    deleted = dashboard["recently_deleted"]
    # Begge produkter står der, nyeste først
    assert [d["sku"] for d in deleted] == ["1000002", "1000001"]
    # Hvem og hvorfor er gemt
    assert deleted[0]["deleted_by"] == "anna.pc" and deleted[0]["reason"] == "Forkert leverandør"
    # Ingen events hænger i outboxen
    assert dashboard["outbox_pending_events"] == 0
    # SKU'en kan bruges igen til en ny, korrekt registrering
    assert client.post("/products", json=COMPLETE).status_code == 201


def test_sletning_kraever_aarsag_og_respekterer_deadline(client):
    """Uden årsag: 422. Efter deadline uden rettigheder: 403. Ukendt produkt: 404."""
    # Produkt med deadline i går
    body = {**COMPLETE, "edit_deadline": (utcnow() - timedelta(days=1)).isoformat()}
    # Registrér produktet
    product_id = client.post("/products", json=body).json()["product_id"]
    # Uden årsag
    assert _delete(client, product_id, reason="").status_code == 422
    # Efter deadline uden rettigheder
    assert _delete(client, product_id).status_code == 403
    # Med udvidede rettigheder
    assert _delete(client, product_id, has_extended_rights=True).status_code == 200
    # Igen: produktet findes ikke
    assert _delete(client, product_id, has_extended_rights=True).status_code == 404


def test_sletning_proeves_igen_naar_product_tool_er_nede(client):
    """Fejler Product Tool under oprydningen, prøver outboxen igen senere (at-least-once)."""
    # Registrér og synkronisér
    product_id = client.post("/products", json=COMPLETE).json()["product_id"]
    # Product Tool går ned
    container = client.app.state.container
    # Product Tool fejler nu hver gang
    container.product_tool.failure_rate = 1.0
    # Slet: selve sletningen lykkes, men oprydningen i Product Tool fejler
    assert _delete(client, product_id).status_code == 200
    # AX er ryddet op
    assert "1000001" not in client.get("/legacy/ax").json()
    # Men artiklen ligger stadig i Product Tool
    assert "1000001" in client.get("/legacy/product-tool").json()
    # Eventet venter i outboxen på et nyt forsøg
    assert client.get("/dashboard").json()["outbox_pending_events"] == 1
    # Product Tool kommer op igen, og relay'en prøver igen
    container.product_tool.failure_rate = 0.0
    # Kør outbox-relay'en manuelt
    client.post("/outbox/relay")
    # Nu er artiklen væk, og outboxen er tom
    assert "1000001" not in client.get("/legacy/product-tool").json()
    # Outboxen er tom
    assert client.get("/dashboard").json()["outbox_pending_events"] == 0


def test_hjemmesiden_vises(client):
    """Forsiden og dens filer kan hentes."""
    # Forsiden svarer med HTML
    assert "<!DOCTYPE html>" in client.get("/").text
    # JavaScript-filen findes
    assert client.get("/static/app.js").status_code == 200
    # CSS-filen findes
    assert client.get("/static/style.css").status_code == 200


def test_ugyldig_landekode_afvises_for_at_databasen_kan_gemme_den(client):
    """Databasen kræver en landekode med to bogstaver, så andre værdier afvises med 422."""
    # Landekode med tre bogstaver
    response = client.post("/products", json={**COMPLETE, "origin_country": "CHN"})
    # 422 Unprocessable
    assert response.status_code == 422
    # Produktet er ikke gemt
    assert client.get("/products").json() == []


def test_samme_leverandoer_giver_samme_uuid_og_skemaets_statusnavne(client):
    """Leverandørkoden gemmes som et fast UUID, og statusnavnene følger skemafilen."""
    # Registrér to produkter fra samme leverandør
    first = client.post("/products", json=COMPLETE).json()["product_id"]
    second = client.post("/products", json={**COMPLETE, "sku": "1000002"}).json()["product_id"]
    # Produkterne viser samme leverandør-UUID
    assert client.get(f"/products/{first}").json()["supplier_id"] == client.get(f"/products/{second}").json()["supplier_id"]
    # Det er et UUID, og ikke koden
    assert client.get(f"/products/{first}").json()["supplier_id"] != COMPLETE["supplier_id"]
    # Valideret produkt har status VALID
    assert client.get(f"/products/{first}").json()["validation_status"] == "VALID"


def test_deadline_dato_gaelder_til_midnat_dansk_tid():
    """En deadline gemt som dato slutter kl. 23:59:59 dansk tid, ikke UTC."""
    # Hent omregningerne fra repository'et
    from datetime import date as _date, datetime as _dt, timezone as _tz
    from app.pim.infrastructure.repository import date_to_deadline, deadline_to_date
    # 15. december slutter 23:59:59 dansk vintertid = 22:59:59 UTC
    assert date_to_deadline(_date(2026, 12, 15)).astimezone(_tz.utc) == _dt(2026, 12, 15, 22, 59, 59, tzinfo=_tz.utc)
    # Kl. 23:30 UTC den 15. er allerede den 16. i Danmark
    assert deadline_to_date(_dt(2026, 12, 15, 23, 30, tzinfo=_tz.utc)) == _date(2026, 12, 16)
    # Om sommeren er forskellen to timer
    assert date_to_deadline(_date(2026, 7, 1)).astimezone(_tz.utc).hour == 21


def test_risikovurdering_gemmes_efter_validering(client):
    """Efter validering beregner ML-modellen en risikoscore, som gemmes og vises."""
    # Registrér et komplet produkt
    good_id = client.post("/products", json=COMPLETE).json()["product_id"]
    # Og et produkt uden stykliste og land
    bad_id = client.post("/products", json={**COMPLETE, "sku": "1000002", "bom": [], "origin_country": None}).json()["product_id"]
    # Hent produkterne
    good, bad = client.get(f"/products/{good_id}").json(), client.get(f"/products/{bad_id}").json()
    # Begge er vurderet
    assert good["risk_score"] is not None and bad["risk_score"] is not None
    # Det ufuldstændige produkt har højere risiko
    assert bad["risk_score"] > good["risk_score"]
    # Modelversion og features er gemt, så scoren kan forklares
    assert bad["risk_model_version"].startswith("logreg-")
    # Styklisten mangler i features
    assert bad["risk_features"]["stykliste_mangler"] == 1
    # Dashboardet viser højeste risiko først
    assert client.get("/dashboard").json()["highest_risk"][0]["sku"] == "1000002"


def test_leverandoerhistorik_bruges_i_risikoscoren(client):
    """Leverandørens tidligere valideringsfejl tæller med, når den har nok historik."""
    # Fem produkter fra samme leverandør, alle uden toldkode (giver ValidationFailed)
    for i in range(5):
        # Registrér
        client.post("/products", json={**COMPLETE, "sku": f"100001{i}", "customs_code": None})
    # Det sjette produkt fra leverandøren
    product_id = client.post("/products", json={**COMPLETE, "sku": "1000020"}).json()["product_id"]
    # Features for vurderingen
    features = client.get(f"/products/{product_id}").json()["risk_features"]
    # Leverandøren er ikke længere ny
    assert features["supplier_is_new"] == 0
    # Alle fem tidligere produkter fejlede
    assert features["supplier_fail_rate"] == 1.0


def test_rescore_og_sletning_med_vurderinger(client):
    """Rescore laver nye vurderinger, og et produkt med vurderinger kan stadig slettes."""
    # Registrér
    product_id = client.post("/products", json=COMPLETE).json()["product_id"]
    # Vurdér alle igen
    assert client.post("/risk-assessments/rescore").json() == {"assessed": 1}
    # Slet produktet (risk_assessment har ON DELETE RESTRICT, så vurderingerne skal slettes først)
    assert _delete(client, product_id).status_code == 200


def test_appen_virker_uden_risikomodel(tmp_path, monkeypatch):
    """Mangler modelfilen, kører PIM videre uden risikoscore."""
    # Frisk database
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    # Peg på en fil der ikke findes
    monkeypatch.setenv("RISK_MODEL_PATH", str(tmp_path / "findes_ikke.json"))
    # Start appen
    with TestClient(app) as test_client:
        # Registrér
        product_id = test_client.post("/products", json=COMPLETE).json()["product_id"]
        # Produktet er valideret, men har ingen score
        product = test_client.get(f"/products/{product_id}").json()
        # Valideret
        assert product["validation_status"] == "VALID"
        # Ingen score
        assert product["risk_score"] is None
        # Rescore giver 503
        assert test_client.post("/risk-assessments/rescore").status_code == 503

