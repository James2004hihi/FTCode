"""Træner og evaluerer risikomodellen (logistisk regression) og eksporterer den til PIM.

Trin:
1. Indlæs ml/data/produkthistorik.csv (lav den med generate_data.py).
2. Opdel efter TID: træning = før 2026-06-01, test = fra 2026-06-01 (nyere data end træningen).
   De sidste 20 % af træningsperioden bruges som validering til at vælge grænseværdien.
3. Sammenlign modellen med en simpel regel (leverandørens tidligere fejlrate) og med "markér alt".
4. Tjek bias (nye mod etablerede leverandører), kalibrering og alarmtræthed.
5. Gem figurer og ml/output/rapport.md, og eksportér app/pim/infrastructure/risk_model.json.

Kør fra projektmappen:  ml/.venv/bin/python ml/train.py
"""

# json skriver modelfilen
import json
# sys bruges til at kunne importere appens domænekode
import sys
# date giver dags dato til modelversionen
from datetime import date
# Path håndterer filstier
from pathlib import Path

# matplotlib tegner figurerne; "Agg" tegner til fil uden vindue
import matplotlib
# Vælg fil-backend før pyplot importeres
matplotlib.use("Agg")
# pyplot er tegne-API'et
import matplotlib.pyplot as plt
# numpy til regning med tabeller af tal
import numpy as np
# pandas til at læse og arbejde med CSV-data
import pandas as pd
# ColumnTransformer behandler numeriske og kategoriske kolonner forskelligt
from sklearn.compose import ColumnTransformer
# SimpleImputer udfylder manglende værdier med medianen
from sklearn.impute import SimpleImputer
# Den logistiske regression
from sklearn.linear_model import LogisticRegression
# Evalueringsmål
from sklearn.metrics import (
    # Gennemsnitlig præcision (arealet under precision-recall-kurven)
    average_precision_score,
    # Forvekslingsmatrice (sande/falske positive/negative)
    confusion_matrix,
    # F1 = balancen mellem precision og recall
    f1_score,
    # Precision = hvor mange alarmer der var rigtige
    precision_score,
    # Data til precision-recall-kurven
    precision_recall_curve,
    # Recall = hvor mange af de rigtige fejl der blev fanget
    recall_score,
    # ROC-AUC = hvor godt scoren rangerer fejl over ikke-fejl
    roc_auc_score,
)
# Pipeline kæder forbehandling og model sammen
from sklearn.pipeline import Pipeline
# OneHotEncoder gør land til 0/1-kolonner; StandardScaler standardiserer tal
from sklearn.preprocessing import OneHotEncoder, StandardScaler

# Mappen ml/
ML_DIR = Path(__file__).resolve().parent
# Projektets rodmappe
ROOT = ML_DIR.parent
# Gør det muligt at importere app.pim.domain.risk (til kontrol af eksporten)
sys.path.insert(0, str(ROOT))
# Appens rene Python-version af modellen
from app.pim.domain.risk import UNKNOWN_COUNTRY, RiskFeatures, RiskModel  # noqa: E402

# Datafilen
DATA_FILE = ML_DIR / "data" / "produkthistorik.csv"
# Mappen til rapport og figurer
OUTPUT_DIR = ML_DIR / "output"
# Hvor modellen eksporteres til, så PIM kan bruge den
MODEL_FILE = ROOT / "app" / "pim" / "infrastructure" / "risk_model.json"
# Testperioden starter her (alt fra denne dato er "nyere data")
TEST_START = "2026-06-01"
# Andel af træningsperioden (den nyeste del) der bruges til at vælge grænseværdi
VALIDATION_SHARE = 0.20
# Alarmbudget: højst 30 % af nye produkter må markeres som "høj risiko" (modvirker alarmtræthed)
ALERT_BUDGET = 0.30
# Numeriske features (rækkefølgen bruges også i eksporten)
NUMERIC = [
    # Leverandørens tidligere fejlrate
    "supplier_fail_rate",
    # Leverandørens gennemsnitlige svartid
    "supplier_avg_response_days",
    # 1 hvis leverandøren er ny
    "supplier_is_new",
    # Antal styklistelinjer
    "bom_line_count",
    # 1 hvis styklisten mangler helt
    "stykliste_mangler",
    # Dage til redigeringsdeadline
    "days_to_deadline",
]
# Kategorisk feature
CATEGORICAL = ["origin_country"]
# Facit-kolonnen
TARGET = "had_validation_error"
# Farver (fra den validerede standardpalet): blå = model, orange = simpel regel
BLUE, ORANGE, GREY, TEXT = "#257de0", "#f47230", "#9c9c9c", "#191919"


