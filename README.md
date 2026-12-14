# Flying Tiger – Product Information Management (MVP)

Prototype til 6. semestereksamen (ØKIT, gruppe 3). MVP'en implementerer bounded contexten
**Product Information Management (PIM)** fra rapportens afsnit 3–4.

**Problemet (Bilag A–C):** Produktkoordinatorerne indtaster de samme produktdata i både AX ERP og Product Tool.
Det giver dobbeltarbejde og tastefejl, og ingen kan se, hvem der har ændret hvad.

**Løsningen:**

1. Produktdata registreres **ét sted**.
2. Data **valideres automatisk** efter faste forretningsregler.
3. Validerede data **synkroniseres automatisk** til AX og Product Tool.
4. Hver ændring **logges** med bruger, tidspunkt og årsag.
5. Mangler der information, får **Supplier Collaboration** besked, så leverandøren kan rykkes.

---

## Indhold

1. [Kom i gang](#1-kom-i-gang)
2. [Hvad sker der, når man registrerer et produkt?](#2-hvad-sker-der-når-man-registrerer-et-produkt)
3. [Mappestruktur – hvor ligger hvad?](#3-mappestruktur--hvor-ligger-hvad)
4. [Arkitektur](#4-arkitektur)
5. [Fra rapport til kode (mapping-tabel)](#5-fra-rapport-til-kode-mapping-tabel)
6. [API-endpoints](#6-api-endpoints)
7. [Forretningsregler](#7-forretningsregler)
8. [Datamodel](#8-datamodel)
9. [Test, CI og drift](#9-test-ci-og-drift)
10. [Afgrænsning – hvad er ikke med?](#10-afgrænsning--hvad-er-ikke-med)

---

## 1. Kom i gang

### Databasen ligger i Neon

Løsningen bruger én fælles PostgreSQL-database i skyen hos [Neon](https://neon.tech) (gratis). Der er
ingen lokal database. Projektet hedder `ft-code-project` og kan ses i
[Neon-konsollen](https://console.neon.tech/app/projects/square-recipe-76433344/), hvor man også kan se
tabellerne direkte i browseren.

Forbindelsesoplysningerne ligger i filen `.env.local` i projektmappen (`DATABASE_URL` m.fl.). Både Docker
og Python læser den automatisk. Filen indeholder adgangskoden, så den må ikke lægges på GitHub eller sendes
rundt i chats. Mangler du filen, så bed om at blive inviteret til Neon-organisationen, og kør derefter i
projektmappen:

```bash
neon login
neon init -y --agent claude-code --org-id org-orange-wildflower-02464048 --project-id square-recipe-76433344 --no-config
```

`neon init` skriver `.env.local` og `.neon` (koblingen til projektet). `--no-config` springer Neons
JavaScript-opsætning (`neon.ts`) over, fordi løsningen er skrevet i Python. Neon CLI installeres med
`npm i -g neon@latest` eller hentes som fil, se [Neons vejledning](https://neon.com/docs/cli/install).

Tabellerne oprettes automatisk, første gang API'et forbinder. Neon giver adressen som `postgresql://...`,
og [database.py](app/shared/database.py) oversætter den selv til den form, SQLAlchemy skal bruge.

**Vigtigt:** Lad kun én person køre API'et ad gangen. Hver kørende API har sin egen outbox-relay, og to
relays mod samme database kan komme til at behandle de samme events samtidig. Neon sætter databasen i dvale
efter 5 minutter uden brug, så det første kald derefter tager et øjeblik.

### Mulighed A – med Docker (anbefalet)

```bash
docker compose up -d --build
# Er port 8000 optaget på din maskine:
API_PORT=8100 docker compose up -d --build
```

Docker starter én container med API'et, som forbinder til Neon. Product Tool er sat til at fejle 20 % af
gangene og være lidt langsomt (jf. Bilag B: *"very slow to load and it freezes"*). Så kan man se, hvordan
løsningen håndterer fejl og prøver igen. Containeren starter automatisk igen, når Docker Desktop starter
(`restart: unless-stopped`). Stop den med `docker compose stop`. Data i Neon påvirkes ikke.

### Mulighed B – med Python

Kræver Python 3.11 eller nyere.

```bash
# 1. Lav et virtuelt miljø og aktivér det
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

# 2. Installér afhængigheder
pip install -r requirements.txt

# 3. Start API'et
uvicorn app.main:app --reload
```

Er port 8000 optaget på din maskine, så start med `uvicorn app.main:app --reload --port 8100` og brug
port 8100 i stedet.

### Åbn løsningen

- **http://localhost:8000**: hjemmesiden for produktkoordinatorer. Den har dashboard, produktliste,
  registrering, ret data med ændringslog, leverandøranmodninger og AX/Product Tool side om side.
- **http://localhost:8000/docs**: en interaktiv side, hvor alle API-endpoints kan afprøves direkte
  ("Try it out").

### Eksempeldata

Neon-databasen indeholder allerede 45 eksempelprodukter fra
[data/eksempel_produkter.csv](data/eksempel_produkter.csv). Skal de indlæses igen, fx i en ny Neon-branch,
så kør `python3 scripts/seed_via_api.py`, mens API'et kører. Produkter, hvis SKU allerede findes, springes
over (409).

### Se databasen i VS Code

Brug fx extensionen "PostgreSQL" med værdierne fra `DATABASE_URL_UNPOOLED` i `.env.local`. Formatet er
`postgresql://BRUGER:ADGANGSKODE@HOST/DATABASE`. Port `5432`, og vælg SSL ("Secure Connection").

### Køre testene

```bash
pytest -v
```

### Demo i fem trin (til eksamen)

Brug hjemmesiden på http://localhost:8000:

1. **Registrér produkt:** udfyld alle felter. Produktet åbnes bagefter og står som *Valideret* og
   *Synkroniseret* til både AX og Product Tool.
2. **AX & Product Tool:** samme produkt ligger i begge systemer, men hvert system har sine egne feltnavne.
   Det er anti-corruption layer'et, der har oversat.
3. **Registrér et produkt uden toldkode:** valideringen fejler. Under **Leverandøranmodninger** står der
   nu en anmodning til leverandøren.
4. **Produkter → klik på produktet → Ret produktdata:** udfyld toldkoden og en årsag. Produktet
   valideres og synkroniseres igen, og **ændringsloggen** viser, hvem der har ændret hvad og hvorfor.
5. **Dashboard:** overblik over status, fejlede synkroniseringer, risikoscore og ventende events.
6. **Slet et fejlregistreret produkt:** åbn produktet, angiv en årsag under **Slet produkt** og bekræft.
   Produktet forsvinder også fra AX og Product Tool, og **Senest slettede produkter** på dashboardet viser,
   hvem der slettede det og hvorfor.

De samme trin kan også køres direkte mod API'et på `/docs`.

---

## 2. Hvad sker der, når man registrerer et produkt?

```
Produktkoordinator
      │  POST /products
      ▼
RegisterProductDataHandler ──► Product.register_product_data()
      │                          (SKU-format, unik SKU via SkuUniquenessService)
      ▼
Én databasetransaktion:  pim_product + outbox_event("ProductDataRegistered")
      │
      ▼  OutboxRelay sender eventet videre via EventBus
ValidateProductDataHandler ──► Product.validate_product_data()
      │
      ├── OK ──────► "ProductDataValidated" ──► SyncProductDataHandler
      │                                            ├─► AxAdapter          ──► AX ERP
      │                                            └─► ProductToolAdapter ──► Product Tool
      │                                                  │ fejl? "SyncFailed" ──► prøv igen (max 3)
      │
      └── Mangler ─► "ValidationFailed" ──► Supplier Collaboration (opretter anmodning til leverandør)
```

Det svarer til Event Stormingens lane for PIM (figur 13), bare automatiseret. Hver pil efter outboxen er en
**policy**: "når X sker, så gør Y". Policies'erne kobles sammen i [app/bootstrap.py](app/bootstrap.py).

---

## 3. Mappestruktur – hvor ligger hvad?

```
FTCode/
├── app/
│   ├── main.py                     Starter API'et, oversætter fejl til HTTP-koder, drift-endpoints
│   ├── bootstrap.py                "Composition root": kobler porte, adaptere, handlers og events sammen
│   │
│   ├── pim/                        ★ Bounded context: Product Information Management (MVP'en)
│   │   ├── domain/                 Forretningslogik – kender INTET til database, API eller AX
│   │   │   ├── product.py          Product (aggregate root) med alle forretningsregler
│   │   │   ├── value_objects.py    Sku, BomLine, SyncStatus (+ SyncSystem, SyncState)
│   │   │   ├── entities.py         ChangeLogEntry
│   │   │   ├── events.py           Domain events (tabel 4)
│   │   │   ├── services.py         SkuUniquenessService, ValidationRiskService
│   │   │   └── errors.py           Forretningsfejl
│   │   ├── application/            Applikationslaget – dirigerer, men har ingen forretningsregler
│   │   │   ├── ports.py            Porte: ProductRepository, AxPort, ProductToolPort, UnitOfWork
│   │   │   ├── commands.py         RegisterProductData, ChangeProductData
│   │   │   ├── handlers.py         Register-/Validate-/Change-/SyncProductDataHandler
│   │   │   └── queries.py          Læsning til API og dashboard
│   │   ├── infrastructure/         Adaptere – konkrete teknologier
│   │   │   ├── orm.py              Databasetabeller (pim_*)
│   │   │   ├── repository.py       SqlProductRepository + SqlUnitOfWork
│   │   │   └── legacy_adapters.py  Anti-corruption layer: AxAdapter, ProductToolAdapter
│   │   └── api.py                  REST-endpoints under /products
│   │
│   ├── supplier_collaboration/     Stub: modtager ValidationFailed (egen tabel sc_*)
│   │   └── listener.py
│   ├── static/                     Hjemmesiden (vises på forsiden "/")
│   │   ├── index.html              Sidens opbygning: faner, formularer og sidepanel
│   │   ├── style.css               Udseende
│   │   └── app.js                  Kalder API'et og viser svarene (ingen forretningslogik)
│   ├── legacy_simulators/          Simulerede AX ERP og Product Tool (syntetiske data)
│   │   └── systems.py
│   └── shared/                     Fælles infrastruktur for alle moduler
│       ├── database.py             Databaseforbindelse til Neon (læser .env.local)
│       ├── outbox.py               Outbox-tabel, EventBus og OutboxRelay
│       ├── events.py               Basisklasse for domain events
│       └── clock.py                Tid i UTC
│
├── data/eksempel_produkter.csv     Eksempeldata (kan åbnes i Excel)
├── scripts/
│   ├── import_eksempeldata.py      Indlæser eksempeldata direkte i databasen
│   └── seed_via_api.py             Indlæser eksempeldata gennem det kørende API (+ eksempler på rettelser)
├── tests/
│   ├── test_domain.py              Forretningsregler testet UDEN database
│   └── test_api_flow.py            Hele flowet testet gennem API'et
├── Dockerfile, docker-compose.yml  Container-opsætning
├── .env.local, .neon               Forbindelse til den fælles Neon-database (hemmelig, må ikke på GitHub)
└── .github/workflows/ci.yml        CI: kører tests og bygger Docker-image ved hvert push
```

**Sådan læser man koden:** Start i [app/pim/domain/product.py](app/pim/domain/product.py), hvor
forretningsreglerne ligger. Fortsæt med [app/pim/application/handlers.py](app/pim/application/handlers.py)
og slut med [app/bootstrap.py](app/bootstrap.py), der viser, hvordan det hele hænger sammen. Alle linjer
er kommenteret på dansk.

---

## 4. Arkitektur

### Modulær monolit (afsnit 4.1)

Løsningen er **én applikation i én container**, men den er delt op i moduler med klare grænser:

- `pim` og `supplier_collaboration` har hver deres tabeller (præfikserne `pim_` og `sc_`).
- Modulerne importerer **aldrig** hinandens interne klasser.
- Modulerne kommunikerer **kun via domain events** gennem outboxen. Supplier Collaboration kender kun
  produktets id og ikke PIM's model.

Så kan et modul senere flyttes ud som selvstændig service uden at ændre domænemodellen.

### Ports & adapters (hexagonal arkitektur)

```
         Primær adapter                      Sekundære adaptere
        (driver systemet)                  (drives af systemet)

   ┌──────────┐     ┌─────────────────────────────┐     ┌──────────────────────┐
   │ REST API │────►│  application  (handlers)    │────►│ SqlProductRepository │──► PostgreSQL (Neon)
   │  api.py  │     │        │                    │     ├──────────────────────┤
   └──────────┘     │        ▼                    │────►│ AxAdapter        ACL │──► AX ERP
                    │  domain (Product, regler)   │     ├──────────────────────┤
                    │  ports.py = abstrakte porte │────►│ ProductToolAdapter ACL──► Product Tool
                    └─────────────────────────────┘     └──────────────────────┘
```

Domænet kender kun de abstrakte porte. Derfor:

- kan forretningsreglerne testes uden database (se `tests/test_domain.py`)
- kan databasen skiftes (SQLite, PostgreSQL eller MongoDB) ved kun at skrive en ny adapter
- påvirker ændringer i AX eller Product Tool kun `legacy_adapters.py`

### Anti-corruption layer (figur 15)

De simulerede legacy-systemer har bevidst **andre feltnavne** end PIM:

| PIM (vores model) | AX ERP                | Product Tool        |
|-------------------|-----------------------|---------------------|
| `sku`             | `ItemId`              | `article_number`    |
| `name`            | `ItemName`            | `title`             |
| `supplier_id`     | `VendAccount`         | `supplier`          |
| `origin_country`  | `OrigCountryRegionId` | `country_of_origin` |
| `customs_code`    | `TaxTariffCode`       | `hs_code`           |
| `bom`             | `BOM[ItemId, BOMQty, UnitId]` | `materials[name, amount, unit]` |

Adapterne oversætter både **data** og **fejl**: `AxUnavailableError` og `ProductToolTimeout` bliver til
vores egen `LegacySystemError`.

### Outbox-mønsteret og eventual consistency

Produktet og dets events gemmes i **samme transaktion**. Bagefter sender `OutboxRelay` eventsene videre.
Går applikationen ned imellem, bliver eventsene sendt ved næste opstart, så **intet event går tabt**.

Prisen er to ting:

- **At-least-once:** Et event kan blive leveret to gange. Supplier Collaboration er derfor idempotent:
  `source_event_id` er unik (se testen `test_samme_event_to_gange_giver_kun_en_anmodning`).
- **Eventual consistency:** Andre moduler reagerer kort efter, ikke i samme øjeblik.

---

## 5. Fra rapport til kode (mapping-tabel)

| Begreb i rapporten (tabel 3, figur 18)    | Type             | Klasse i koden | Tabel |
|-------------------------------------------|------------------|----------------|-------|
| Produkt                                   | Aggregate root   | `Product` – [product.py](app/pim/domain/product.py) | `pim_product` |
| SKU                                       | Value object     | `Sku` – [value_objects.py](app/pim/domain/value_objects.py) | `pim_product.sku` (UNIQUE) |
| BOM                                       | Value object     | `BomLine` | `pim_bom_line` |
| Synkroniseringsstatus                     | Value object     | `SyncStatus` | `pim_sync_status` (UNIQUE product_id + system) |
| Ændring                                   | Entitet          | `ChangeLogEntry` – [entities.py](app/pim/domain/entities.py) | `pim_change_log_entry` |
| Redigeringsdeadline                       | Felt + regel     | `Product.edit_deadline`, `change_product_data()` | `pim_product.edit_deadline` |
| Unik SKU                                  | Domain service   | `SkuUniquenessService` – [services.py](app/pim/domain/services.py) | – |
| ValidationRiskService (ML)                | Domain service   | `ValidationRiskService` (regelbaseret pladsholder) | – |
| ProductRepository, AxPort, ProductToolPort | Porte           | [ports.py](app/pim/application/ports.py) | – |
| Register/Validate/Change/Delete/Sync…Handler | Application service | [handlers.py](app/pim/application/handlers.py) | – |
| Domain events (tabel 4)                   | Events           | [events.py](app/pim/domain/events.py) | `outbox_event` |
| Anti-corruption layer                     | Adaptere         | [legacy_adapters.py](app/pim/infrastructure/legacy_adapters.py) | – |
| Optimistisk låsning                       | Teknisk          | `version_id_col` i [orm.py](app/pim/infrastructure/orm.py) | `pim_product.version` |

### Events og hvem der lytter (tabel 4)

| Event                   | Udløses af                | Lyttes på af |
|-------------------------|---------------------------|--------------|
| `ProductDataRegistered` | `register_product_data()` | `ValidateProductDataHandler` (validerer automatisk) |
| `ProductDataValidated`  | `validate_product_data()` | `SyncProductDataHandler` (synkroniserer) |
| `ValidationFailed`      | `validate_product_data()` | Supplier Collaboration (anmodning til leverandør) |
| `ProductDataSynced`     | `record_sync_success()`   | Dashboardet (læser status) |
| `SyncFailed`            | `record_sync_failure()`   | `SyncProductDataHandler` (nyt forsøg, maks. 3) |
| `ProductDataChanged`    | `change_product_data()`   | `ValidateProductDataHandler` (validerer igen) |
| `ProductDataDeleted`    | `delete_product_data()`   | `SyncProductDataHandler` (fjerner fra AX og Product Tool), Supplier Collaboration (fjerner anmodninger), dashboardet (viser sletningen) |

---

## 6. API-endpoints

| Metode | Sti | Use case |
|--------|-----|----------|
| `POST`  | `/products` | Register product data |
| `GET`   | `/products` | Oversigt |
| `GET`   | `/products/{id}` | Ét produkt med status og risikoscore |
| `PATCH` | `/products/{id}` | Change product data |
| `DELETE` | `/products/{id}` | Delete product data (body: `deleted_by`, `reason`, `has_extended_rights`) |
| `POST`  | `/products/{id}/validate` | Validate product data (manuelt) |
| `POST`  | `/products/{id}/sync` | Sync product data (manuelt, fx efter fejl) |
| `GET`   | `/products/{id}/changelog` | View change history |
| `GET`   | `/dashboard` | Overblik og observability |
| `GET`   | `/supplier-collaboration/requests` | Anmodninger fra ValidationFailed |
| `GET`   | `/legacy/ax`, `/legacy/product-tool` | Se indholdet i de simulerede systemer |
| `POST`  | `/outbox/relay` | Kør outbox-relay'en manuelt |
| `GET`   | `/` | Hjemmesiden (brugerflade) |
| `GET`   | `/health` | Sundhedstjek |

Eksempel på registrering:

```json
POST /products
{
  "sku": "1000001",
  "supplier_id": "SUP-NINGBO-01",
  "registered_by": "anna.pc",
  "name": "Halloween græskarlampe",
  "origin_country": "CN",
  "customs_code": "94054990",
  "bom": [{"material": "Plastik", "quantity": 120, "unit": "g"}]
}
```

Fejl returneres som `{"error": "<Fejltype>", "detail": "<forklaring>"}`:

| Statuskode | Hvornår |
|------------|---------|
| 404 | Produktet findes ikke |
| 409 | SKU'en findes allerede, eller produktet er ændret af en anden samtidig |
| 403 | Redigeringsdeadline er overskredet |
| 422 | Ugyldige data |

---

## 7. Forretningsregler

Alle regler håndhæves i `Product` eller i et value object. De kan derfor ikke omgås via API'et.

| Regel | Hvor | Kilde |
|-------|------|-------|
| SKU er præcis 7 cifre* | `Sku` | – |
| SKU skal være unik | `SkuUniquenessService` | Tabel 3 |
| BOM-mængde > 0, gyldig enhed (g, kg, pcs, m, cm, ml, l) | `BomLine` | – |
| Komplet = navn + landekode (2 bogstaver) + toldkode (6–10 cifre) + min. én BOM-linje | `_find_missing_fields()` | Bilag C |
| Kun validerede data må synkroniseres | `ensure_can_sync()` | Afsnit 4.2 |
| Ændringer efter deadline kræver udvidede rettigheder | `change_product_data()` | Bilag B |
| Hver ændring kræver en årsag og logges med bruger og tidspunkt | `change_product_data()` | Bilag B |
| Sletning kræver en årsag og udvidede rettigheder efter deadline. Hvem, hvornår og hvorfor bevares i `ProductDataDeleted` | `delete_product_data()` | Bilag B |
| En ændring nulstiller valideringen, så data skal valideres igen | `change_product_data()` | – |
| SKU kan ikke ændres (identitet) | `EDITABLE_FIELDS` | – |
| Maks. 3 automatiske genforsøg ved synkroniseringsfejl | `SyncProductDataHandler.MAX_SYNC_ATTEMPTS` | – |

\* SKU-formatet og valideringsreglerne er antagelser i MVP'en. De bør afstemmes med Flying Tiger.

---

## 8. Datamodel

Ét `Product`-aggregat gemmes i fire tabeller i én transaktion. Events gemmes i `outbox_event` i samme
transaktion.

```
pim_product (product_id PK, sku UNIQUE, name, supplier_id, origin_country,
             customs_code, edit_deadline, validation_status, missing_fields, version)
   ├── 1:N  pim_bom_line         (id, product_id FK, position, material, quantity, unit)
   ├── 1:2  pim_sync_status      (id, product_id FK, system, state, last_attempt_at,
   │                              failed_attempts, last_error)   UNIQUE(product_id, system)
   └── 1:N  pim_change_log_entry (entry_id PK, product_id FK, changed_by, changed_at,
                                  changed_field, old_value, new_value, reason)

outbox_event (id, event_id UNIQUE, module, event_type, payload JSON,
              occurred_at, published_at, attempts)

sc_information_request (id, source_event_id UNIQUE, product_id, sku,
                        supplier_id, missing_fields JSON, created_at)
```

**Valg af database:** Databasen er PostgreSQL hos Neon. Koden bruger SQLAlchemy, så testene kan køre mod
en midlertidig SQLite-fil uden netværk, mens løsningen selv bruger Neon. Vi har valgt PostgreSQL frem for MongoDB, fordi
outbox-mønsteret kræver, at produktet og dets events gemmes i én transaktion, og fordi reglerne om unik
SKU, én synkroniseringsstatus pr. system og idempotente leverandøranmodninger håndhæves som
UNIQUE-constraints i databasen. Valget påvirker kun adapterne i `infrastructure/`. Domænet er det samme.

---

## 9. Test, CI og drift

- **Tests:** 30 tests i alt.
  - `test_domain.py` tester forretningsreglerne helt uden database.
  - `test_api_flow.py` tester hele flowet: registrering, validering, synkronisering, ændringslog,
    deadline, dublet-SKU, Product Tool-nedbrud med genforsøg, idempotens og sletning (også når Product
    Tool er nede under oprydningen).
- **CI:** [.github/workflows/ci.yml](.github/workflows/ci.yml) kører testene og bygger Docker-imaget ved
  hvert push til GitHub.
- **Observability – "hvordan opdager vi fejl, før brugerne gør?":**
  - Logning af alle handlinger: `INFO` ved succes, `WARNING` ved synkroniseringsfejl og `ERROR`, når
    genforsøg opgives.
  - `GET /dashboard` viser fejlede synkroniseringer, produkter med høj risiko og antal ventende
    outbox-events. Vokser `outbox_pending_events`, er relay'en gået i stå.
  - `GET /health` kan bruges af Docker eller overvågningsværktøjer.
- **Konfiguration via miljøvariabler:**

  | Variabel | Standard | Betydning |
  |----------|----------|-----------|
  | `DATABASE_URL` | læses fra `.env.local` | Forbindelsen til Neon (`postgresql://...` virker direkte) |
  | `PRODUCT_TOOL_FAILURE_RATE` | `0` | Sandsynlighed for at Product Tool fejler (0–1) |
  | `PRODUCT_TOOL_LATENCY_SECONDS` | `0` | Kunstig forsinkelse i Product Tool |
  | `API_PORT` | `8000` | API'ets port i docker-compose |

---

## 10. Afgrænsning – hvad er ikke med?

| Ikke med i MVP'en | Status |
|-------------------|--------|
| **Product Documentation** (figur 20) | Kun designet. Er ikke implementeret. |
| **Supplier Collaboration** (figur 19) | Kun stub. Modtager `ValidationFailed` og opretter en anmodning, men sender ingen e-mails, deadlines eller rykkere. Næste skridt er `InformationRequest`-aggregatet med `EmailPort`. |
| **Rigtige AX- og Product Tool-integrationer** | Erstattet af simulatorer med syntetiske data. Simulatorernes indhold ligger kun i hukommelsen og nulstilles ved genstart. |
| **Login og roller** | Bruger og "udvidede rettigheder" sendes i requesten. I en rigtig løsning kommer de fra login (fx Azure AD). |
| **ValidationRiskService** | Regelbaseret pladsholder. Kan erstattes af en ML-model trænet på historiske valideringsfejl og forsinkelser. |
| **Outbox-relay** | Kører efter hver request og ved opstart. I produktion bør den køre som en separat baggrundsproces eller bruge en message broker. |
