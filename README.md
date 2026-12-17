# PIM – et system til produktdata

## Hvad gør programmet?

Programmet er et fælles sted, hvor man registrerer oplysninger om produkter: navn, leverandør,
oprindelsesland, toldkode og hvilke materialer produktet består af (styklisten).

Når et produkt er registreret, gør programmet resten selv:

1. **Tjekker oplysningerne.** Mangler der fx en toldkode, bliver produktet markeret som "Mangler information".
2. **Sender produktet videre** til de to andre systemer, **AX** og **Product Tool**, så ingen skal taste det
   ind flere gange.
3. **Laver en leverandøranmodning**, hvis der mangler noget, så man kan se, hvad leverandøren skal sende.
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
stoppes, fordi de ligger i databasen i skyen.

---

## Hjemmesiden

| Fane | Hvad kan man der? |
|------|-------------------|
| **Dashboard** | Overblik: hvor mange produkter der er, hvor mange der mangler information, hvad der er gået galt, og hvilke produkter der er slettet. |
| **Produkter** | Liste over alle produkter. Klik på et produkt for at se detaljer, rette oplysninger eller slette det. |
| **Registrér produkt** | Formular til et nyt produkt. Kun SKU (varenummer, 7 cifre) og leverandør skal udfyldes. Her kan man også indlæse mange produkter fra en Excel-fil. |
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
          │                              (fejler det, prøver programmet igen)
          │
          └── Noget mangler ───────► 3. Der laves en leverandøranmodning om de manglende oplysninger

 Uanset udfaldet: 4. ML-modellen beregner en risikoscore (se "Risikoscore" nedenfor)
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

### Indlæse produkter fra Excel

Under **Registrér produkt** → **Indlæs fra Excel** kan man vælge en Excel-fil (.xlsx), hvor hver række er ét
produkt. Klik på **Hent skabelon** for at få en fil med de rigtige kolonner og en eksempelrække.
Filen `data/eksempel_produkter.xlsx` indeholder 45 eksempelprodukter i samme format.

| Kolonne | Eksempel | Skal udfyldes? |
|---------|----------|----------------|
| SKU | `1000101` | Ja |
| Leverandør | `SUP-NINGBO-01` | Ja |
| Navn | `Halloween græskarlampe` | Nej |
| Oprindelsesland | `CN` | Nej |
| Toldkode | `94054990` | Nej |
| Stykliste | `Plastik:120:g \| LED:1:pcs` | Nej |
| Redigeringsdeadline | `2027-01-31` | Nej (standard er 30 dage) |

- Overskrifterne må stå i en hvilken som helst rækkefølge og må også være på engelsk (fx `customs_code`).
  Kolonner programmet ikke kender, springes over.
- Hver række tjekkes med de samme regler som formularen. En række med fejl (fx en SKU der allerede findes)
  bliver ikke oprettet, men resten af filen bliver. Efter indlæsningen vises en tabel med resultatet for hver række.
- Formatér SKU- og toldkode-kolonnerne som **tekst** i Excel, så nuller i starten ikke forsvinder. Skabelonen er
  allerede sat op sådan.
- Filen må højst være 5 MB og have 5.000 rækker.

### Slette et produkt

Er et produkt registreret ved en fejl, kan det slettes: klik på produktet → **Slet produkt** → skriv en
årsag → bekræft. Produktet fjernes også fra AX og Product Tool, og eventuelle leverandøranmodninger om det
forsvinder med det. Hvem der slettede hvad og hvorfor kan ses på dashboardet under **Senest slettede produkter**.

### Regler programmet håndhæver

