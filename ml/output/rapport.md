# Risikomodel - evaluering (logreg-2026-12-16)

- Data: 2759 syntetiske produkter (2024-01-01 til 2026-11-30), 41.9 % fik mindst én valideringsfejl.
- Træning: 2161 produkter før 2026-06-01 (heraf de nyeste 433 til at vælge grænseværdi). Test: 598 produkter fra 2026-06-01 (nyere end træningsdata).
- Valgt grænse: model 0.533, simpel regel fejlrate >= 0.471 (begge valgt på valideringsdata, så højst 30.0 % af produkterne markeres - alarmbudget mod alarmtræthed).
- Eksport kontrolleret: appens Python-beregning afviger højst 2.2e-16 fra scikit-learn.

## Testresultat

| | Precision | Recall | F1 | ROC-AUC | Alarmer | Falske alarmer | Oversete fejl |
|---|---|---|---|---|---|---|---|
| Logistisk regression | 65.1 % | 47.3 % | 54.8 % | 0.709 | 186 | 65 | 135 |
| Simpel regel (tidligere fejlrate) | 56.7 % | 43.0 % | 48.9 % | 0.649 | 194 | 84 | 146 |
| Markér alt | 42.8 % | 100.0 % | 60.0 % | - | 598 | 342 | 0 |

Med samme alarmbudget slår modellen den simple regel: precision 65.1 % mod 56.7 %, recall 47.3 % mod 43.0 %, ROC-AUC 0.709 mod 0.649. "Markér alt" fanger alle fejl, men 342 af 598 alarmer ville være falske (alarmtræthed).

## Bias: nye mod etablerede leverandører (testperiode)

| Gruppe | Produkter | Faktisk fejlandel | Model: recall | Model: precision | Regel: recall | Regel: precision |
|---|---|---|---|---|---|---|
| Nye leverandører | 19 | 31.6 % | 0.0 % | 0.0 % | 0.0 % | 0.0 % |
| Etablerede leverandører | 579 | 43.2 % | 48.4 % | 65.8 % | 44.0 % | 56.7 % |

Nye leverandører har ingen pålidelig fejlrate, så både model og regel giver dem en gennemsnitlig leverandørrisiko: de straffes ikke for at være nye. Modellen kan stadig markere dem på produktets egne data (manglende stykliste, ukendt land, kort deadline). I testperioden var der kun 19 produkter fra nye leverandører, og modellen markerede 2 af dem - tallet er for lille til sikre konklusioner. Anbefaling: koordinatoren bør selv kigge på de første produkter fra en ny leverandør, i stedet for at stole på en lav score.

## Kalibrering (testperiode, 5 grupper efter score)

| Gruppe | Gns. forudsagt | Faktisk fejlandel | Produkter |
|---|---|---|---|
| 1 | 18.1 % | 18.3 % | 120 |
| 2 | 31.8 % | 30.3 % | 119 |
| 3 | 40.9 % | 50.0 % | 120 |
| 4 | 54.4 % | 44.5 % | 119 |
| 5 | 74.8 % | 70.8 % | 120 |

## Forklaring af modellen (odds-ratio pr. standardafvigelse)

| Feature | Odds-ratio | Betydning |
|---|---|---|
| supplier_fail_rate | 1.50 | øger risikoen |
| supplier_avg_response_days | 1.23 | øger risikoen |
| supplier_is_new | 0.98 | sænker risikoen |
| bom_line_count | 1.21 | øger risikoen |
| stykliste_mangler | 1.98 | øger risikoen |
| days_to_deadline | 0.87 | sænker risikoen |

Bemærk: PIM registrerer endnu ikke, hvornår leverandører svarer, så i appen er svartiden altid ukendt og udfyldes med medianen. Den bidrager derfor ikke til scoren i drift, før svartider registreres.

Figurer: `precision_recall.png`, `koefficienter.png`.
