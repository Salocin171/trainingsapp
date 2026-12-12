"""Datensicherung: herunterladen, prüfen, wiederherstellen (app/backup.py, /api/backup…)."""
import json
from datetime import datetime

import pytest

from app import backup, db
from app.workouts import step


def fill():
    db.save_settings({"goal_name": "Stadtmarathon", "ftp": 301, "intervals_api_key": "geheim-alt",
                      "calendar_ics": ["https://example.invalid/privat.ics"]})
    db.save_workout({"date": "2026-12-05", "sport": "run", "name": "Lang", "steps": [step("steady", 90, 75)]})
    db.upsert_activities([{"id": "file:1", "date": "2026-12-01", "sport": "run", "name": "Lauf", "duration": 3600,
                           "tss": 60, "distance": 10000, "metrics": {"avg_hr": 150}}])
    db.save_feedback("file:1", {"rpe": 5})
    db.save_race({"name": "Crosslauf", "date": "2027-01-10", "priority": "C", "race_type": "run_10k"})


def roundtrip(data: dict) -> dict:
    return backup.parse(json.dumps(data).encode())


def test_export_contains_all_tables_but_no_secrets():
    fill()
    data = backup.export(datetime(2026, 12, 4, 20, 0))
    assert data["format"] == "trainingsapp-backup" and data["created"] == "2026-12-04T20:00:00"
    assert {"workouts", "activities", "feedback", "races", "settings", "deleted_activities"} <= set(data["tables"])
    text = json.dumps(data)
    assert "geheim-alt" not in text and "privat.ics" not in text
    s = backup.summary(roundtrip(data))
    assert s["counts"]["workouts"] == 1 and s["counts"]["activities"] == 1 and s["counts"]["races"] == 1
    assert s["first_activity"] == s["last_activity"] == "2026-12-01" and s["goal_name"] == "Stadtmarathon"


def test_restore_replaces_data_keeps_secrets_and_makes_a_copy(tmp_path):
    fill()
    saved = roundtrip(backup.export())
    # danach ändert sich einiges – die Sicherung soll den alten Stand zurückbringen
    db.save_settings({"ftp": 250, "intervals_api_key": "geheim-neu"})
    db.save_workout({"date": "2026-12-06", "sport": "ride", "name": "Neu", "steps": [step("steady", 60, 70)]})
    db.delete_activity("file:1")
    res = backup.restore(saved, datetime(2026, 12, 4, 21, 0))
    s = db.get_settings()
    assert s["ftp"] == 301 and s["goal_name"] == "Stadtmarathon"
    assert s["intervals_api_key"] == "geheim-neu"           # Zugangsdaten dieses Computers bleiben
    assert [w["name"] for w in db.list_workouts("2026-01-01", "2027-01-01")] == ["Lang"]
    assert db.get_activity("file:1")["feedback"] == {"rpe": 5}
    assert db.upsert_activities([{"id": "file:1", "date": "2026-12-01", "sport": "run", "name": "x", "duration": 1,
                                  "tss": 1}]) == 1          # „gelöscht“-Liste kam mit der Sicherung zurück (leer)
    assert res["safety_copy"].endswith("vor-wiederherstellung-20261204-210000.db")
    assert "workouts" in res["restored"] and res["summary"]["counts"]["workouts"] == 1
    # neue IDs nach dem Wiederherstellen kollidieren nicht
    assert db.save_workout({"date": "2026-12-07", "sport": "run", "name": "Danach", "steps": []})["id"] > 1


def test_restore_ignores_unknown_tables_and_columns():
    fill()
    data = backup.export()
    data["tables"]["zukunft"] = {"columns": ["id"], "rows": [[1]]}
    data["tables"]["races"]["columns"].append("neu")
    for row in data["tables"]["races"]["rows"]:
        row.append("x")
    res = backup.restore(roundtrip(data))
    assert res["skipped"] == ["zukunft"] and db.list_races()[0]["name"] == "Crosslauf"


@pytest.mark.parametrize("raw, message", [
    (b"\x89PNG", "kein lesbares JSON"),
    (b'{"hallo": 1}', "keine Sicherung der Trainingsapp"),
    (b'{"format": "trainingsapp-backup", "version": 99, "tables": {"settings": {"columns": ["key"], "rows": []}}}',
     "neueren Version"),
    (b'{"format": "trainingsapp-backup", "version": 1, "tables": {}}', "keine Tabellen"),
    (b'{"format": "trainingsapp-backup", "version": 1, "tables": {"workouts": {"columns": ["id", "date", "data"], '
     b'"rows": [[1, "2026-01-01"]]}}}', "falsche Anzahl"),
    (b'{"format": "trainingsapp-backup", "version": 1, "tables": {"workouts": {"columns": ["id", "date", "data"], '
     b'"rows": [[1, "2026-01-01", "{kaputt"]]}}}', "beschädigt"),
    (b'{"format": "trainingsapp-backup", "version": 1, "tables": {"library": {"columns": ["id", "data"], '
     b'"rows": [[1, "{kaputt"]]}}}', "beschädigt"),
])
def test_parse_rejects_bad_files(raw, message):
    with pytest.raises(backup.BackupError, match=message):
        backup.parse(raw)


def test_failed_restore_changes_nothing():
    fill()
    data = backup.export()
    data["tables"]["activities"]["rows"].append([None] * len(data["tables"]["activities"]["columns"]))  # id/date fehlen
    with pytest.raises(backup.BackupError, match="unverändert"):
        backup.restore(roundtrip(data))
    assert db.get_activity("file:1") and len(db.list_workouts("2026-01-01", "2027-01-01")) == 1


def test_backup_api_download_check_restore():
    from fastapi.testclient import TestClient
    from app.main import app

    fill()
    client = TestClient(app)
    res = client.get("/api/backup")
    assert res.status_code == 200 and "attachment" in res.headers["content-disposition"]
    raw = res.content
    db.save_workout({"date": "2026-12-08", "sport": "swim", "name": "Extra", "steps": []})
    check = client.post("/api/backup/check", content=raw).json()
    assert check["backup"]["counts"]["workouts"] == 1 and check["current"]["counts"]["workouts"] == 2
    assert len(db.list_workouts("2026-01-01", "2027-01-01")) == 2      # Prüfen ändert nichts
    bad = client.post("/api/backup/check", content=b"nope")
    assert bad.status_code == 400 and "keine Sicherung" in bad.json()["detail"]
    done = client.post("/api/backup/restore", content=raw).json()
    assert done["summary"]["counts"]["workouts"] == 1
    info = client.get("/api/backup/info").json()
    assert info["size"] > 0 and info["db_path"].endswith("test.db")