| Regel | Hvad sker der, hvis den brydes? |
|-------|-------------------------------|
| SKU skal være præcis 7 cifre | Produktet bliver ikke gemt |
| Samme SKU må kun findes én gang | Produktet bliver ikke gemt |
| Oprindelsesland skal være en landekode med 2 bogstaver (fx `DK`, `CN`) | Forespørgslen afvises (422) |
| Toldkode skal være 6–10 cifre | Forespørgslen afvises (422) |
| Et komplet produkt har navn, landekode, toldkode og mindst ét materiale | Produktet markeres "Mangler information", og der laves en leverandøranmodning |
| Kun komplette produkter sendes til AX og Product Tool | Produktet bliver ikke sendt |
| Rettelser og sletninger kræver en årsag | Handlingen afvises |
| Efter **redigeringsdeadline** (30 dage efter registrering) kræver rettelser og sletninger "udvidede rettigheder" | Handlingen afvises, medmindre feltet "udvidede rettigheder" er sat |
| Materialer skal have en mængde over 0 og en gyldig enhed (g, kg, pcs, m, cm, ml, l) | Produktet bliver ikke gemt |
| SKU kan ikke rettes | Handlingen afvises |

### Statusord

| I databasen | På siden |
|-------------|----------|
| `VALID` | Valideret |
| `NOT_VALIDATED` | Afventer |
| `INVALID` | Mangler information |
| `PENDING` (synkronisering) | Ikke synkroniseret |
| `SUCCEEDED` (synkronisering) | Synkroniseret |
| `FAILED` (synkronisering) | Fejlet |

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

Tabellerne ligger i skemaet **`pim`**. Strukturen er beskrevet i filen
[db/pim_schema.sql](db/pim_schema.sql). Programmet opretter skemaet selv, hvis det mangler.

| Tabel | Indhold |
|-------|---------|
| `product` | Ét produkt pr. række: SKU, navn, leverandør, land, toldkode, status og deadline |
| `bom_line` | Styklisten: materialerne i hvert produkt, nummereret med `line_no` |
| `validation_issue` | Hvilke felter der mangler, når et produkt har status "Mangler information" |
| `sync_status` | Om produktet er sendt til AX og Product Tool, hvor mange forsøg der har været, og sidste fejl |
| `change_log_entry` | Ændringsloggen: hvem rettede hvad, hvornår og hvorfor |
| `outbox_event` | "Udbakken" med alle beskeder (events), også dem om slettede produkter |
| `risk_assessment` | Risikoscorer fra ML-modellen: score, modelversion og de værdier scoren byggede på |

**Leverandører:** Leverandøren gemmes som et UUID (et lange ID), ikke som et navn som `SUP-NINGBO-01`. Det
samme leverandørnavn giver altid det samme UUID. Navnet kan ikke læses tilbage fra databasen.

**Leverandøranmodninger** har ingen egen tabel. De findes ud fra de produkter, der har status "Mangler
information", og den seneste "ValidationFailed"-besked om hvert produkt.

**Deadline:** Redigeringsdeadline gemmes som en dato. Den er gyldig til kl. 23:59:59 UTC den dato.

**Vigtigt:** Lad kun én person ad gangen køre programmet. Kører to personer det samtidig, kan de to
programmer komme til at behandle de samme beskeder på samme tid. Neon sætter databasen på pause efter
5 minutter uden brug, så det første klik derefter kan tage et par sekunder.

---

## Risikoscore (machine learning)

Hvert produkt får en **risikoscore** mellem 0 % og 100 %: sandsynligheden for, at produktet får
valideringsfejl. Scoren beregnes af en **logistisk regression**, valgt fordi den er nem at forklare.
Den bruger:

- leverandørens tidligere fejlrate (kun hvis leverandøren har mindst 5 tidligere produkter)
- om leverandøren er ny
- leverandørens svartid (registreres ikke i PIM endnu, så her bruges et gennemsnit)
- oprindelsesland
- antal linjer i styklisten, og om styklisten mangler
- antal dage fra registrering til redigeringsdeadline

Produkter over modellens grænse markeres som **Høj risiko** på dashboardet. Scoren **prioriterer kun**:
det er koordinatoren, der beslutter, hvad der skal ske. Hver score gemmes i tabellen `risk_assessment`
sammen med modelversionen og de værdier, den blev beregnet ud fra, så den altid kan forklares bagefter.