def load() -> pd.DataFrame:
    """Indlæser data og laver de afledte kolonner."""
    # Læs CSV; registreringsdatoen som dato
    df = pd.read_csv(DATA_FILE, parse_dates=["registered_at"], keep_default_na=False, na_values=[""])
    # Ukendt land får sin egen kategori
    df["origin_country"] = df["origin_country"].fillna(UNKNOWN_COUNTRY)
    # Afledt feature: ingen stykliste
    df["stykliste_mangler"] = (df["bom_line_count"] == 0).astype(int)
    # Sortér efter tid
    return df.sort_values("registered_at").reset_index(drop=True)


def make_pipeline() -> Pipeline:
    """Forbehandling + logistisk regression."""
    # Tal: udfyld manglende med median og standardisér
    numeric = Pipeline([("imputer", SimpleImputer(strategy="median")), ("scaler", StandardScaler())])
    # Land: én 0/1-kolonne pr. land; ukendte lande i fremtiden ignoreres
    categorical = OneHotEncoder(handle_unknown="ignore")
    # Saml forbehandlingen
    prep = ColumnTransformer([("num", numeric, NUMERIC), ("cat", categorical, CATEGORICAL)])
    # Modellen med standard-regularisering; max_iter så den altid konvergerer
    return Pipeline([("prep", prep), ("model", LogisticRegression(max_iter=1000))])


def budget_threshold(scores: np.ndarray) -> float:
    """Finder den grænse, hvor netop ALERT_BUDGET af produkterne ligger over.

    Modellen og den simple regel får samme alarmbudget, så de sammenlignes på lige vilkår:
    med lige mange alarmer - hvem rammer flest rigtige fejl?
    """
    # Fx 70 %-fraktilen, når budgettet er 30 %
    return float(np.quantile(scores, 1 - ALERT_BUDGET))


def metrics(y: np.ndarray, flagged: np.ndarray, scores: np.ndarray | None = None) -> dict:
    """Beregner evalueringsmål for et sæt alarmer."""
    # Forvekslingsmatricen: tn, fp, fn, tp
    tn, fp, fn, tp = confusion_matrix(y, flagged, labels=[0, 1]).ravel()
    # Resultater
    result = {
        # Andel rigtige alarmer
        "precision": precision_score(y, flagged, zero_division=0),
        # Andel fangede fejl
        "recall": recall_score(y, flagged, zero_division=0),
        # Balancen
        "f1": f1_score(y, flagged, zero_division=0),
        # Antal alarmer
        "alarmer": int(flagged.sum()),
        # Falske alarmer (alarmtræthed)
        "falske_alarmer": int(fp),
        # Oversete fejl
        "oversete_fejl": int(fn),
        # Rigtige alarmer
        "rigtige_alarmer": int(tp),
        # Rigtigt ingen alarm
        "rigtigt_ingen_alarm": int(tn),
    }
    # Rangeringsmål kræver en kontinuerlig score
    if scores is not None:
        # ROC-AUC
        result["roc_auc"] = roc_auc_score(y, scores)
        # Gennemsnitlig præcision
        result["avg_precision"] = average_precision_score(y, scores)
    # Returnér
    return result


def baseline_scores(df: pd.DataFrame, fallback: float) -> np.ndarray:
    """Den simple regel: leverandørens tidligere fejlrate (ukendt = gennemsnittet fra træningen)."""
    # Fejlraten, eller gennemsnittet hvis den er ukendt
    return df["supplier_fail_rate"].fillna(fallback).to_numpy()


