"""Web-Server (FastAPI): App zusammenbauen. Start: ./Trainingsapp.command oder
    .venv/bin/uvicorn app.main:app --reload --port 8765

Die Endpunkte stehen in app/routes/ (ein Modul je Bereich), die Abläufe in app/services.py.
"""
import json
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.transport_security import TransportSecuritySettings

from . import accounts, config, mcp_server
from .routes import account, data, plan, races, system, training, workouts
from .services import ExternalError, ServiceError

# Nur dieser Computer. "testserver" ist der Name, unter dem die Tests anfragen (kein auflösbarer Internetname).
# Online-Version: nur unter ihrer öffentlichen Adresse.
HOSTS = [config.ONLINE_HOST] if config.ONLINE_HOST else ["127.0.0.1", "localhost", "testserver"]
MAX_UPLOAD = 50 * 1024 * 1024  # nur online: größere Dateien könnten den kleinen Server lahmlegen
PUBLIC_PATHS = ("/login", "/api/login", "/api/password")  # ohne Anmeldung, dazu /static
MCP_PATH = "/mcp"  # Online: Claude verbindet sich hier mit dem Zugangsschlüssel des Nutzers
FEED_PATH = "/calendar/"

if config.ONLINE_HOST:
    # Ohne Sitzungen (stateless): jede Anfrage bringt ihren Schlüssel mit und läuft nur mit den Daten dieses Nutzers.
    # Host und Herkunft prüft schon diese App.
    mcp_app = mcp_server.server.streamable_http_app(
        streamable_http_path=MCP_PATH, stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
    app = FastAPI(title="Trainingsapp", lifespan=lambda _: mcp_server.server.session_manager.run())
    app.router.routes.extend(mcp_app.routes)
else:
    app = FastAPI(title="Trainingsapp")


async def require_login(request: Request, call_next):
    """Online-Version: ohne Sitzung nur die Anmeldung, mit Sitzung genau der Datenordner dieses Nutzers."""
    if mcp_server.USER_DIR in request.scope:  # Werkzeug-Aufruf aus mcp_server._online_request, von außen nicht setzbar
        config.user_dir.set(request.scope[mcp_server.USER_DIR])
        return await call_next(request)
    if request.url.path == MCP_PATH:  # nur der Schlüssel zählt, kein Cookie; die Größe begrenzt das MCP-Paket
        scheme, _, key = request.headers.get("authorization", "").partition(" ")
        user = await run_in_threadpool(accounts.user_for_key, key.strip()) if scheme.lower() == "bearer" else None
        if user is None:
            return JSONResponse({"detail": "Zugangsschlüssel fehlt oder gilt nicht mehr"}, status_code=401,
                                headers={"WWW-Authenticate": "Bearer"})
        config.user_dir.set(accounts.user_folder(user))
        return await call_next(request)
    if request.url.path.startswith(FEED_PATH):  # Kalender-Abo: das Geheimnis steht im Link, weil Kalender nichts anderes können
        token = request.url.path.removeprefix(FEED_PATH).removesuffix(".ics")
        user = await run_in_threadpool(accounts.user_for_key, token, "feeds")
        if user is None or request.method != "GET":
            return JSONResponse({"detail": "Diesen Kalender gibt es nicht (mehr)"}, status_code=404)
        config.user_dir.set(accounts.user_folder(user))
        return await call_next(request)
    if "transfer-encoding" in request.headers or int(request.headers.get("content-length") or 0) > MAX_UPLOAD:
        return JSONResponse({"detail": "Datei zu groß (höchstens 50 MB)"}, status_code=413)
    path = request.url.path
    if path in PUBLIC_PATHS or path.startswith("/static/"):
        return await call_next(request)
    user = await run_in_threadpool(accounts.user_for, request.cookies.get(account.COOKIE))
    if user is None:
        if path.startswith("/api/"):
            return JSONResponse({"detail": "Bitte anmelden"}, status_code=401)
        return RedirectResponse("/login", status_code=303)
    request.state.user = user
    config.user_dir.set(accounts.user_folder(user))  # gilt nur für diese Anfrage (eigener Kontext)
    return await call_next(request)


# Zuerst eingebunden = läuft als letzte Prüfung, nach Host und Herkunft
if config.ONLINE_HOST:
    app.middleware("http")(require_login)
    app.include_router(account.router)
# Fremder Host-Name (DNS-Rebinding: eine Internetseite zeigt plötzlich auf 127.0.0.1) → 400, sonst könnte sie
# Einstellungen samt Zugangsdaten lesen
app.add_middleware(TrustedHostMiddleware, allowed_hosts=HOSTS)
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
    if config.ONLINE_HOST and request.url.path == MCP_PATH:  # braucht den Schlüssel, den keine fremde Seite kennt
        return await call_next(request)
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin and urlsplit(origin).hostname not in HOSTS:
        return JSONResponse({"detail": "Anfrage von einer fremden Seite abgelehnt"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def always_fresh_ui(request, call_next):
    """Oberfläche bei jedem Laden neu prüfen (ETag), damit der Browser nach Updates keine alten Skripte nutzt. Behalten darf er
    nur, was seinen Stand in der Adresse trägt (siehe index)."""
    response = await call_next(request)
    path = request.url.path
    if not path.startswith("/api/"):
        keep = path.startswith("/static/") and "v" in request.query_params and response.status_code < 400
        response.headers["Cache-Control"] = "max-age=31536000, immutable" if keep else "no-cache"
    return response


@app.get("/")
def index():
    """Startseite mit dem Stand jeder Skript- und Stildatei in der Adresse (?v=…): Der Browser behält sie, bis sie sich ändern,
    statt bei jedem Öffnen rund 50 Dateien nachzufragen. Für „import … from "./core.js"“ gibt es dieselben Adressen als importmap."""
    html = (config.STATIC_DIR / "index.html").read_text(encoding="utf-8")
    files = {f"/static/{p.relative_to(config.STATIC_DIR).as_posix()}": p.stat().st_mtime_ns
             for pattern in ("js/*.js", "vendor/*.js", "*.css") for p in config.STATIC_DIR.glob(pattern)}
    addresses = {path: f"{path}?v={version}" for path, version in files.items()}
    for path, address in addresses.items():
        html = html.replace(f'"{path}"', f'"{address}"')
    return HTMLResponse(html.replace("<head>", f'<head>\n  <script type="importmap">{json.dumps({"imports": addresses})}</script>', 1))
