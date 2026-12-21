"""Schwimmen nach Tempo statt Puls, harte Einheiten nach dem Zweck (Session-Goal)."""
from datetime import date

from app import db, services, templates, volume, zones


def test_swim_zones_from_lap_pace():
    # Zonen nach Coquelin in % der CSS-Geschwindigkeit: Grundlage ab 92, Tempo ab 95, Schwelle ab 99, darüber ab 106
    laps = [{"distance": 100, "duration": 86, "speed": 100 / 86, "stroke": "Kraul"},   # 100 % CSS → Z4
            {"distance": 100, "duration": 100, "speed": 1.0, "stroke": "Kraul"},       # 86 % → Z1 (ruhig einschwimmen)
            {"distance": 50, "duration": 30, "speed": 1.6, "stroke": "Technik"},       # schnell mit Hilfsmittel → locker
            {"distance": 0, "duration": 20, "kind": "rest"}]                           # Pause zählt nicht
    assert zones.swim_zone_seconds(zones.swim_laps(laps), 86) == [100, 30, 0, 86, 0]

    db.upsert_activities([{"id": "garmin:1", "date": "2026-12-01", "sport": "swim", "name": "Bahn", "duration": 216,
                           "tss": 5, "metrics": {"hr_zones": [0, 0, 216, 0, 0]}}])
    db.set_cache("stream:garmin:1", "2026-12-01T10:00", {"hr": {"190": 216}, "power": {}, "swim": zones.swim_laps(laps)})
    db.save_settings({"css": 86, "lthr_run": 190})
    assert db.get_activity("garmin:1")["metrics"]["hr_zones"] == [100, 30, 0, 86, 0]  # Tempo schlägt Puls


def test_hard_sessions_follow_the_plan():
    day = "2026-12-01"
    plan = db.save_workout({**templates.build("threshold", "ride", 60), "date": day, "status": "planned"})
    # wie geplant gefahren, aber der Puls blieb in den kurzen Intervallen unten (keine 10 min in Z4)
    db.upsert_activities([{"id": "file:a", "date": day, "sport": "ride", "name": "Rolle",
                           "duration": 3600, "tss": 75, "metrics": {"hr_zones": [1800, 1200, 600, 0, 0]}},
                          {"id": "file:b", "date": "2026-12-02", "sport": "run", "name": "locker",
                           "duration": 3000, "tss": 40, "metrics": {"hr_zones": [3000, 0, 0, 0, 0]}}])
    acts = db.list_activities(day, "2026-12-02")
    assert volume.hard_ids(acts, [plan], date(2026, 12, 3), db.get_settings()) == {"file:a"}
    assert volume.hard_ids(acts, [], date(2026, 12, 3), db.get_settings()) == set()


def test_known_swims_get_their_laps_from_the_cache(monkeypatch):
    """Schwimmeinheiten mit Verlauf, aber ohne Runden (vor dem Tempo-Rechnen geladen): Runden aus dem Zwischenspeicher."""
    today = date.today().isoformat()
    db.upsert_activities([{"id": "garmin:2", "date": today, "sport": "swim", "name": "Bahn", "duration": 100, "tss": 3,
                           "metrics": {}},
                          {"id": "garmin:3", "date": today, "sport": "ride", "name": "kaputt", "duration": 100,
                           "tss": 3, "metrics": {}}])
    db.set_cache("stream:garmin:2", today, {"hr": {"120": 100}, "power": {}})
    db.set_cache("laps:garmin:2", today, {"laps": [{"distance": 100, "duration": 100, "speed": 1.0, "stroke": "Kraul"}]})

    def broken(*_):
        raise RuntimeError("Garmin antwortet nicht")

    garmin = services.TARGETS["garmin"]
    monkeypatch.setattr(garmin, "is_connected", lambda: True)
    monkeypatch.setattr(garmin, "import_stream", broken)
    monkeypatch.setattr(garmin, "import_laps", broken)
    assert services.fill_stream_stats() == 1  # die kaputte Fahrt hält das Schwimmen nicht auf
    assert db.get_cache("stream:garmin:2")[1]["swim"] == [[100, 1.0]]
    assert services.fill_stream_stats() == 0