def export(pipe: Pipeline, threshold: float, version: str) -> dict:
    """Trækker tallene ud af den trænede pipeline til et JSON-venligt format."""
    # Forbehandlingen
    prep = pipe.named_steps["prep"]
    # Den numeriske del
    num = prep.named_transformers_["num"]
    # Medianer
    medians = num.named_steps["imputer"].statistics_
    # Gennemsnit og standardafvigelser
    scaler = num.named_steps["scaler"]
    # Modellen
    model = pipe.named_steps["model"]
    # Alle koefficienter (først numeriske, derefter lande)
    coefs = model.coef_[0]
    # Landene i encoderens rækkefølge
    countries = prep.named_transformers_["cat"].categories_[0]
    # Saml i ordbog
    return {
        # Version (højst 20 tegn - kolonnen er varchar(20))
        "version": version,
        # Grænse for "høj risiko"
        "threshold": round(threshold, 6),
        # Intercept
        "intercept": float(model.intercept_[0]),
        # Numeriske features
        "numeric_features": [
            # Én ordbog pr. feature
            {"name": name, "median": float(medians[i]), "mean": float(scaler.mean_[i]),
             "scale": float(scaler.scale_[i]), "coef": float(coefs[i])}
            # For hver numerisk feature
            for i, name in enumerate(NUMERIC)
        ],
        # Landevægte
        "country_coefs": {str(c): float(coefs[len(NUMERIC) + i]) for i, c in enumerate(countries)},
        # Grænsen for ny leverandør (samme som i datagenereringen)
        "new_supplier_min_products": 5,
    }


def check_export(pipe: Pipeline, exported: dict, df: pd.DataFrame) -> float:
    """Kontrollerer at appens rene Python-beregning giver samme score som scikit-learn."""
    # Byg appens model ud fra den eksporterede ordbog
    app_model = RiskModel.from_dict(exported)
    # scikit-learns sandsynligheder
    expected = pipe.predict_proba(df)[:, 1]
    # Appens sandsynligheder, række for række
    actual = [
        # Én forudsigelse pr. produkt
        app_model.predict(RiskFeatures(
            # Fejlrate (NaN -> None)
            supplier_fail_rate=None if pd.isna(r.supplier_fail_rate) else r.supplier_fail_rate,
            # Svartid (NaN -> None)
            supplier_avg_response_days=None if pd.isna(r.supplier_avg_response_days) else r.supplier_avg_response_days,
            # Ny leverandør
            supplier_is_new=bool(r.supplier_is_new),
            # Styklistelinjer
            bom_line_count=int(r.bom_line_count),
            # Dage til deadline
            days_to_deadline=float(r.days_to_deadline),
            # Land (UKENDT -> None)
            origin_country=None if r.origin_country == UNKNOWN_COUNTRY else r.origin_country,
        ))
        # For hver række
        for r in df.itertuples()
    ]
    # Største afvigelse
    return float(np.max(np.abs(np.array(actual) - expected)))


def plot_pr(y, model_scores, base_scores, model_point, base_point) -> None:
    """Precision-recall-kurve for model og simpel regel på testdata."""
    # Figur og akse
    fig, ax = plt.subplots(figsize=(7, 4.5), dpi=150)
    # Kurve for model og regel
    for scores, color, label, point in [(model_scores, BLUE, "Logistisk regression", model_point),
                                        (base_scores, ORANGE, "Simpel regel (fejlrate)", base_point)]:
        # Punkter på kurven
        p, r, _ = precision_recall_curve(y, scores)
        # Kurven
        ax.plot(r, p, color=color, linewidth=2, label=label)
        # Den valgte grænse som markør med hvid ring
        ax.scatter([point["recall"]], [point["precision"]], color=color, s=60, zorder=3,
                   edgecolor="white", linewidth=2)
    # Andelen af fejl = præcision ved at markere alt
    ax.axhline(y.mean(), color=GREY, linewidth=1, linestyle="--")
    # Etiket på den stiplede linje
    ax.text(0.01, y.mean() + 0.015, "Markér alt", color=TEXT, fontsize=9)
    # Akser
    ax.set_xlabel("Recall (andel fejl der fanges)", color=TEXT)
    # Y-akse
    ax.set_ylabel("Precision (andel rigtige alarmer)", color=TEXT)
    # Titel
    ax.set_title("Testperiode: model mod simpel regel (prikken = valgt grænse)", color=TEXT, fontsize=11)
    # Akseområder
    ax.set_xlim(0, 1)
    # Y fra 0 til 1
    ax.set_ylim(0, 1.02)
    # Diskret gitter
    ax.grid(color="#e5e5e5", linewidth=0.8)
    # Fjern top- og højrekant
    for side in ("top", "right"):
        # Skjul kanten
        ax.spines[side].set_visible(False)
    # Forklaring
    ax.legend(frameon=False)
    # Stram layout
    fig.tight_layout()
    # Gem
    fig.savefig(OUTPUT_DIR / "precision_recall.png")
    # Luk figuren
    plt.close(fig)


