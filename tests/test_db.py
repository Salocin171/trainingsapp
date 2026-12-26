"""Datenbank: Speichern, Migration älterer Datenbanken, Einrichtung."""
from datetime import date, timedelta

from app import db, recommend


def test_old_settings_are_migrated(tmp_path):
    db.set_db_path(tmp_path / "old.db")
    db.save_settings({"week_pattern": {d: {"type": "hard", "sport": "run"} for d in recommend.WEEKDAYS}})
    with db.connect() as c:
        c.execute("REPLACE INTO settings(key, value) VALUES ('lthr', '180')")
    s = db.get_settings()
    assert s["lthr_run"] == s["lthr_ride"] == 180 and "lthr" not in s
    assert s["week_pattern"]["mon"] == [{"type": "hard", "sport": "run"}]


def test_db_roundtrip(tmp_path):
    db.set_db_path(tmp_path / "t.db")
    saved = db.save_workout({"date": "2026-11-01", "name": "Test", "steps": []})
    assert db.get_workout(saved["id"])["name"] == "Test"
    assert db.save_settings({"ftp": 280})["ftp"] == 280


def test_new_database_starts_setup_and_old_database_keeps_its_defaults(tmp_path):
    import sqlite3

    db.set_db_path(tmp_path / "neu.db")
    fresh = db.get_settings()
    assert fresh["setup_done"] is False and fresh["goal_date"] == "" and fresh["plant_based"] is False

    # Datenbank aus einer Version vor dem Einrichtungsdialog: gilt als eingerichtet, gespeicherte Werte bleiben
    old = tmp_path / "alt.db"
    with sqlite3.connect(old) as conn:
        conn.executescript(db.SCHEMA)
        conn.execute("INSERT INTO settings VALUES ('ftp', '300')")
    db.set_db_path(old)
    s = db.get_settings()
    assert s["ftp"] == 300 and s["setup_done"] is True
    with sqlite3.connect(old) as conn:
        assert conn.execute("SELECT value FROM settings WHERE key = 'setup_done'").fetchone()[0] == "true"


def test_schema_is_set_up_once_and_again_after_the_file_is_gone(tmp_path, monkeypatch):
    path = tmp_path / "einmal.db"
    db.set_db_path(path)
    calls = []
    original = db.init_db
    monkeypatch.setattr(db, "init_db", lambda: calls.append(1) or original())
    db.get_settings()
    db.save_workout({"date": "2026-11-01", "name": "A", "steps": []})
    db.list_workouts("2026-11-01", "2026-11-01")
    assert len(calls) == 1
    path.unlink()
    assert db.list_workouts("2026-11-01", "2026-11-01") == [] and len(calls) == 2


def test_old_databases_keep_their_values_and_mark_presumed_defaults(tmp_path):
    """Ältere Datenbank: alte Standardwerte bleiben (vermutlich Standardwert), eigene Werte gelten als eigene Angabe."""
    import json
    import sqlite3

    from app import services

    old = tmp_path / "alt.db"
    with sqlite3.connect(old) as conn:
        conn.executescript(db.SCHEMA)
        conn.execute("INSERT INTO settings(key, value) VALUES ('ftp', ?), ('lthr_run', ?)", (json.dumps(272), json.dumps(170)))
    db.set_db_path(old)
    s = db.get_settings()
    assert (s["ftp"], s["max_hr"], s["css"]) == (272, 190, 105)  # alte Standardwerte festgeschrieben, nicht die neuen
    assert s["threshold_meta"]["ftp"]["source"] == "manuell"
    assert s["threshold_meta"]["lthr_run"]["source"] == s["threshold_meta"]["max_hr"]["source"] == "vermutlich_standard"
    notice = services.update_notice()
    assert any("Rad: Puls-Zone 2 jetzt 114–138 statt 134–148 bpm" in t for t in notice["items"])
    assert {p["key"] for p in notice["presumed"]} >= {"lthr_run", "max_hr"} and "ftp" not in {p["key"] for p in notice["presumed"]}
    services.notice_seen(["max_hr"])
    assert services.update_notice() is None and db.get_settings()["threshold_meta"]["max_hr"]["source"] == "manuell"


def test_new_database_starts_with_standard_values_and_no_notice():
    from app import services

    s = db.get_settings()
    assert s["ftp"] == db.DEFAULT_SETTINGS["ftp"] and s["threshold_meta"]["ftp"]["source"] == "standard"
    assert services.update_notice() is None