Modellen trænes i et separat projekt i mappen [ml/](ml/README.md). Der findes ingen rigtige historiske
data, så projektet genererer syntetiske data. Træningen gemmer modellen som
[app/pim/infrastructure/risk_model.json](app/pim/infrastructure/risk_model.json), som programmet læser
ved opstart. Når en ny model er trænet, genstartes programmet, og alle produkter vurderes igen med
`POST /risk-assessments/rescore`. Mangler modelfilen, kører programmet videre uden risikoscore.

## Hvor ligger hvad i koden?

Koden er delt i lag. Hvert lag har én opgave, og hver linje i koden har en kommentar på dansk, der
forklarer, hvad den gør.

```
FTCode/
├── app/                          Selve programmet
│   ├── main.py                   Starter programmet og hjemmesiden
│   ├── bootstrap.py              Samler alle delene og bestemmer, hvem der reagerer på hvilke beskeder
│   │
│   ├── pim/                      Produktdata (hele programmet)
│   │   ├── domain/               REGLERNE: hvad et produkt er, og hvad man må og ikke må
│   │   │   ├── product.py          Produktet og alle reglerne for det
│   │   │   ├── value_objects.py    Små byggesten: SKU, materiale-linje, synkroniseringsstatus
│   │   │   ├── entities.py         En linje i ændringsloggen
│   │   │   ├── events.py           Beskederne (fx "Produktet er registreret")
│   │   │   ├── services.py         Tjek af unik SKU og beregning af risikoscore
│   │   │   ├── risk.py             Risikomodellen (logistisk regression) og risikovurderingen
│   │   │   └── errors.py           Fejltyper (fx "SKU findes allerede")
│   │   ├── application/          STYRINGEN: udfører en handling trin for trin
│   │   │   ├── commands.py         Beskrivelse af handlingerne (registrér, ret, slet)
│   │   │   ├── handlers.py         Udfører handlingerne
│   │   │   ├── queries.py          Henter data til hjemmesiden, dashboardet og leverandøranmodninger
│   │   │   └── ports.py            Beskriver hvad databasen og AX/Product Tool skal kunne
│   │   ├── infrastructure/       FORBINDELSERNE til omverdenen
│   │   │   ├── orm.py              Hvordan tabellerne i databasen ser ud
│   │   │   ├── repository.py       Gemmer, henter og sletter produkter i databasen
│   │   │   ├── excel_import.py     Læser Excel-filer og fordeler kolonnerne på produktets felter
│   │   │   ├── risk_model.py       Indlæser den trænede model
│   │   │   ├── risk_model.json     Den trænede model (lavet af ml/train.py)
│   │   │   └── legacy_adapters.py  Oversætter til AX's og Product Tools egne feltnavne
│   │   └── api.py                Adresserne hjemmesiden kalder (fx "registrér produkt")
│   │
│   ├── legacy_simulators/        De simulerede AX og Product Tool
│   ├── shared/                   Fælles værktøjer
│   │   ├── database.py             Forbindelsen til databasen og oprettelse af skemaet
│   │   ├── outbox.py               "Udbakken" og relay'en, der sender beskeder videre
│   │   ├── events.py               Fælles opbygning af beskeder
│   │   └── clock.py                Tidspunkter
│   └── static/                   Hjemmesiden (det du ser i browseren)
│       ├── index.html              Sidens indhold og faner
│       ├── style.css               Farver og layout
│       └── app.js                  Henter data og viser dem på siden
│
├── db/pim_schema.sql             Databasens struktur (skemaet pim)
├── data/eksempel_produkter.xlsx  45 eksempelprodukter, kan indlæses under "Indlæs fra Excel"
├── ml/                           Træning af risikomodellen (eget projekt, se ml/README.md)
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
- **Beskederne** (events) er den eneste måde, de forskellige dele af programmet taler sammen på. De kender
  ikke hinandens indre, så det ene kan ændres uden at ødelægge det andet.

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

Programmet har 43 automatiske tests. De tjekker reglerne og hele forløbet fra registrering til AX og
Product Tool, inklusiv rettelser, sletninger, import fra Excel og hvad der sker, når Product Tool er nede.

Testene bruger deres egen midlertidige database, så de rører aldrig de rigtige data. Kør dem sådan:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pytest -v
```