def plot_coefficients(exported: dict) -> None:
    """Søjlediagram over modellens vægte (log-odds pr. standardafvigelse / pr. land)."""
    # Numeriske vægte
    items = [(f["name"], f["coef"]) for f in exported["numeric_features"]]
    # Landevægte
    items += [(f"land = {c}", v) for c, v in exported["country_coefs"].items()]
    # Sortér efter størrelse
    items.sort(key=lambda kv: kv[1])
    # Figur
    fig, ax = plt.subplots(figsize=(7, 5), dpi=150)
    # Orange = øger risikoen, blå = sænker den
    colors = [ORANGE if v > 0 else BLUE for _, v in items]
    # Vandrette søjler
    ax.barh([k for k, _ in items], [v for _, v in items], color=colors, height=0.6)
    # Nul-linje
    ax.axvline(0, color=GREY, linewidth=1)
    # X-akse
    ax.set_xlabel("Vægt i log-odds (orange øger risikoen, blå sænker den)", color=TEXT)
    # Titel
    ax.set_title("Hvad driver risikoscoren?", color=TEXT, fontsize=11)
    # Diskret gitter på x
    ax.grid(axis="x", color="#e5e5e5", linewidth=0.8)
    # Fjern kanter
    for side in ("top", "right"):
        # Skjul kanten
        ax.spines[side].set_visible(False)
    # Stram layout
    fig.tight_layout()
    # Gem
    fig.savefig(OUTPUT_DIR / "koefficienter.png")
    # Luk
    plt.close(fig)


def pct(x: float) -> str:
    """Formaterer et tal som procent med én decimal."""
    # Fx 0.553 -> "55.3 %"
    return f"{x * 100:.1f} %"


