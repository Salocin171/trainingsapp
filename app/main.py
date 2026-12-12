"""Web-Server (FastAPI): App zusammenbauen. Start: ./Trainingsapp.command oder
    .venv/bin/uvicorn app.main:app --reload --port 8765

Die Endpunkte stehen in app/routes/ (ein Modul je Bereich), die Abläufe in app/services.py.
"""
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import config
from .routes import data, plan, races, system, training, workouts
from .services import ExternalError, ServiceError

# Nur dieser Computer. "testserver" ist der Name, unter dem die Tests anfragen (kein auflösbarer Internetname).
LOCAL_HOSTS = ["127.0.0.1", "localhost", "testserver"]

app = FastAPI(title="Trainingsapp")
# Fremder Host-Name (DNS-Rebinding: eine Internetseite zeigt plötzlich auf 127.0.0.1) → 400, sonst könnte sie
# Einstellungen samt Zugangsdaten lesen
app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)
app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")
for module in (workouts, plan, training, races, system, data):
    app.include_router(module.router)


@app.exception_handler(ServiceError)
def _bad_request(_: Request, e: ServiceError):
    return JSONResponse({"detail": str(e)}, status_code=400)


@app.exception_handler(ExternalError)
def _bad_gateway(_: Request, e: ExternalError):
    return JSONResponse({"detail": str(e)}, status_code=502)


@app.middleware("http")
async def same_origin_only(request: Request, call_next):
    """Ändernde Anfragen nur von der App selbst. Browser schicken bei Anfragen anderer Seiten deren Origin mit –
    ohne diese Prüfung könnte jede geöffnete Webseite z. B. eine leere Sicherung einspielen."""
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin and urlsplit(origin).hostname not in LOCAL_HOSTS:
        return JSONResponse({"detail": "Anfrage von einer fremden Seite abgelehnt"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def always_fresh_ui(request, call_next):
    """Oberfläche bei jedem Laden neu prüfen (ETag), damit der Browser nach Updates keine alten Skripte nutzt."""
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/")
def index():
    return FileResponse(config.STATIC_DIR / "index.html")
