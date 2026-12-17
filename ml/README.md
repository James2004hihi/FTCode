# ML – risikomodel for nye produkter

Dette projekt træner den model, som PIM bruger til at give nye produkter en **risikoscore**: sandsynligheden
for, at produktet får valideringsfejl. Modellen er en **logistisk regression**, fordi den er nem at forklare:
hver oplysning har én vægt, som siger, om den øger eller sænker risikoen.

Modellen **prioriterer kun**. Den viser koordinatoren, hvilke produkter der bør kigges på først, men det er
koordinatoren, der beslutter.

## Mapper og filer

```
ml/
├── generate_data.py   Laver syntetiske data (der findes ingen rigtige historiske data)
├── train.py           Træner, evaluerer og eksporterer modellen til PIM
├── requirements.txt   Pakker til træningen (scikit-learn, pandas, numpy, matplotlib)
├── data/
│   ├── produkthistorik.csv               Ét produkt pr. række med features og facit
│   └── leverandoerer_sande_vaerdier.csv  Leverandørernes "skjulte" sande værdier (kun til forklaring)
└── output/
    ├── rapport.md            Resultaterne (tal til opgaven)
    ├── precision_recall.png  Model mod simpel regel
    └── koefficienter.png     Hvad driver scoren
```

## Sådan kører du det

Fra projektmappen (FTCode):

```bash
python3 -m venv ml/.venv
ml/.venv/bin/pip install -r ml/requirements.txt
ml/.venv/bin/python ml/generate_data.py   # laver ml/data/
ml/.venv/bin/python ml/train.py           # laver ml/output/ og app/pim/infrastructure/risk_model.json
```

Genstart derefter PIM (`docker compose up -d --build`), og kald `POST /risk-assessments/rescore`, så alle
produkter vurderes med den nye model.

## Data

`generate_data.py` laver ca. 2.700 produkter fra januar 2024 til november 2026, med flest i august til
november (Halloween og jul). Data er syntetiske, men bygget op, så de ligner virkeligheden: hver leverandør
har en skjult fejltilbøjelighed og svartid, og risikoen afhænger også af stykliste, land og deadline. Der er
tilfældig støj, som ingen oplysning kan forklare. Data er de samme hver gang (fast "seed").

**Ingen viden om fremtiden:** Leverandørens fejlrate og svartid beregnes kun ud fra produkter og svar, der lå
**før** det enkelte produkt blev registreret. Det samme gør PIM, når det beregner en score.

| Feature | Betydning |
|---------|-----------|
| `supplier_fail_rate` | Andel af leverandørens tidligere produkter med valideringsfejl (ukendt ved færre end 5) |
| `supplier_avg_response_days` | Leverandørens gennemsnitlige svartid på anmodninger |
| `supplier_is_new` | 1 hvis leverandøren har færre end 5 tidligere produkter |
| `origin_country` | Oprindelsesland (`UKENDT` hvis det mangler) |
| `bom_line_count` | Antal linjer i styklisten |
| `stykliste_mangler` | 1 hvis der ingen stykliste er |
| `days_to_deadline` | Dage fra registrering til redigeringsdeadline |
| `had_validation_error` | **Facit:** 1 hvis produktet fik mindst én valideringsfejl |

## Træning og evaluering

- **Tidsopdeling:** Modellen trænes på produkter før 1. juni 2026 og testes på produkter derefter, altså på
  **nyere data end træningsdata**, som i drift.
- **Alarmbudget mod alarmtræthed:** Grænsen for "høj risiko" vælges, så højst 30 % af produkterne markeres.
  Grænsen vælges på de nyeste 20 % af træningsperioden, ikke på testdata.
- **Sammenligning:** Modellen skal slå en **simpel regel** (leverandørens tidligere fejlrate) med det samme
  alarmbudget. Begge måles på precision (hvor mange alarmer der var rigtige) og recall (hvor mange fejl der
  blev fanget).
- **Bias:** Resultaterne vises for nye og etablerede leverandører hver for sig. Nye leverandører har ingen
  pålidelig fejlrate, så de får en gennemsnitlig leverandørrisiko i stedet for at blive straffet for at være nye.
- **Kalibrering:** Rapporten viser, om en score på fx 60 % også betyder, at ca. 60 % af produkterne fejler.

Se tallene i [output/rapport.md](output/rapport.md).

## Sådan bruger PIM modellen

`train.py` eksporterer modellen som tal (medianer, gennemsnit, vægte og grænse) til
`app/pim/infrastructure/risk_model.json`. PIM regner scoren ud med ren Python i
`app/pim/domain/risk.py`, så programmet ikke har brug for scikit-learn. `train.py` tjekker, at PIM's
beregning giver præcis det samme som scikit-learn.

I PIM beregnes scoren, hver gang et produkt er valideret, og den gemmes i tabellen `risk_assessment` med
modelversion og de værdier, scoren byggede på.

**Begrænsning:** PIM registrerer endnu ikke, hvornår leverandører svarer på anmodninger. Svartiden er derfor
ukendt i drift og udfyldes med medianen fra træningen.