def main() -> None:
    """Hele forløbet: træn, evaluér, rapportér og eksportér."""
    # Data
    df = load()
    # Opdel efter tid
    train = df[df["registered_at"] < TEST_START]
    # Testdata er de nyeste
    test = df[df["registered_at"] >= TEST_START]
    # Skæringspunkt for validering i træningsperioden
    cut = int(len(train) * (1 - VALIDATION_SHARE))
    # Første 80 % til at fitte under valg af grænse
    fit_part, val_part = train.iloc[:cut], train.iloc[cut:]
    # Facit for testdata
    y_test = test[TARGET].to_numpy()

    # --- Vælg grænser på valideringsdata ---
    # Model trænet på de første 80 %
    pipe = make_pipeline().fit(fit_part, fit_part[TARGET])
    # Grænse for modellen
    model_threshold = budget_threshold(pipe.predict_proba(val_part)[:, 1])
    # Gennemsnitlig fejlrate i fit-delen (bruges for ukendt fejlrate i reglen)
    fallback = float(fit_part[TARGET].mean())
    # Grænse for den simple regel
    base_threshold = budget_threshold(baseline_scores(val_part, fallback))

    # --- Endelig model på hele træningsperioden ---
    # Træn igen på alle træningsdata
    pipe = make_pipeline().fit(train, train[TARGET])
    # Fallback for reglen fra hele træningsperioden
    fallback = float(train[TARGET].mean())
    # Scorer på testdata
    model_scores = pipe.predict_proba(test)[:, 1]
    # Regelens scorer på testdata
    base_scores = baseline_scores(test, fallback)
    # Mål for modellen
    m = metrics(y_test, model_scores >= model_threshold, model_scores)
    # Mål for reglen
    b = metrics(y_test, base_scores >= base_threshold, base_scores)
    # Mål for "markér alt"
    a = metrics(y_test, np.ones_like(y_test))

    # --- Bias: nye mod etablerede leverandører ---
    bias_rows = []
    # For hver gruppe
    for label, mask in [("Nye leverandører", test["supplier_is_new"] == 1),
                        ("Etablerede leverandører", test["supplier_is_new"] == 0)]:
        # Facit i gruppen
        yg = y_test[mask.to_numpy()]
        # Modellens alarmer i gruppen
        mg = metrics(yg, (model_scores >= model_threshold)[mask.to_numpy()])
        # Regelens alarmer i gruppen
        bg = metrics(yg, (base_scores >= base_threshold)[mask.to_numpy()])
        # Gem rækken
        bias_rows.append((label, len(yg), yg.mean(), mg, bg))

    # --- Kalibrering: passer scoren med virkeligheden? ---
    # Del testdata i 5 lige store grupper efter score
    bins = pd.qcut(model_scores, 5, labels=False, duplicates="drop")
    # Gennemsnitlig score og faktisk fejlandel pr. gruppe
    calib = pd.DataFrame({"bin": bins, "score": model_scores, "y": y_test}).groupby("bin").agg(
        # Gennemsnitlig forudsagt sandsynlighed
        forudsagt=("score", "mean"),
        # Faktisk andel med fejl
        faktisk=("y", "mean"),
        # Antal produkter
        antal=("y", "size"),
    )

    # --- Eksport ---
    # Version med dags dato, fx "logreg-2026-12-16" (17 tegn)
    version = f"logreg-{date.today().isoformat()}"
    # Træk tallene ud
    exported = export(pipe, model_threshold, version)
    # Kontrollér at appen regner det samme
    max_diff = check_export(pipe, exported, test)
    # Stop hvis eksporten ikke stemmer
    assert max_diff < 1e-9, f"Appens beregning afviger fra scikit-learn med {max_diff}"
    # Skriv modelfilen
    MODEL_FILE.write_text(json.dumps(exported, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # --- Figurer og rapport ---
    # Sørg for output-mappen
    OUTPUT_DIR.mkdir(exist_ok=True)
    # Precision-recall-figur
    plot_pr(y_test, model_scores, base_scores, m, b)
    # Koefficient-figur
    plot_coefficients(exported)
    # Odds-ratioer pr. standardafvigelse (lettere at forklare end log-odds)
    odds = [(f["name"], np.exp(f["coef"])) for f in exported["numeric_features"]]
    # Rapporten som linjer
    lines = [
        # Overskrift
        f"# Risikomodel - evaluering ({version})",
        # Tom linje
        "",
        # Data
        f"- Data: {len(df)} syntetiske produkter ({df['registered_at'].min():%Y-%m-%d} til {df['registered_at'].max():%Y-%m-%d}), "
        f"{pct(df[TARGET].mean())} fik mindst én valideringsfejl.",
        # Opdeling
        f"- Træning: {len(train)} produkter før {TEST_START} (heraf de nyeste {len(val_part)} til at vælge grænseværdi). "
        f"Test: {len(test)} produkter fra {TEST_START} (nyere end træningsdata).",
        # Grænser
        f"- Valgt grænse: model {model_threshold:.3f}, simpel regel fejlrate >= {base_threshold:.3f} (begge valgt på valideringsdata, så højst {pct(ALERT_BUDGET)} af produkterne markeres - alarmbudget mod alarmtræthed).",
        # Kontrol
        f"- Eksport kontrolleret: appens Python-beregning afviger højst {max_diff:.1e} fra scikit-learn.",
        # Tom linje
        "",
        # Afsnit
        "## Testresultat",
        # Tom linje
        "",
        # Tabelhoved
        "| | Precision | Recall | F1 | ROC-AUC | Alarmer | Falske alarmer | Oversete fejl |",
        # Skillelinje
        "|---|---|---|---|---|---|---|---|",
        # Modellen
        f"| Logistisk regression | {pct(m['precision'])} | {pct(m['recall'])} | {pct(m['f1'])} | {m['roc_auc']:.3f} | {m['alarmer']} | {m['falske_alarmer']} | {m['oversete_fejl']} |",
        # Reglen
        f"| Simpel regel (tidligere fejlrate) | {pct(b['precision'])} | {pct(b['recall'])} | {pct(b['f1'])} | {b['roc_auc']:.3f} | {b['alarmer']} | {b['falske_alarmer']} | {b['oversete_fejl']} |",
        # Markér alt
        f"| Markér alt | {pct(a['precision'])} | {pct(a['recall'])} | {pct(a['f1'])} | - | {a['alarmer']} | {a['falske_alarmer']} | {a['oversete_fejl']} |",
        # Tom linje
        "",
        # Konklusion
        f"Med samme alarmbudget {'slår' if m['f1'] > b['f1'] else 'slår IKKE'} modellen den simple regel: "
        f"precision {pct(m['precision'])} mod {pct(b['precision'])}, recall {pct(m['recall'])} mod {pct(b['recall'])}, "
        f"ROC-AUC {m['roc_auc']:.3f} mod {b['roc_auc']:.3f}. \"Markér alt\" fanger alle fejl, men "
        f"{a['falske_alarmer']} af {a['alarmer']} alarmer ville være falske (alarmtræthed).",
        # Tom linje
        "",
        # Afsnit
        "## Bias: nye mod etablerede leverandører (testperiode)",
        # Tom linje
        "",
        # Tabelhoved
        "| Gruppe | Produkter | Faktisk fejlandel | Model: recall | Model: precision | Regel: recall | Regel: precision |",
        # Skillelinje
        "|---|---|---|---|---|---|---|",
    ]
    # En række pr. gruppe
    for label, n, rate, mg, bg in bias_rows:
        # Tilføj rækken
        lines.append(f"| {label} | {n} | {pct(rate)} | {pct(mg['recall'])} | {pct(mg['precision'])} | {pct(bg['recall'])} | {pct(bg['precision'])} |")
    # Forklaring
    lines += [
        # Tom linje
        "",
        # Tekst om hvordan nye leverandører behandles
        "Nye leverandører har ingen pålidelig fejlrate, så både model og regel giver dem en gennemsnitlig "
        "leverandørrisiko: de straffes ikke for at være nye. Modellen kan stadig markere dem på produktets egne "
        "data (manglende stykliste, ukendt land, kort deadline). "
        # Resultatet for gruppen i denne kørsel
        f"I testperioden var der kun {bias_rows[0][1]} produkter fra nye leverandører, og modellen markerede "
        f"{bias_rows[0][3]['alarmer']} af dem - tallet er for lille til sikre konklusioner. "
        # Anbefaling
        "Anbefaling: koordinatoren bør selv kigge på de første produkter fra en ny leverandør, i stedet for at stole "
        "på en lav score.",
        # Tom linje
        "",
        # Afsnit
        "## Kalibrering (testperiode, 5 grupper efter score)",
        # Tom linje
        "",
        # Tabelhoved
        "| Gruppe | Gns. forudsagt | Faktisk fejlandel | Produkter |",
        # Skillelinje
        "|---|---|---|---|",
    ]
    # En række pr. gruppe
    for i, row in calib.iterrows():
        # Tilføj rækken
        lines.append(f"| {int(i) + 1} | {pct(row.forudsagt)} | {pct(row.faktisk)} | {int(row.antal)} |")
    # Koefficienter
    lines += [
        # Tom linje
        "",
        # Afsnit
        "## Forklaring af modellen (odds-ratio pr. standardafvigelse)",
        # Tom linje
        "",
        # Tabelhoved
        "| Feature | Odds-ratio | Betydning |",
        # Skillelinje
        "|---|---|---|",
    ]
    # En række pr. feature
    for name, ratio in odds:
        # Tilføj rækken
        lines.append(f"| {name} | {ratio:.2f} | {'øger' if ratio > 1 else 'sænker'} risikoen |")
    # Afslutning
    lines += [
        # Tom linje
        "",
        # Note om svartid
        "Bemærk: PIM registrerer endnu ikke, hvornår leverandører svarer, så i appen er svartiden altid ukendt og "
        "udfyldes med medianen. Den bidrager derfor ikke til scoren i drift, før svartider registreres.",
        # Tom linje
        "",
        # Figurer
        "Figurer: `precision_recall.png`, `koefficienter.png`.",
    ]
    # Skriv rapporten
    (OUTPUT_DIR / "rapport.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Kort opsummering i terminalen
    print("\n".join(lines[:26]))
    # Hvor modellen ligger
    print(f"\nModel gemt i {MODEL_FILE.relative_to(ROOT)}")


# Kør main() når filen startes direkte
if __name__ == "__main__":
    # Start
    main()
