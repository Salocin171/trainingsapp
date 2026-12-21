"""Datenbank: Speichern, Migration älterer Datenbanken, Einrichtung."""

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
