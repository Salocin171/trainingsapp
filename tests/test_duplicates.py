"""Dieselbe Einheit aus Garmin und intervals.icu, leere Strava-Einträge."""
from datetime import date, timedelta

import httpx

from app import db, duplicates, services
from app.sync import TARGETS, intervals

DAY = (date.today() - timedelta(days=2)).isoformat()


def act(id_, start, minutes, sport="ride", **extra):
    return {"id": id_, "date": DAY, "sport": sport, "name": id_, "duration": minutes * 60, "tss": minutes, "distance": 1000,
            "metrics": {"start_time": f"{DAY}T{start}"}, **extra}


def ids():
    return {a["id"] for a in db.list_activities(DAY, DAY)}


def test_same_training_is_kept_once():
    db.upsert_activities([
        act("garmin:1", "08:00:00", 90), act("intervals:1", "08:00:04", 91),                        # gleicher Start
        act("garmin:2", "12:00:00", 60), act("intervals:2", "12:05:00", 50),                        # später gestartet
        act("garmin:3", "14:00:00", 300, "other"), act("intervals:3", "14:40:00", 120),             # Teil eines Triathlons
        act("intervals:4", "19:05:00", 30, "run"), act("garmin:4", "19:40:00", 20, "strength"),     # nacheinander
        act("file:5", "08:00:00", 90), {**act("intervals:6", "22:00:00", 0), "tss": 0, "distance": 0}])
    db.save_feedback("intervals:1", {"rpe": 7, "note": "intervals"})
    db.save_feedback("garmin:1", {"note": "garmin"})
    assert duplicates.clean_up() == {"intervals:1", "intervals:2", "intervals:3", "intervals:6"}
    assert ids() == {"garmin:1", "garmin:2", "garmin:3", "garmin:4", "intervals:4", "file:5"}
    assert db.get_feedback("garmin:1") == {"rpe": 7, "note": "garmin"}
    assert duplicates.clean_up() == set()


def test_import_order_does_not_matter(monkeypatch):
    monkeypatch.setattr(TARGETS["garmin"], "import_activities", lambda s, d: [act("garmin:1", "08:00:00", 90)])
    monkeypatch.setattr(TARGETS["garmin"], "import_wellness", lambda day: {})
    monkeypatch.setattr(TARGETS["intervals"], "import_activities", lambda s, d: [
        act("intervals:1", "08:00:04", 90), act("intervals:2", "18:00:00", 45),
        {"withheld": True, "start_time": f"{DAY}T08:00:10"}, {"withheld": True, "start_time": f"{DAY}T20:00:00"}])
    assert services.import_activities("intervals", 14) == {"imported": 2, "withheld": 1}  # 08:00 ist schon durch intervals:1 da
    assert services.import_activities("garmin", 14) == {"imported": 1, "withheld": 0}
    assert ids() == {"garmin:1", "intervals:2"}
    assert services.import_activities("intervals", 14) == {"imported": 1, "withheld": 1}  # nur, was wirklich fehlt
    db.delete_activity("garmin:1")  # bewusst gelöscht → kommt nicht über intervals.icu zurück
    services.import_activities("intervals", 14)
    assert ids() == {"intervals:2"}


def test_strava_entries_are_not_imported_as_empty_activities(monkeypatch):
    raw = [{"id": "1", "start_date_local": f"{DAY}T08:00:00", "source": "STRAVA", "_note": "STRAVA activities are not available via the API"},
           {"id": "i2", "start_date_local": f"{DAY}T18:00:00", "type": "Run", "name": "Lauf", "moving_time": 1800}]
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=raw))
    monkeypatch.setattr(intervals, "_http", lambda s=None: (httpx.Client(base_url="https://x", transport=transport), "i1"))
    items = intervals.import_activities(db.get_settings(), 14)
    assert [a.get("id") for a in items] == [None, "intervals:i2"] and items[0]["withheld"]
    assert services.import_activities("intervals", 14) == {"imported": 1, "withheld": 1} and ids() == {"intervals:i2"}
