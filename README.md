# PIM – et system til produktdata

## Hvad gør programmet?

Programmet er et fælles sted, hvor man registrerer oplysninger om produkter: navn, leverandør,
oprindelsesland, toldkode og hvilke materialer produktet består af (styklisten).

Når et produkt er registreret, gør programmet resten selv:

1. **Tjekker oplysningerne.** Mangler der fx en toldkode, bliver produktet markeret som "Mangler information".
2. **Sender produktet videre** til de to andre systemer, **AX** og **Product Tool**, så ingen skal taste det
   ind flere gange.
3. **Giver leverandøren besked**, hvis der mangler noget.
4. **Husker alle ændringer:** hvem der har rettet hvad, hvornår og hvorfor.

AX og Product Tool er i dette program **simulerede**. Det er små "falske" udgaver, der kun findes, mens
programmet kører. Deres indhold forsvinder, når programmet genstartes.

---

## Sådan starter du programmet

### Før du starter første gang

Du skal have:

- **Docker Desktop** installeret og startet ([docker.com](https://www.docker.com/products/docker-desktop/)).
- Filen **`.env.local`** i projektmappen. Den indeholder adgangen til databasen (se
  [Databasen](#databasen) nedenfor). Mangler du filen, så spørg en fra gruppen.

### Start

Åbn en terminal i projektmappen og skriv:

```bash
docker compose up -d --build
```

Åbn derefter **http://localhost:8000** i din browser.

### Stop

```bash
docker compose stop
```

Programmet starter automatisk igen, næste gang Docker Desktop starter. Data går ikke tabt, når programmet
stoppes.

---

## Hjemmesiden

| Fane | Hvad kan man der? |
|------|-------------------|
| **Dashboard** | Overblik: hvor mange produkter der er, hvor mange der mangler information, hvad der er gået galt, og hvilke produkter der er slettet. |
| **Produkter** | Liste over alle produkter. Klik på et produkt for at se detaljer, rette oplysninger eller slette det. |
| **Registrér produkt** | Formular til et nyt produkt. Kun SKU (varenummer, 7 cifre) og leverandør skal udfyldes. |
| **Leverandøranmodninger** | Produkter, hvor leverandøren skal sende manglende oplysninger. Laves automatisk. |
| **AX & Product Tool** | Viser, hvad der er sendt til de to andre systemer, og hvordan oplysningerne ser ud dér. |

Øverst til højre skriver du dit **brugernavn**. Det bliver gemt sammen med alt, du registrerer, retter
eller sletter.

**Tip:** Siden **http://localhost:8000/docs** viser alle programmets funktioner og lader dig afprøve dem
direkte (knappen "Try it out").

---

## Hvad sker der, når man registrerer et produkt?

```
 Du udfylder formularen
          │
          ▼
 1. Produktet gemmes i databasen
          │
          ▼
 2. Programmet tjekker oplysningerne
          │
          ├── Alt er i orden ──────► 3. Sendes til AX og Product Tool
          │                              (fejler det, prøver programmet igen op til 3 gange)
          │
          └── Noget mangler ───────► 3. Leverandøren får en anmodning om de manglende oplysninger
```

Trin 2 og 3 sker af sig selv lige efter trin 1. Det tager under et sekund.

**Hvordan ved programmet, at det skal gå videre til næste trin?**
Hver gang noget sker, skriver programmet en lille besked (et **event**) i en slags "udbakke" i databasen,
fx "Produktet er registreret" eller "Oplysningerne er i orden". En del af programmet, der kaldes
**relay'en**, tømmer udbakken og giver beskederne videre til de dele af programmet, der skal reagere.
Fordi beskederne ligger i databasen, går de ikke tabt, selvom programmet går ned undervejs.

### Rette et produkt

Klik på produktet, vælg hvilket felt du vil rette, skriv den nye værdi og en **årsag**. Programmet tjekker
oplysningerne igen og sender dem videre igen. Rettelsen kan ses i **ændringsloggen** nederst i panelet.

### Slette et produkt

Er et produkt registreret ved en fejl, kan det slettes: klik på produktet → **Slet produkt** → skriv en
årsag → bekræft. Produktet fjernes også fra AX og Product Tool, og eventuelle leverandøranmodninger om det
slettes. Hvem der slettede hvad og hvorfor kan ses på dashboardet under **Senest slettede produkter**.

### Regler programmet håndhæver

| Regel | Hvad sker der, hvis den brydes? |
|-------|-------------------------------|
| SKU skal være præcis 7 cifre | Produktet bliver ikke gemt |
| Samme SKU må kun findes én gang | Produktet bliver ikke gemt |
| Et komplet produkt har navn, landekode (2 bogstaver), toldkode (6-10 cifre) og mindst ét materiale | Produktet markeres "Mangler information", og leverandøren får besked |
| Kun komplette produkter sendes til AX og Product Tool | Produktet bliver ikke sendt |
| Rettelser og sletninger kræver en årsag | Handlingen afvises |
| Efter **redigeringsdeadline** (30 dage efter registrering) kræver rettelser og sletninger "udvidede rettigheder" | Handlingen afvises, medmindre feltet "udvidede rettigheder" er sat |
| Materialer skal have en mængde over 0 og en gyldig enhed (g, kg, pcs, m, cm, ml, l) | Produktet bliver ikke gemt |
| SKU kan ikke rettes | Handlingen afvises |

---

## Databasen

Alle data ligger i én fælles database i skyen hos **Neon** (en gratis udbyder af PostgreSQL-databaser).
Alle i gruppen arbejder derfor på de samme data.

- Databasen kan ses i browseren i
  [Neon-konsollen](https://console.neon.tech/app/projects/square-recipe-76433344/) under **Tables**.
- Adgangen ligger i filen **`.env.local`**. Den indeholder adgangskoden, så den må **ikke** deles uden for
  gruppen eller lægges på GitHub.

**Mangler du `.env.local`?** Bliv inviteret til Neon-organisationen, installér Neons program (`neon`), og
skriv i projektmappen:

```bash
neon login
neon init -y --agent claude-code --org-id org-orange-wildflower-02464048 --project-id square-recipe-76433344 --no-config
```

**Se databasen i VS Code:** Installér udvidelsen "PostgreSQL" og opret en forbindelse med oplysningerne fra
linjen `DATABASE_URL_UNPOOLED` i `.env.local`. Den har formen
`postgresql://BRUGER:ADGANGSKODE@SERVER/DATABASE`. Brug port `5432` og vælg en sikker forbindelse (SSL).

### Tabellerne i databasen

| Tabel | Indhold |
|-------|---------|
| `pim_product` | Ét produkt pr. række: SKU, navn, leverandør, land, toldkode, status |
| `pim_bom_line` | Styklisten: materialerne i hvert produkt |
| `pim_sync_status` | Om produktet er sendt til AX og Product Tool, og om det gik godt |
| `pim_change_log_entry` | Ændringsloggen: hvem rettede hvad, hvornår og hvorfor |
| `sc_information_request` | Anmodninger til leverandører om manglende oplysninger |
| `outbox_event` | "Udbakken" med alle beskeder (events), også dem om slettede produkter |

**Vigtigt:** Lad kun én person ad gangen køre programmet. Kører to personer det samtidig, kan de to
programmer komme til at behandle de samme beskeder på samme tid. Neon sætter databasen på pause efter
5 minutter uden brug, så det første klik derefter kan tage et par sekunder.

---

## Hvor ligger hvad i koden?

Koden er delt i lag. Hvert lag har én opgave, og hver linje i koden har en kommentar på dansk, der
forklarer, hvad den gør.

```
FTCode/
├── app/                          Selve programmet
│   ├── main.py                   Starter programmet og hjemmesiden
│   ├── bootstrap.py              Samler alle delene og bestemmer, hvem der reagerer på hvilke beskeder
│   │
│   ├── pim/                      Produktdata (hovedparten af programmet)
│   │   ├── domain/               REGLERNE: hvad et produkt er, og hvad man må og ikke må
│   │   │   ├── product.py          Produktet og alle reglerne for det
│   │   │   ├── value_objects.py    Små byggesten: SKU, materiale-linje, synkroniseringsstatus
│   │   │   ├── entities.py         En linje i ændringsloggen
│   │   │   ├── events.py           Beskederne (fx "Produktet er registreret")
│   │   │   ├── services.py         Tjek af unik SKU og beregning af risikoscore
│   │   │   └── errors.py           Fejltyper (fx "SKU findes allerede")
│   │   ├── application/          STYRINGEN: udfører en handling trin for trin
│   │   │   ├── commands.py         Beskrivelse af handlingerne (registrér, ret, slet)
│   │   │   ├── handlers.py         Udfører handlingerne
│   │   │   ├── queries.py          Henter data til hjemmesiden og dashboardet
│   │   │   └── ports.py            Beskriver hvad databasen og AX/Product Tool skal kunne
│   │   ├── infrastructure/       FORBINDELSERNE til omverdenen
│   │   │   ├── orm.py              Hvordan tabellerne i databasen ser ud
│   │   │   ├── repository.py       Gemmer, henter og sletter produkter i databasen
│   │   │   └── legacy_adapters.py  Oversætter til AX's og Product Tools egne feltnavne
│   │   └── api.py                Adresserne hjemmesiden kalder (fx "registrér produkt")
│   │
│   ├── supplier_collaboration/   Leverandøranmodninger (opretter og fjerner dem)
│   ├── legacy_simulators/        De simulerede AX og Product Tool
│   ├── shared/                   Fælles værktøjer
│   │   ├── database.py             Forbindelsen til databasen (læser .env.local)
│   │   ├── outbox.py               "Udbakken" og relay'en, der sender beskeder videre
│   │   ├── events.py               Fælles opbygning af beskeder
│   │   └── clock.py                Tidspunkter
│   └── static/                   Hjemmesiden (det du ser i browseren)
│       ├── index.html              Sidens indhold og faner
│       ├── style.css               Farver og layout
│       └── app.js                  Henter data og viser dem på siden
│
├── data/eksempel_produkter.csv   45 eksempelprodukter (kan åbnes i Excel)
├── scripts/
│   ├── seed_via_api.py             Lægger eksempelprodukterne ind via det kørende program
│   └── import_eksempeldata.py      Lægger eksempelprodukterne direkte i databasen
├── tests/                        Automatiske tests, der tjekker at programmet virker
├── Dockerfile                    Opskriften på programmets "container"
├── docker-compose.yml            Hvordan Docker starter programmet
├── requirements.txt              De Python-pakker programmet bruger
└── .env.local                    Adgangen til databasen (hemmelig)
```

**Sådan læser man koden:** Start i [app/pim/domain/product.py](app/pim/domain/product.py), hvor reglerne
står. Se derefter [app/pim/application/handlers.py](app/pim/application/handlers.py) for, hvordan en
handling udføres. Til sidst viser [app/bootstrap.py](app/bootstrap.py), hvordan delene hænger sammen.

### Hvorfor lagene?

- **Reglerne** (`domain`) ved intet om databasen, hjemmesiden eller AX. Derfor kan de testes for sig selv,
  og de kan ikke omgås.
- **Forbindelserne** (`infrastructure`) er de eneste, der ved, hvordan databasen og AX/Product Tool ser ud.
  Ændrer AX sine feltnavne, skal kun én fil rettes.
- **Modulerne** `pim` og `supplier_collaboration` taler kun sammen via beskeder. De kender ikke hinandens
  indre, så det ene kan ændres uden at ødelægge det andet.

### AX og Product Tool bruger andre feltnavne

Programmet oversætter selv:

| I programmet | I AX | I Product Tool |
|--------------|------|----------------|
| SKU | `ItemId` | `article_number` |
| Navn | `ItemName` | `title` |
| Leverandør | `VendAccount` | `supplier` |
| Oprindelsesland | `OrigCountryRegionId` | `country_of_origin` |
| Toldkode | `TaxTariffCode` | `hs_code` |
| Stykliste | `BOM` | `materials` |

---

## Tests

Programmet har 30 automatiske tests. De tjekker reglerne og hele forløbet fra registrering til AX og
Product Tool, inklusiv rettelser, sletninger og hvad der sker, når Product Tool er nede.

Testene bruger deres egen midlertidige database, så de rører aldrig de rigtige data. Kør dem sådan:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pytest -v
```

Testene kører også automatisk på GitHub, hver gang der lægges ny kode op.

---

## Indstillinger

| Indstilling | Hvad gør den? | Standard |
|-------------|---------------|----------|
| `DATABASE_URL` | Adressen på databasen | Læses fra `.env.local` |
| `PRODUCT_TOOL_FAILURE_RATE` | Hvor ofte det simulerede Product Tool fejler (0 = aldrig, 1 = altid) | 0,2 i Docker |
| `PRODUCT_TOOL_LATENCY_SECONDS` | Hvor langsomt det simulerede Product Tool svarer | 0,3 sekunder i Docker |
| `API_PORT` | Hvilken port hjemmesiden bruger | 8000 |

Er port 8000 optaget på din computer, så start med `API_PORT=8100 docker compose up -d --build` og åbn
http://localhost:8100.

---

## Hvad er ikke med?

- **Login:** Brugernavnet skrives i feltet øverst på siden. Der er ingen adgangskode.
- **Rigtige AX og Product Tool:** Programmet bruger simulerede udgaver, som tømmes ved genstart.
- **E-mails til leverandører:** Anmodningerne oprettes, men der sendes ingen e-mails.
- **Risikoscore:** Beregnes ud fra simple regler (fx hvor mange felter der mangler).
