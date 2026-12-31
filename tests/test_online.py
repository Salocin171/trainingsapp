"""Online-Version: Anmeldung, strikt getrennte Daten je Nutzer, gesperrte Eingriffe in den Server."""
import hashlib
import importlib
import json
import re

import pytest
from fastapi.testclient import TestClient

from app import accounts, availability, config, db, main
from app.routes.account import COOKIE
from app.sync import TARGETS, garmin, intervals

HOST = "training.example.ts.net"
PASSWORD = "ein langes Passwort"
WORKOUT = {"date": "2026-11-03", "sport": "run", "name": "Geheimer Lauf", "steps": []}


@pytest.fixture
def online(tmp_path, monkeypatch):
    """App im Online-Modus neu zusammenbauen; liefert eine Funktion für frische Browser (Clients)."""
    scrypt = hashlib.scrypt
    with monkeypatch.context() as m:
        m.setattr(hashlib, "scrypt", lambda password, **k: scrypt(password, **{**k, "n": 2}))  # Tempo: echt 60 ms je Passwort
        m.setattr(config, "ONLINE_HOST", HOST)
        m.setattr(config, "DATA_DIR", tmp_path / "data")
        accounts._failures.clear()
        app = importlib.reload(main).app
        yield lambda: TestClient(app, base_url=f"https://{HOST}", follow_redirects=False)
    importlib.reload(main)


def join(online, name):
    client = online()
    assert client.post("/api/password", json={"token": accounts.create_link(name), "password": PASSWORD}).status_code == 200
    return client


def test_password_hash_works_with_its_real_cost():
    assert accounts._scrypt(PASSWORD, b"salz" * 4)  # die Fixture rechnet billiger, zu hohe Werte lehnt OpenSSL ab


def test_everything_needs_login(online):
    client = online()
    paths = [(method, re.sub(r"{[^}]+}", "1", path)) for path, methods in main.app.openapi()["paths"].items()
             for method in methods if path not in main.PUBLIC_PATHS]
    assert len(paths) > 40
    for method, path in paths:
        expected = 401 if path.startswith("/api/") else 404 if path.startswith(main.FEED_PATH) else 303
        assert client.request(method, path).status_code == expected, (method, path)
    for path in ("/", "/docs", "/openapi.json"):
        assert client.get(path).headers["location"] == "/login"
    client.cookies.set(COOKIE, "erfunden")
    assert client.get("/api/settings").status_code == 401
    assert client.get("/login").status_code == 200 and client.get("/static/styles.css").status_code == 200
    assert client.get("/login", headers={"host": "127.0.0.1"}).status_code == 400
    assert client.post("/api/login", json={}, headers={"origin": "https://evil.example"}).status_code == 403


def test_users_only_see_their_own_data(online, monkeypatch):
    anna, ben = join(online, "anna"), join(online, "ben")
    assert anna.get("/api/settings").json()["setup_done"] is False
    saved = anna.post("/api/workouts", json=WORKOUT).json()["workout"]
    anna.put("/api/settings", json={"ftp": 321, "intervals_api_key": "geheim", "intervals_athlete_id": "i1"})
    preview = anna.post("/api/plan/preview", json={
        "plan": json.loads((config.STATIC_DIR / "plan-example.json").read_text(encoding="utf-8")), "start": "2026-11-02"}).json()
    monkeypatch.setattr(config, "INTERVALS_API_KEY", "betreiber")
    monkeypatch.setattr(config, "INTERVALS_ATHLETE_ID", "i0")

    assert ben.get(f"/api/workouts/{saved['id']}").status_code == 404
    assert "Geheimer Lauf" not in ben.get("/api/calendar?start=2026-11-01&end=2026-11-30").text
    assert "Geheimer Lauf" not in ben.get("/api/backup").text and "Geheimer Lauf" in anna.get("/api/backup").text
    assert ben.get("/api/settings").json()["ftp"] == db.DEFAULT_SETTINGS["ftp"]
    assert ben.get("/api/status").json()["intervals"] is False and anna.get("/api/status").json()["intervals"] is True
    assert ben.post(f"/api/plan/import/{preview['preview_id']}").status_code == 404
    assert anna.post(f"/api/plan/import/{preview['preview_id']}").status_code == 200
    assert str(config.DATA_DIR) not in anna.get("/api/backup/info").text


