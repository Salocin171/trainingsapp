"""Anmelden, Abmelden, Zugangsschlüssel für Claude und Kalender-Abo – nur in der Online-Version eingebunden (main.py)."""
from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse

from .. import accounts, calendar_feed, config
from ..schemas import LoginIn, NewPasswordIn

COOKIE = "__Host-session"  # __Host-: Browser nehmen das Cookie nur über HTTPS und nur für genau diesen Host an

router = APIRouter()


def _start_session(response: Response, session: str) -> dict:
    response.set_cookie(COOKIE, session, max_age=accounts.SESSION_SECONDS, httponly=True, secure=True, samesite="lax")
    return {"ok": True}


@router.get("/login")
def login_page():
    return FileResponse(config.STATIC_DIR / "login.html")


@router.post("/api/login")
def login(body: LoginIn, response: Response):
    return _start_session(response, accounts.login(body.name, body.password))


@router.post("/api/password")
def set_password(body: NewPasswordIn, response: Response):
    """Passwort über den Einmal-Link setzen und gleich anmelden."""
    return _start_session(response, accounts.set_password(body.token, body.password))


@router.post("/api/logout")
def logout(request: Request, response: Response):
    accounts.logout(request.cookies[COOKIE])
    response.delete_cookie(COOKIE, httponly=True, secure=True, samesite="lax")
    return {"ok": True}


# --- Zugangsschlüssel für Claude (Einstellungen → Claude) ---

@router.get("/api/key")
def key_info(request: Request):
    return {"created": accounts.key_created(request.state.user), "url": f"https://{config.ONLINE_HOST}/mcp"}


@router.post("/api/key")
def create_key(request: Request):
    """Neuer Schlüssel, nur in dieser Antwort lesbar. Ersetzt den bisherigen."""
    key = accounts.create_key(request.state.user)
    return {**key_info(request), "key": key}


@router.delete("/api/key")
def delete_key(request: Request):
    accounts.delete_key(request.state.user)
    return key_info(request)


# --- Kalender-Abo (Einstellungen → Uhr & Geräte) ---

@router.get("/api/calendar-link")
def calendar_link(request: Request):
    return {"created": accounts.key_created(request.state.user, "feeds")}


@router.post("/api/calendar-link")
def create_calendar_link(request: Request):
    """Neuer Link, nur in dieser Antwort lesbar. Ersetzt den bisherigen."""
    token = accounts.create_key(request.state.user, "feeds")
    return {**calendar_link(request), "url": f"https://{config.ONLINE_HOST}/calendar/{token}.ics"}


@router.delete("/api/calendar-link")
def delete_calendar_link(request: Request):
    accounts.delete_key(request.state.user, "feeds")
    return calendar_link(request)


@router.get("/calendar/{token}.ics")
def calendar_ics(token: str):
    """Den Nutzer zum Token hat main.require_login schon geprüft (Kalender-Programme können sich nicht anmelden)."""
    return Response(calendar_feed.ics(), media_type="text/calendar; charset=utf-8")
