"""Genererer syntetisk produkthistorik til træning af risikomodellen.

Der findes ingen rigtige historiske data fra virksomheden, så dette script laver realistiske, men
opdigtede data. Hver række er ét produkt, der er registreret i PIM, og kolonnen
"had_validation_error" fortæller, om produktet fik mindst én valideringsfejl.

Vigtigt: leverandørens historik (fejlrate, svartid, antal tidligere produkter) beregnes KUN ud fra
produkter og svar, der lå FØR det enkelte produkt blev registreret. Ellers ville modellen kunne
"se ind i fremtiden" (data leakage), og resultaterne ville se bedre ud, end de er.

Kør fra projektmappen:  ml/.venv/bin/python ml/generate_data.py
"""

# csv skriver datafilerne
import csv
# math giver exp() til den logistiske funktion
import math
# random laver tilfældige tal; med et fast frø (seed) bliver data ens hver gang
import random
# dataclass giver en simpel klasse til leverandører
from dataclasses import dataclass
# date og timedelta bruges til registreringsdatoer
from datetime import date, timedelta
# Path finder mappen data/ uafhængigt af styresystem
from pathlib import Path
# uuid laver unikke produkt-id'er
import uuid

# Fast frø, så de samme data kommer ud hver gang scriptet køres
SEED = 42
# Mappen hvor data gemmes
DATA_DIR = Path(__file__).resolve().parent / "data"
# Første registreringsdato i historikken
START = date(2024, 1, 1)
# Sidste registreringsdato i historikken
END = date(2026, 11, 30)
# Under så mange tidligere produkter regnes en leverandør som "ny" (samme grænse som i PIM)
NEW_SUPPLIER_MIN_PRODUCTS = 5
# Lande der kan optræde som oprindelsesland, når det ikke er leverandørens eget land
OTHER_COUNTRIES = ["CN", "VN", "IN", "BD", "TR", "PT", "PL", "TH"]
# Ekstra risiko pr. oprindelsesland (fx længere dokumentationskæder); 0 = neutral
COUNTRY_EFFECT = {"BD": 0.35, "IN": 0.25, "VN": 0.10, "CN": 0.0, "TH": 0.05, "TR": -0.15, "PT": -0.25, "PL": -0.30}


@dataclass
class Supplier:
    """En leverandør med sine (skjulte) sande egenskaber."""

    # Leverandørkode som i PIM, fx SUP-DHAKA-01
    code: str
    # Navn
    name: str
    # Leverandørens land
    country: str
    # Sand grundsandsynlighed for at et produkt fejler (kendes ikke af modellen)
    base_fail_prob: float
    # Sand gennemsnitlig svartid i dage (kendes ikke af modellen)
    mean_response_days: float
    # Første dato leverandøren leverer produkter
    first_date: date
    # Hvor mange produkter leverandøren typisk leverer i forhold til de andre
    volume_weight: float


# Etablerede leverandører (de samme som i dashboard-prototypen, Bilag F)
ESTABLISHED = [
    # kode, navn, land, fejlsandsynlighed, svartid, volumen
    ("SUP-DHAKA-01", "Dhaka Jute & Co", "BD", 0.60, 12.9, 1.0),
    ("SUP-SAIGON-01", "Saigon Textiles", "VN", 0.45, 9.4, 1.1),
    ("SUP-NINGBO-02", "Ningbo Kids Toys", "CN", 0.38, 8.8, 1.3),
    ("SUP-MUMBAI-01", "Mumbai Brass & Gifts", "IN", 0.40, 10.8, 1.0),
    ("SUP-PORTO-01", "Porto Ceramics", "PT", 0.38, 2.5, 0.9),
    ("SUP-YIWU-01", "Yiwu Party Goods", "CN", 0.35, 6.7, 1.5),
    ("SUP-SHENZHEN-07", "Shenzhen Bright Lights", "CN", 0.33, 14.0, 1.4),
    ("SUP-NINGBO-01", "Ningbo Home & Deco", "CN", 0.24, 5.4, 1.2),
    ("SUP-HANOI-01", "Hanoi Bamboo Works", "VN", 0.27, 6.1, 0.8),
    ("SUP-XIAMEN-01", "Xiamen Paper Crafts", "CN", 0.16, 3.6, 1.0),
    ("SUP-ISTANBUL-01", "Bosphorus Cotton", "TR", 0.14, 2.9, 0.8),
    ("SUP-POZNAN-01", "Poznan Candle Factory", "PL", 0.06, 1.1, 0.7),
]
# Nye leverandører, der først dukker op sent i perioden (så testperioden også har nye leverandører)
NEWCOMERS = [
    # kode, navn, land, fejlsandsynlighed, svartid, startdato, volumen
    ("SUP-DHAKA-02", "Bengal Basket Makers", "BD", 0.55, 11.0, date(2026, 3, 1), 0.6),
    ("SUP-JAIPUR-01", "Jaipur Prints", "IN", 0.35, 8.0, date(2026, 5, 1), 0.6),
    ("SUP-BANGKOK-01", "Bangkok Gift House", "TH", 0.20, 4.0, date(2026, 6, 15), 0.6),
    ("SUP-HCMC-01", "Mekong Home Goods", "VN", 0.42, 7.5, date(2026, 8, 1), 0.7),
    ("SUP-GUANGZHOU-01", "Pearl River Plastics", "CN", 0.12, 3.0, date(2026, 9, 1), 0.7),
]


