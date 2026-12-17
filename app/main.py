"""Indgangen til applikationen (modulær monolit - ét program, flere moduler).

Start lokalt med:  uvicorn app.main:app --reload
Åbn derefter:      http://localhost:8000/docs
"""

# logging bruges til at skrive log-beskeder
import logging
# asynccontextmanager bruges til at definere hvad der sker ved opstart/nedlukning
from contextlib import asynccontextmanager

# Path bruges til at finde mappen med hjemmesidens filer
from pathlib import Path

# FastAPI og Request
from fastapi import FastAPI, HTTPException, Request
# JSONResponse bruges til fejlsvar; FileResponse sender en fil (forsiden)
from fastapi.responses import FileResponse, JSONResponse
# StaticFiles serverer hjemmesidens CSS- og JavaScript-filer
from fastapi.staticfiles import StaticFiles
# StaleDataError kastes når optimistisk låsning opdager en samtidig ændring
from sqlalchemy.orm.exc import StaleDataError

# Funktion der bygger hele applikationen
from app.bootstrap import build_container
# Fejltyper fra domænet
from app.pim.domain.errors import (
    DomainError,
    DuplicateSku,
    EditDeadlinePassed,
    ProductNotFound,
    ProductNotValidated,
)
# PIM's endpoints
from app.pim.api import router as pim_router

# Opsæt logging: tidspunkt, niveau, modul og besked
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Kører ved opstart (før yield) og nedlukning (efter yield)."""
    # Byg alle dele af løsningen og gem dem på app'en
    app.state.container = build_container()
    # Send events, der lå i outboxen fra sidst (fx hvis app'en gik ned) - outbox-mønsterets styrke
    app.state.container.relay.publish_pending()
    # Her kører applikationen
    yield
    # Luk databaseforbindelserne ved nedlukning
    app.state.container.engine.dispose()


# Opret FastAPI-applikationen
app = FastAPI(
    # Titel i dokumentationen
    title="Product Information Management",
    # Beskrivelse
    description="Registrér produktdata ét sted, validér automatisk og synkronisér til AX ERP og Product Tool.",
    # Version
    version="0.1.0",
    # Opstart/nedlukning
    lifespan=lifespan,
)
# Tilføj PIM's endpoints
app.include_router(pim_router)


@app.middleware("http")
async def no_stale_frontend(request: Request, call_next):
    """Browseren skal altid tjekke om hjemmesiden er ændret, så en ny version vises med det samme."""
    # Lad FastAPI lave svaret
    response = await call_next(request)
    # Gælder kun forsiden og dens filer (CSS og JavaScript)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        # no-cache: browseren må gemme filen, men skal spørge serveren om den er ændret, før den bruges
        response.headers["Cache-Control"] = "no-cache"
    # Returnér svaret
    return response

# Mappen med hjemmesiden (index.html, style.css, app.js)
STATIC_DIR = Path(__file__).parent / "static"
# Gør filerne tilgængelige under /static/..., fx /static/app.js
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
def frontpage() -> FileResponse:
    """Forsiden: den simple hjemmeside for produktkoordinatorer."""
    # Send index.html til browseren
    return FileResponse(STATIC_DIR / "index.html")

# Hvilken HTTP-statuskode hver domænefejl skal give
ERROR_STATUS = {
    # 404 Not Found
    ProductNotFound: 404,
    # 409 Conflict
    DuplicateSku: 409,
    # 403 Forbidden
    EditDeadlinePassed: 403,
    # 409 Conflict
    ProductNotValidated: 409,
}


@app.exception_handler(DomainError)
async def handle_domain_error(request: Request, error: DomainError) -> JSONResponse:
    """Oversætter forretningsfejl til pæne HTTP-svar."""
    # Find statuskoden; ukendte domænefejl giver 422 (ugyldige data)
    status = ERROR_STATUS.get(type(error), 422)
    # Returnér fejlen som JSON med fejltype og besked
    return JSONResponse(status_code=status, content={"error": type(error).__name__, "detail": str(error)})


@app.exception_handler(StaleDataError)
async def handle_stale_data(request: Request, error: StaleDataError) -> JSONResponse:
    """Optimistisk låsning: en anden har ændret produktet samtidig."""
    # 409 Conflict - klienten skal hente produktet igen og prøve på ny
    return JSONResponse(status_code=409, content={"error": "ConcurrentModification", "detail": "Produktet er ændret af en anden. Hent det igen."})


@app.get("/health", tags=["Drift"])
def health() -> dict:
    """Simpelt sundhedstjek - bruges af Docker og overvågning."""
    # Svar at alt er OK
    return {"status": "ok"}


@app.get("/dashboard", tags=["Drift"])
def dashboard(request: Request) -> dict:
    """Overblik over produkter, synkronisering, risiko og ventende events."""
    # Hent dashboard-tal
    return request.app.state.container.queries.dashboard()


@app.post("/outbox/relay", tags=["Drift"])
def run_relay(request: Request) -> dict:
    """Kører outbox-relay'en manuelt (normalt sker det automatisk)."""
    # Kør og returnér antal sendte events
    return {"published": request.app.state.container.relay.publish_pending()}


@app.post("/risk-assessments/rescore", tags=["Drift"])
def rescore_risk(request: Request) -> dict:
    """Beregner risikoscore for alle produkter igen (bruges når en ny modelversion er trænet)."""
    # Handleren for risikovurdering
    risk = request.app.state.container.risk
    # Uden model kan der ikke vurderes
    if not risk.enabled:
        # 503: tjenesten er ikke tilgængelig
        raise HTTPException(status_code=503, detail="Ingen risikomodel er indlæst")
    # Vurdér alle og returnér antal
    return {"assessed": risk.rescore_all()}


@app.get("/supplier-collaboration/requests", tags=["Leverandøranmodninger"])
def supplier_requests(request: Request) -> list[dict]:
    """Leverandøranmodninger: produkter der mangler information (udledt af valideringen)."""
    # Hent listen fra læse-forespørgslerne
    return request.app.state.container.queries.list_supplier_requests()


@app.get("/legacy/ax", tags=["Simulerede legacy-systemer"])
def legacy_ax(request: Request) -> dict:
    """Viser hvad der ligger i det simulerede AX (i AX's eget format)."""
    # Returnér varerne
    return request.app.state.container.ax.items


@app.get("/legacy/product-tool", tags=["Simulerede legacy-systemer"])
def legacy_product_tool(request: Request) -> dict:
    """Viser hvad der ligger i det simulerede Product Tool (i Product Tools eget format)."""
    # Returnér artiklerne
    return request.app.state.container.product_tool.articles