def test_garmin_login_belongs_to_one_user(online, monkeypatch):
    class FakeGarmin:
        def __init__(self, email=None, password=None, return_on_mfa=False):
            self.client = type("C", (), {"dump": lambda _, path: None})()
            self.email = email

        def login(self):
            return "needs_mfa", {}

        def resume_login(self, state, code):
            return None, None

        def get_full_name(self):
            return self.email

    import garminconnect
    monkeypatch.setattr(garminconnect, "Garmin", FakeGarmin)
    monkeypatch.setattr(garmin, "import_profile", dict)
    anna, ben = join(online, "anna"), join(online, "ben")
    assert anna.post("/api/setup/garmin", json={"email": "anna@x.de", "password": "x"}).json() == {"mfa": True}
    assert ben.post("/api/setup/garmin", json={"code": "1"}).status_code == 400  # Bens Code gilt nicht für Anna
    assert anna.post("/api/setup/garmin", json={"code": "1"}).json()["name"] == "anna@x.de"
    assert anna.get("/api/status").json()["garmin"] is True and ben.get("/api/status").json()["garmin"] is False
    monkeypatch.setattr(garmin, "push", lambda w, s: {"ordner": str(config.garmin_token_dir().parent)})
    anna.put("/api/settings", json={"auto_sync": ["garmin"]})
    assert anna.post("/api/workouts", json=WORKOUT).json()["workout"]["sync"]["garmin"]["ordner"] == str(accounts.user_folder(1))
    garmin._clients.clear()


def test_link_works_once_and_reset_ends_sessions(online):
    token = accounts.create_link("anna")
    client = online()
    assert client.post("/api/password", json={"token": token, "password": "kurz"}).status_code == 400
    assert client.post("/api/password", json={"token": token, "password": PASSWORD}).status_code == 200
    assert online().post("/api/password", json={"token": token, "password": PASSWORD}).status_code == 400
    new = accounts.create_link("Anna")  # gleicher Name, andere Schreibweise: dasselbe Konto
    assert accounts.names() == ["anna"] and client.get("/api/settings").status_code == 200
    accounts.set_password(new, PASSWORD + "2")
    assert client.get("/api/settings").status_code == 401


def test_login_logout_and_lock(online):
    join(online, "anna")
    client = online()
    res = client.post("/api/login", json={"name": " Anna ", "password": PASSWORD})
    assert res.status_code == 200
    assert all(x in res.headers["set-cookie"] for x in ("HttpOnly", "Secure", "SameSite=lax", "Path=/"))
    session = client.cookies[COOKIE]
    assert client.post("/api/logout").status_code == 200
    client.cookies.set(COOKIE, session)  # auch ein gemerktes Cookie gilt nach dem Abmelden nicht mehr
    assert client.get("/api/settings").status_code == 401

    accounts.create_link("ben")  # Konto ohne Passwort
    assert all(online().post("/api/login", json={"name": "ben", "password": p}).status_code == 400 for p in ("", "x"))
    wrong = [online().post("/api/login", json={"name": n, "password": "falsch"}).json() for n in ("anna", "niemand")]
    assert wrong[0] == wrong[1]
    for _ in range(accounts.MAX_FAILURES - 1):
        online().post("/api/login", json={"name": "anna", "password": "falsch"})
    assert "Zu viele" in online().post("/api/login", json={"name": "anna", "password": PASSWORD}).json()["detail"]


def test_remove_deletes_data_and_never_reuses_the_folder(online):
    anna = join(online, "anna")
    anna.post("/api/workouts", json=WORKOUT)
    folders = set((config.DATA_DIR / "users").iterdir())
    accounts.remove("anna")
    assert anna.get("/api/settings").status_code == 401 and not any(f.exists() for f in folders)
    join(online, "anna")
    assert folders.isdisjoint((config.DATA_DIR / "users").iterdir())