def test_upcoming_circuits_lose_the_automatic_warmup():
    from app import templates
    from app.workouts import repeat, step

    circuit = {"work": 60, "rest": 0, "rounds": 2, "round_rest": 60, "exercises": [{"name": "Aufwärmen"}, {"name": "Plank"}]}
    old = [step("warmup", 5, 0), repeat(2, step("interval", 10, 0), step("recovery", 2, 0)), step("cooldown", 5, 0)]
    day = lambda n: (date.today() + timedelta(days=n)).isoformat()  # noqa: E731
    w = {"sport": "strength", "template": "stabi", "name": "Kraft", "status": "planned", "circuit": circuit, "steps": old}
    ids = [db.save_workout(x)["id"] for x in (
        {**w, "date": day(1)}, {**w, "date": day(-1)}, {**w, "date": day(1), "status": "done"},
        {**w, "date": day(1), "steps": [step("warmup", 10, 0), *old[1:]]}, {**w, "date": day(1), "template": ""})]
    db.init_db()  # nächster Start der App
    assert db.get_workout(ids[0])["steps"] == templates.circuit_block(circuit) == [step("steady", 5, 0)]
    assert all(db.get_workout(i)["steps"][-1] == old[-1] for i in ids[1:])  # Vergangenes, Erledigtes und Eigenes bleibt


def test_tour_shows_only_what_came_after_the_setup(tmp_path):
    import sqlite3
    from datetime import date

    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    assert client.get("/api/settings").json()["tour_seen"] == date.today().isoformat()  # neu: kennt nur den heutigen Stand
    with sqlite3.connect(tmp_path / "alt.db") as conn:
        conn.executescript(db.SCHEMA)
    db.set_db_path(tmp_path / "alt.db")
    assert client.get("/api/settings").json()["tour_seen"] == ""  # bestehende Nutzer sehen die Einführung einmal
    assert client.put("/api/settings", json={"tour_seen": "2026-12-25"}).json()["tour_seen"] == "2026-12-25"
    assert client.put("/api/settings", json={"tour_seen": "gestern"}).status_code == 422


def test_provider_profile_newer_value_wins():
    """Garmin/intervals.icu überschreiben einen getesteten Wert nur, wenn sich ihr Wert seitdem geändert hat."""
    from app import services

    db.save_settings({"ftp": 280, "threshold_meta": {"ftp": {"source": "test"}}})
    values, kept = services._merge_profile(db.get_settings(), {"ftp": 260, "lthr_ride": 160}, "garmin_seen", "garmin")
    assert "ftp" not in values and kept[0]["key"] == "ftp" and values["lthr_ride"] == 160  # Standard-LTHR wird ersetzt
    db.save_settings(values, source="garmin")
    assert services._merge_profile(db.get_settings(), {"ftp": 260}, "garmin_seen", "garmin")[1] == []  # nur einmal gemeldet
    values, kept = services._merge_profile(db.get_settings(), {"ftp": 265}, "garmin_seen", "garmin")
    assert values["ftp"] == 265 and not kept  # bei Garmin neu gemessen → neuer als der Test
    # unplausible Kombination (LTHR über dem Maximalpuls der App) wird nicht übernommen
    values, _ = services._merge_profile(db.get_settings(), {"lthr_run": 230}, "garmin_seen", "garmin")
    assert "lthr_run" not in values


def test_first_measured_threshold_replaces_the_default_for_older_activities_too():
    from datetime import date

    ride = {"id": "garmin:1", "date": "2026-08-01", "sport": "ride", "name": "Rad", "duration": 3600, "tss": 0,
            "distance": 0, "metrics": {"np": 85, "tss_source": "np"}}
    db.upsert_activities([ride])
    assert db.get_activity("garmin:1")["tss"] == 22.3                          # Standardwert 180 W
    db.save_settings({"ftp": 110}, today=date(2026, 9, 1), source="test")      # nie gemessen → gilt rückwirkend
    assert db.get_activity("garmin:1")["tss"] == 59.7
    db.save_settings({"ftp": 130}, today=date(2026, 12, 1), source="test")     # besser geworden → alte Einheit bleibt
    assert db.get_activity("garmin:1")["tss"] == 59.7
    db.save_settings({"ftp": 125}, today=date(2026, 12, 1), source="test")     # Tippfehler am selben Tag
    assert db.get_settings()["threshold_history"]["ftp"] == [{"date": "", "value": 110}, {"date": "2026-12-01", "value": 125}]


def test_single_activity_knows_it_was_a_brick_run():
    minutes = [[2.6, 150]] * 40
    act = lambda i, sport, start, sec: {"id": i, "date": "2026-11-02", "sport": sport, "name": i, "duration": sec, "tss": 50,  # noqa: E731
                                        "distance": 0, "metrics": {"start_time": f"2026-11-02 {start}:00"}}
    db.upsert_activities([act("garmin:1", "ride", "08:00", 7200), act("garmin:2", "run", "10:10", 2400)])
    db.set_cache("stream:garmin:2", "2026-11-02T12:00", {"minutes": minutes})
    listed = next(a for a in db.list_activities("2026-11-01", "2026-11-03") if a["id"] == "garmin:2")
    assert db.get_activity("garmin:2") == listed and db.get_activity("fehlt") is None
    assert listed["metrics"]["zone_check"]["confounded"] == ["Koppellauf direkt nach dem Rad"]
