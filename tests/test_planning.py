"""Planen: Workouts kopieren, Woche kopieren, eigene Workout-Bibliothek."""
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app import db, library, services, templates
from app.main import app

SYNCED = {"garmin": {"workout_id": 111, "schedule_id": 222}, "intervals": {"id": "evt-1"}}


@pytest.fixture(autouse=True)
def no_device_traffic(monkeypatch):
    """Kopien dürfen nie an Geräte gehen (neue DB: kein Auto-Sync) – und falls doch, scheitert der Test laut."""
    from app.sync import TARGETS

    def refuse(*_args, **_kwargs):
        raise AssertionError("Test darf nichts an Geräte senden")
    for module in TARGETS.values():
        monkeypatch.setattr(module, "push", refuse)
        monkeypatch.setattr(module, "remove", refuse)


def saved(day: str, **extra) -> dict:
    w = {**templates.build("threshold", "ride", 60), "date": day, "status": "done", "actual_tss": 80, "rpe": 7,
         "feel": 4, "note": "zäh", "sync": SYNCED, "source": "Plan-Import", **extra}
    return db.save_workout(w)


def test_copy_drops_sync_status_and_feedback():
    original = saved("2026-12-08")
    copy = library.copy_to(original, "2026-12-15")
    assert copy["date"] == "2026-12-15" and copy["status"] == "planned"
    assert copy["steps"] == original["steps"] and copy["name"] == original["name"]
    for key in ("id", "sync", "actual_tss", "rpe", "feel", "note", "source"):
        assert key not in copy
    copy["steps"][0]["low"] = 1  # tiefe Kopie – das Original bleibt
    assert original["steps"][0]["low"] != 1


def test_copy_workout_creates_independent_workouts(monkeypatch):
    pushed = []
    monkeypatch.setattr(services, "sync_workout", lambda w, t, s=None: pushed.append(w) or {"workout": w, "errors": {}})
    original = saved("2026-12-08")
    res = services.copy_workout(original, ["2026-12-10", "2026-12-12"])
    assert [w["date"] for w in res["workouts"]] == ["2026-12-10", "2026-12-12"] and res["errors"] == []
    for w in res["workouts"]:
        stored = db.get_workout(w["id"])
        assert w["id"] != original["id"] and "sync" not in stored and stored["status"] == "planned"
    assert db.get_workout(original["id"])["sync"] == SYNCED  # Original unverändert
    assert pushed == []  # ohne Auto-Sync-Ziele (nichts verbunden) wird nichts gesendet


def test_copy_week_shifts_by_weekday_and_rejects_same_week():
    saved("2026-12-07", name="Mo")  # Montag
    saved("2026-12-13", name="So")  # Sonntag derselben Woche
    saved("2026-12-14", name="nächste Woche")
    res = services.copy_week(date(2026, 12, 9), date(2027, 1, 1))  # Mi → Woche ab Mo 28.12.
    assert sorted((w["date"], w["name"]) for w in res["workouts"]) == [("2026-12-28", "Mo"), ("2027-01-03", "So")]
    assert {w["status"] for w in res["workouts"]} == {"planned"} and res["errors"] == []  # Vorlage war schon erledigt
    with pytest.raises(services.ServiceError, match="dieselbe Woche"):
        services.copy_week(date(2026, 12, 7), date(2026, 12, 13))
    with pytest.raises(services.ServiceError, match="nichts"):
        services.copy_week(date(2027, 3, 1), date(2027, 3, 8))


def test_own_templates_can_be_changed_and_are_not_doubled():
    client = TestClient(app)
    post = lambda **body: client.post("/api/library", json=body)  # noqa: E731
    names = lambda: [x["name"] for x in client.get("/api/library").json()]  # noqa: E731
    yoga = {"sport": "mobility", "name": "18:00 · Yoga", "steps": [{"kind": "steady", "duration": 1200, "low": 0, "high": 0}]}
    first = post(workout=yoga).json()
    assert first["name"] == "Yoga" and post(workout=yoga).json()["id"] == first["id"]  # ohne Uhrzeit, kein zweites Mal
    for _ in range(3):  # so legten es ältere Versionen an
        db.save_library(yoga)
    assert names() == ["Yoga"]
    longer = {**yoga, "name": "Yoga lang", "steps": [{"kind": "steady", "duration": 2400, "low": 0, "high": 0}]}
    changed = post(id=first["id"], workout=longer).json()
    assert changed["id"] == first["id"] and changed["duration"] == 2400 and names() == ["Yoga lang"]  # alte Kopien sind mit weg
    short = post(workout={**longer, "steps": yoga["steps"]}).json()  # gleicher Name, anderer Inhalt: eigene Vorlage
    assert short["id"] != first["id"] and names() == ["Yoga lang", "Yoga lang"]
    client.delete(f"/api/library/{first['id']}")
    assert [x["id"] for x in client.get("/api/library").json()] == [short["id"]]
    assert post(id=999, workout=yoga).status_code == 404


def test_library_api_roundtrip():
    client = TestClient(app)
    original = saved("2026-12-08", circuit=None)
    item = client.post("/api/library", json={"workout_id": original["id"], "name": "Meine Schwelle"}).json()
    assert item["name"] == "Meine Schwelle" and "sync" not in item and "date" not in item and item["tss"] > 0
    editor = {"sport": "strength", "name": "Rumpf", "steps": [], "circuit": {"work": 40, "rest": 20, "rounds": 2,
              "round_rest": 60, "exercises": [{"name": "Seitstütz", "garmin": "PLANK/SIDE_PLANK"}]}, "sync": SYNCED}
    second = client.post("/api/library", json={"workout": editor}).json()
    assert second["circuit"]["exercises"][0]["garmin"] == "PLANK/SIDE_PLANK" and "sync" not in second
    assert [x["name"] for x in client.get("/api/library").json()] == ["Meine Schwelle", "Rumpf"]

    planned = client.post(f"/api/library/{second['id']}/apply", json={"date": "2026-12-20"}).json()["workout"]
    stored = db.get_workout(planned["id"])
    assert stored["date"] == "2026-12-20" and stored["circuit"] == editor["circuit"] and "sync" not in stored

    copies = client.post(f"/api/workouts/{original['id']}/copy", json={"dates": ["2026-12-22"]}).json()
    assert copies["workouts"][0]["date"] == "2026-12-22"
    assert client.post("/api/weeks/copy", json={"source": "2026-12-08", "target": "2026-12-09"}).status_code == 400
    assert client.post(f"/api/workouts/{original['id']}/copy", json={"dates": []}).status_code == 422

    assert client.delete(f"/api/library/{item['id']}").json() == {"ok": True}
    assert client.delete(f"/api/library/{item['id']}").status_code == 404
    assert [x["name"] for x in client.get("/api/library").json()] == ["Rumpf"]