def test_server_is_off_limits(online, monkeypatch, tmp_path):
    anna = join(online, "anna")
    meta = anna.get("/api/meta").json()
    assert meta["platform"] == "online" and meta["mac_calendar"] is False
    for method, path in (("get", "/api/update"), ("post", "/api/update"), ("post", "/api/setup/autostart"), ("get", "/api/calendars")):
        assert anna.request(method, path).status_code == 404, path
    assert anna.get("/api/setup/autostart").json()["supported"] is False
    for name in ("zwift", "calendar"):
        monkeypatch.setattr(TARGETS[name], "push", lambda *a: pytest.fail("darf online nicht laufen"))
        monkeypatch.setattr(TARGETS[name], "remove", lambda *a: pytest.fail("darf online nicht laufen"))
    anna.put("/api/settings", json={"zwift_dir": str(tmp_path), "auto_sync": ["zwift", "calendar"]})
    assert anna.get("/api/status").json()["zwift"] is False
    ride = anna.post("/api/workouts", json={**WORKOUT, "sport": "ride"}).json()
    assert ride["errors"] == {}
    assert "zwift" in anna.post(f"/api/workouts/{ride['workout']['id']}/sync", json={"targets": ["zwift"]}).json()["errors"]
    # Löschen mit altem Zwift-Eintrag aus einer Sicherung
    token = config.user_dir.set(accounts.user_folder(1))
    old = db.save_workout({**WORKOUT, "sync": {"zwift": {"path": "/etc/passwd"}}})
    config.user_dir.reset(token)
    assert anna.delete(f"/api/workouts/{old['id']}").json() == {"ok": True, "errors": {}}
    assert anna.post("/api/backup/check", content=b"x", headers={"content-length": str(main.MAX_UPLOAD + 1)}).status_code == 413


def test_without_user_there_is_an_error_not_the_default_database(online):
    with pytest.raises(RuntimeError):
        db.get_settings()
    with pytest.raises(RuntimeError):
        garmin.is_connected()
    assert intervals.credentials({"intervals_api_key": "", "intervals_athlete_id": ""}) == ("", "")


def test_ical_links_cannot_reach_the_servers_network(online, monkeypatch):
    import httpx
    from datetime import date

    reached = []
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request",
                        lambda self, request: reached.append(str(request.url)) or httpx.Response(
                            302, headers={"location": "http://127.0.0.1/geheim"}))
    for url in ("http://127.0.0.1/x", "http://localhost/x", "http://169.254.169.254/latest", "http://100.100.100.100/x",
                "http://[::ffff:127.0.0.1]/x", "http://8.8.8.8/weiterleitung"):
        _, errors = availability.busy([url], date(2026, 11, 1), date(2026, 11, 2))
        assert errors, url
    assert reached == ["http://8.8.8.8/weiterleitung"]


# --- Claude über /mcp --------------------------------------------------------------------------------------------

def rpc(client, key, method, params=None):
    headers = {"accept": "application/json, text/event-stream", "mcp-protocol-version": "2025-06-18"}
    if key:
        headers["authorization"] = f"Bearer {key}"
    return client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})


def tool(client, key, name, /, **args):
    result = rpc(client, key, "tools/call", {"name": name, "arguments": args}).json()["result"]
    assert not result.get("isError"), result
    return json.loads(result["content"][0]["text"])