def logit(p: float) -> float:
    """Sandsynlighed -> log-odds."""
    # log(p / (1 - p))
    return math.log(p / (1 - p))


def sigmoid(x: float) -> float:
    """Log-odds -> sandsynlighed mellem 0 og 1."""
    # 1 / (1 + e^-x)
    return 1 / (1 + math.exp(-x))


def season_weight(day: date) -> float:
    """Flere registreringer i august-november (Halloween og jul) end resten af året."""
    # August til november er højsæson
    return 2.2 if day.month in (8, 9, 10, 11) else 1.0


def build_suppliers() -> list[Supplier]:
    """Samler alle leverandører i én liste."""
    # Etablerede leverandører er med fra start
    suppliers = [Supplier(c, n, land, p, svar, START, vol) for c, n, land, p, svar, vol in ESTABLISHED]
    # Nye leverandører starter på deres egen dato
    suppliers += [Supplier(c, n, land, p, svar, start, vol) for c, n, land, p, svar, start, vol in NEWCOMERS]
    # Returnér listen
    return suppliers


def generate(rng: random.Random) -> tuple[list[dict], list[Supplier]]:
    """Laver produkterne i tidsrækkefølge og beregner leverandørhistorikken undervejs."""
    # Alle leverandører
    suppliers = build_suppliers()
    # Historik pr. leverandør: [(registreringsdato, fejlede)] og [(svardato, svartid)]
    product_history: dict[str, list[tuple[date, bool]]] = {s.code: [] for s in suppliers}
    # Leverandørens svar på anmodninger, med datoen svaret kom
    response_history: dict[str, list[tuple[date, float]]] = {s.code: [] for s in suppliers}
    # Rækkerne der skrives til CSV
    rows: list[dict] = []
    # Næste SKU-nummer
    next_sku = 2000000
    # Gå dag for dag gennem perioden
    day = START
    # Til og med sidste dag
    while day <= END:
        # Gennemsnitligt antal nye produkter i dag (kun hverdage)
        expected = 2.6 * season_weight(day) if day.weekday() < 5 else 0.0
        # Antallet for i dag (Poisson-lignende ved hjælp af små tilfældige trin)
        count = sum(1 for _ in range(int(expected * 2) + 1) if rng.random() < expected / (int(expected * 2) + 1))
        # Leverandører der er aktive i dag
        active = [s for s in suppliers if s.first_date <= day]
        # Lav dagens produkter
        for _ in range(count):
            # Vælg leverandør efter volumen
            supplier = rng.choices(active, weights=[s.volume_weight for s in active])[0]
            # --- Leverandørens historik FØR dette produkt ---
            # Tidligere produkter
            earlier = product_history[supplier.code]
            # Antal tidligere produkter
            prior_count = len(earlier)
            # Ny leverandør, hvis der er for få tidligere produkter til en pålidelig fejlrate
            is_new = prior_count < NEW_SUPPLIER_MIN_PRODUCTS
            # Fejlrate blandt tidligere produkter (ukendt for nye leverandører)
            fail_rate = None if is_new else sum(failed for _, failed in earlier) / prior_count
            # Svar, der er kommet frem før i dag
            answered = [days for answered_on, days in response_history[supplier.code] if answered_on < day]
            # Gennemsnitlig svartid (ukendt hvis leverandøren aldrig har svaret endnu)
            avg_response = sum(answered) / len(answered) if answered else None
            # --- Produktets egne egenskaber ved registrering ---
            # Oprindelsesland: oftest leverandørens land, nogle gange et andet, og nogle gange endnu ukendt
            roll = rng.random()
            # 8 % mangler land ved registrering
            country = None if roll < 0.08 else (supplier.country if roll < 0.85 else rng.choice(OTHER_COUNTRIES))
            # Stykliste: 15 % har ingen linjer endnu, ellers 1-8 linjer
            bom_lines = 0 if rng.random() < 0.15 else min(8, 1 + int(rng.expovariate(1 / 2.2)))
            # Redigeringsdeadline: normalt 30 dage, kortere i travle kampagner, nogle gange længere
            if day.month in (8, 9, 10, 11) and rng.random() < 0.35:
                # Kampagnepres: 5-20 dage
                days_to_deadline = rng.randint(5, 20)
            # Nogle produkter får ekstra tid
            elif rng.random() < 0.12:
                # 45-60 dage
                days_to_deadline = rng.randint(45, 60)
            # Standard
            else:
                # 30 dage (standarden i PIM)
                days_to_deadline = 30
            # --- Den sande sandsynlighed for en valideringsfejl (skjult for modellen) ---
            # Start i leverandørens grundniveau
            z = logit(supplier.base_fail_prob)
            # Mangler styklisten, fejler valideringen næsten altid
            z += 1.6 if bom_lines == 0 else 0.10 * (bom_lines - 3)
            # Ukendt land øger risikoen, ellers landets egen effekt
            z += 0.7 if country is None else COUNTRY_EFFECT.get(country, 0.0)
            # Kort deadline øger risikoen
            z += 0.9 if days_to_deadline < 14 else (0.35 if days_to_deadline < 21 else 0.0)
            # Lidt tilfældig variation, som ingen feature kan forklare
            z += rng.gauss(0, 0.6)
            # Træk udfaldet
            failed = rng.random() < sigmoid(z)
            # Fejlede produktet, sendes en anmodning, og leverandøren svarer efter et antal dage
            if failed:
                # Svartid omkring leverandørens gennemsnit (aldrig under en halv dag)
                response_days = max(0.5, rng.gauss(supplier.mean_response_days, supplier.mean_response_days * 0.35))
                # Gem svaret med den dato, det kommer
                response_history[supplier.code].append((day + timedelta(days=round(response_days)), round(response_days, 1)))
            # Gem udfaldet i leverandørens historik (bruges af de næste produkter)
            product_history[supplier.code].append((day, failed))
            # Gem rækken
            rows.append({
                # Unikt id
                "product_id": str(uuid.UUID(int=rng.getrandbits(128))),
                # SKU (7 cifre)
                "sku": str(next_sku),
                # Leverandørkode
                "supplier_code": supplier.code,
                # Leverandørnavn
                "supplier_name": supplier.name,
                # Registreringsdato
                "registered_at": day.isoformat(),
                # Oprindelsesland (tom = ukendt)
                "origin_country": country or "",
                # Antal styklistelinjer ved registrering
                "bom_line_count": bom_lines,
                # Dage til redigeringsdeadline ved registrering
                "days_to_deadline": days_to_deadline,
                # Leverandørens antal tidligere produkter
                "supplier_prior_products": prior_count,
                # Leverandørens fejlrate indtil nu (tom = ukendt)
                "supplier_fail_rate": "" if fail_rate is None else round(fail_rate, 4),
                # Leverandørens gennemsnitlige svartid indtil nu (tom = ukendt)
                "supplier_avg_response_days": "" if avg_response is None else round(avg_response, 2),
                # 1 hvis leverandøren er ny
                "supplier_is_new": int(is_new),
                # Facit: 1 hvis produktet fik mindst én valideringsfejl
                "had_validation_error": int(failed),
            })
            # Næste SKU
            next_sku += 1
        # Næste dag
        day += timedelta(days=1)
    # Returnér produkter og leverandører
    return rows, suppliers