---

## Indstillinger

| Indstilling | Hvad gør den? | Standard |
|-------------|---------------|----------|
| `DATABASE_URL` | Adressen på databasen | Læses fra `.env.local` |
| `PRODUCT_TOOL_FAILURE_RATE` | Hvor ofte det simulerede Product Tool fejler (0 = aldrig, 1 = altid) | 0,2 i Docker |
| `PRODUCT_TOOL_LATENCY_SECONDS` | Hvor langsomt det simulerede Product Tool svarer | 0,3 sekunder i Docker |
| `API_PORT` | Hvilken port hjemmesiden bruger | 8000 |
| `RISK_MODEL_PATH` | Hvor modelfilen ligger | `app/pim/infrastructure/risk_model.json` |

Er port 8000 optaget på din computer, så start med `API_PORT=8100 docker compose up -d --build` og åbn
http://localhost:8100.

---

## Hvad er ikke med?

- **Login:** Brugernavnet skrives i feltet øverst på siden. Der er ingen adgangskode.
- **Rigtige AX og Product Tool:** Programmet bruger simulerede udgaver, som tømmes ved genstart.
- **E-mails til leverandører:** Anmodningerne oprettes, men der sendes ingen e-mails.
- **Rigtige træningsdata:** Risikomodellen er trænet på syntetiske data. Med rigtige data skal den trænes igen.
- **Leverandørers svartid:** Registreres ikke endnu, så modellen bruger et gennemsnit.

---

## Brug af AI i udviklingen

Koden er lavet med et **agentic coding setup**: AI-agenten **Claude Code** (Anthropic, model Claude Opus)
kørt som udvidelse i VS Code. Agenten kan læse og skrive filer i projektet, køre kommandoer (fx tests og
Docker) og arbejde mod databasen på Neon. Den arbejder ud fra vores beskeder og arbejder i trin, som vi
følger med i og godkender undervejs.

**Hvem har lavet hvad**

| Del | Mennesker (gruppe 3) | AI-agent (Claude Code) |
|-----|----------------------|------------------------|
| Krav, domænemodel, events og arkitektur | Udarbejdet i rapporten | Har fulgt designet i koden |
| Databaseskema ([db/pim_schema.sql](db/pim_schema.sql)) | Skrevet af gruppen | Tilføjet to kolonner til `sync_status` (`failed_attempts`, `last_error`) |
| Programkode, kommentarer og tests | Beskrevet hvad der skulle laves, gennemgået og afprøvet resultatet | Skrevet koden ud fra vores beskrivelser |
| Excel-import | Bestilt funktionen | Implementeret den |
| Flytning af data til Neon | Godkendt hvert skridt, fx sletning af de gamle tabeller | Udført flytningen og kontrolleret antallet af rækker |
| ML-projektet ([ml/](ml/README.md)) | Specificeret modellen i rapporten (afsnit 6.3) | Genereret syntetiske data, trænet og evalueret modellen og koblet den på PIM |
| README og ML-rapport | Gennemgået | Skrevet udkast |
| Commits og push til GitHub | Udført af gruppen | Ingen |

**Commits og branches:** Alt er lavet på branchen `main`. Commits frem til og med "Rettelser" er
committet af gruppen og angiver ikke, hvilke dele AI-agenten har skrevet. Fra og med næste commit markeres
kode skrevet med AI-agenten med linjen `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` i
commit-beskeden, så det fremgår af historikken.

**Ansvar:** Gruppen står inde for alt indhold, også det der er lavet med hjælp fra AI. Vi har gennemgået
koden, kørt de automatiske tests og afprøvet programmet, og vi kan forklare, hvordan koden realiserer
designet i rapporten.

**AI som en del af løsningen:** Risikomodellen (logistisk regression) er en del af selve løsningen og
den faglige besvarelse. Den er beskrevet i rapporten og i [ml/README.md](ml/README.md), ikke i
AI-deklarationen.