def test_mcp_key_opens_only_the_own_account(online):
    anna, ben = join(online, "anna"), join(online, "ben")
    assert anna.get("/api/key").json() == {"created": None, "url": f"https://{HOST}/mcp"}
    keys = {"anna": anna.post("/api/key").json()["key"], "ben": ben.post("/api/key").json()["key"]}
    assert "key" not in anna.get("/api/key").json()
    with online() as claude:  # with: startet auch den MCP-Teil der App
        init = rpc(claude, keys["anna"], "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                          "clientInfo": {"name": "test", "version": "1"}})
        assert init.json()["result"]["serverInfo"]["name"] == "trainingsapp"
        assert "get_calendar" in {t["name"] for t in rpc(claude, keys["anna"], "tools/list").json()["result"]["tools"]}
        made = tool(claude, keys["anna"], "create_workout", date="2026-11-03", sport="run", name="Geheimer Lauf",
                    steps="w10@70, i20@80", send_to=["zwift"])
        assert "zwift" in made["errors"]
        span = {"start": "2026-11-01", "end": "2026-11-30"}
        assert [w["name"] for w in tool(claude, keys["anna"], "get_calendar", **span)["workouts"]] == ["Geheimer Lauf"]
        assert tool(claude, keys["ben"], "get_calendar", **span)["workouts"] == []
        assert "Geheimer Lauf" in anna.get("/api/calendar?start=2026-11-01&end=2026-11-30").text

        # gleichzeitig: jede Anfrage behält ihren Nutzer
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(8) as pool:
            counts = list(pool.map(lambda i: len(tool(claude, keys["ben" if i % 2 else "anna"], "get_calendar", **span)["workouts"]),
                                   range(40)))
        assert counts == [1, 0] * 20

        new = anna.post("/api/key").json()["key"]
        assert rpc(claude, keys["anna"], "tools/list").status_code == 401 and rpc(claude, new, "tools/list").status_code == 200
        anna.delete("/api/key")
        assert rpc(claude, new, "tools/list").status_code == 401
        accounts.set_password(accounts.create_link("ben"), PASSWORD)  # zurückgesetztes Passwort trennt auch Claude
        assert rpc(claude, keys["ben"], "tools/list").status_code == 401


def test_mcp_key_and_login_do_not_replace_each_other(online):
    anna = join(online, "anna")
    key = anna.post("/api/key").json()["key"]
    with anna:
        assert rpc(anna, None, "tools/list").status_code == 401  # Cookie allein reicht für /mcp nicht
        assert rpc(anna, "falsch", "tools/list").headers["www-authenticate"] == "Bearer"
        claude = online()
        for path in ("/api/settings", "/api/backup", "/api/key"):  # der Schlüssel öffnet nur die Werkzeuge
            assert claude.get(path, headers={"authorization": f"Bearer {key}"}).status_code == 401
        settings = tool(anna, key, "get_settings")
        assert "intervals_api_key" not in settings
        from app.mcp_server import USER_DIR
        assert claude.get("/api/settings", headers={USER_DIR: str(accounts.user_folder(1))}).status_code == 401


def test_mcp_does_not_exist_locally():
    assert TestClient(main.app).post("/mcp", json={}).status_code in (404, 405)
    assert TestClient(main.app).get("/api/key").status_code == 404


# --- Kalender-Abo ------------------------------------------------------------------------------------------------

def test_calendar_feed(online):
    from datetime import date, timedelta
    from icalendar import Calendar

    anna, ben, phone = join(online, "anna"), join(online, "ben"), online()
    day = date.today() + timedelta(days=3)
    steps = [{"kind": "steady", "duration": 1800, "low": 70, "high": 75}]
    saved = anna.post("/api/workouts", json={**WORKOUT, "date": day.isoformat(), "steps": steps}).json()["workout"]
    anna.post("/api/workouts", json={**WORKOUT, "name": "Uralt", "date": (day - timedelta(days=200)).isoformat()})
    assert anna.get("/api/calendar-link").json() == {"created": None}
    url = anna.post("/api/calendar-link").json()["url"]
    assert "url" not in anna.get("/api/calendar-link").json()

    res = phone.get(url)  # ohne Anmeldung, wie ein Kalender-Programm
    assert res.status_code == 200 and res.headers["content-type"].startswith("text/calendar")
    (event,) = Calendar.from_ical(res.content).walk("VEVENT")
    assert event["summary"] == "Laufen – Geheimer Lauf" and "30 min" in event["description"]
    assert event.decoded("dtstart") == day and event.decoded("dtend") == day + timedelta(days=1)
    anna.post("/api/workouts", json={**saved, "date": (day + timedelta(days=1)).isoformat()})
    (moved,) = Calendar.from_ical(phone.get(url).content).walk("VEVENT")  # gleiche UID → Termin wandert statt doppelt
    assert moved["uid"] == event["uid"] and moved.decoded("dtstart") == day + timedelta(days=1)
    assert not Calendar.from_ical(phone.get(ben.post("/api/calendar-link").json()["url"]).content).walk("VEVENT")

    token, key = url.split("/")[-1].removesuffix(".ics"), anna.post("/api/key").json()["key"]
    with online() as claude:  # Link und Claude-Schlüssel sind nicht austauschbar
        assert rpc(claude, token, "tools/list").status_code == 401
    assert phone.get(f"/calendar/{key}.ics").status_code == 404
    assert phone.get("/api/settings", headers={"authorization": f"Bearer {token}"}).status_code == 401
    assert phone.delete(url).status_code == 404

    new = anna.post("/api/calendar-link").json()["url"]
    assert phone.get(url).status_code == 404 and phone.get(new).status_code == 200
    accounts.set_password(accounts.create_link("anna"), PASSWORD)
    assert phone.get(new).status_code == 404