def write_csv(path: Path, rows: list[dict]) -> None:
    """Skriver rækker til en CSV-fil (komma-separeret, UTF-8)."""
    # Åbn filen
    with path.open("w", newline="", encoding="utf-8") as f:
        # Kolonnerne tages fra første række
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        # Overskrifter
        writer.writeheader()
        # Alle rækker
        writer.writerows(rows)


def main() -> None:
    """Genererer data og gemmer dem i ml/data/."""
    # Tilfældighedsgenerator med fast frø
    rng = random.Random(SEED)
    # Lav data
    rows, suppliers = generate(rng)
    # Sørg for at mappen findes
    DATA_DIR.mkdir(exist_ok=True)
    # Produkterne
    write_csv(DATA_DIR / "produkthistorik.csv", rows)
    # Leverandørernes skjulte sande værdier (kun til forklaring - bruges IKKE til træning)
    write_csv(DATA_DIR / "leverandoerer_sande_vaerdier.csv", [
        # Én række pr. leverandør
        {"supplier_code": s.code, "supplier_name": s.name, "country": s.country,
         "true_base_fail_prob": s.base_fail_prob, "true_mean_response_days": s.mean_response_days,
         "first_date": s.first_date.isoformat()}
        # For hver leverandør
        for s in suppliers
    ])
    # Andel produkter med fejl
    error_rate = sum(r["had_validation_error"] for r in rows) / len(rows)
    # Opsummering
    print(f"{len(rows)} produkter fra {rows[0]['registered_at']} til {rows[-1]['registered_at']}, "
          f"{error_rate:.1%} fik mindst én valideringsfejl. Gemt i {DATA_DIR}")


# Kør main() når filen startes direkte
if __name__ == "__main__":
    # Start
    main()
