"""Eigene Pulszonen aus dem Verlauf, FTP-Tests als Vorlagen und ihre Erkennung nach dem Import."""
from datetime import date

from app import db, services, templates, zones
from app.workouts import total_duration


def test_stream_stats_and_own_hr_zones():
    stream = {"t": list(range(1201)), "hr": [140] * 600 + [175] * 601, "power": [150] * 1140 + [600] * 61}
    stats = zones.stream_stats(stream)
    assert stats["hr"] == {"140": 600, "175": 600}
    assert stats["power"]["60"] == 600 and stats["power"]["1200"] == round((150 * 1140 + 600 * 60) / 1200)
    # LTHR Rad 186, Coggan-Pulsspalte 69/84/95/106 % → Z2 ab 128, Z3 ab 156, Z4 ab 177, Z5 ab 197
    assert zones.hr_zone_seconds(stats["hr"], 186, "ride") == [0, 600, 600, 0, 0]

    db.upsert_activities([{"id": "garmin:1", "date": "2026-12-01", "sport": "ride", "name": "Rolle", "duration": 1200,
                           "tss": 40, "metrics": {"hr_zones": [0, 0, 1200, 0, 0]}}])  # Zonen der Uhr
    db.set_cache("stream:garmin:1", "2026-12-01T10:00", stats)
    db.save_settings({"lthr_ride": 186})
    assert db.get_activity("garmin:1")["metrics"]["hr_zones"] == [0, 600, 600, 0, 0]
    db.save_settings({"lthr_ride": 170})  # neue Schwelle gilt sofort, auch rückwirkend (Z4 ab 162)
    assert db.list_activities("2026-12-01", "2026-12-01")[0]["metrics"]["hr_zones"] == [0, 600, 0, 600, 0]


def test_ftp_formulas_and_templates():
    assert zones.ride({"p12": 300, "p1": 600}, {})["ftp"] == 270
    assert zones.ftp_from_test("ftp_12", {"60": 600, "720": 300}) == 270
    assert zones.ftp_from_test("ftp_20", {"1200": 280}) == 266
    assert zones.ftp_from_test("ftp_ramp", {"60": 20}) is None  # unplausibel
    assert zones.ftp_test_kind("Zwift - Ramp Test") == "ftp_ramp" and zones.ftp_test_kind("FTP Test") == "ftp_20"
    assert zones.ftp_test_kind("Rampe am Feldberg") is None and zones.ftp_test_kind("Testfahrt") is None
    for kind, minutes in (("ftp_20", 66), ("ftp_ramp", 37), ("ftp_cp", 81), ("ftp_12", 53)):
        w = templates.build(kind, "ride", 60)
        assert w["template"] == kind and total_duration(w["steps"]) == minutes * 60


def test_detected_ftp_test_asks_once():
    today = date.today().isoformat()
    db.save_settings({"ftp": 250})
    db.save_workout({**templates.build("ftp_12", "ride", 60), "date": today, "status": "planned"})
    db.upsert_activities([{"id": "garmin:7", "date": today, "sport": "ride", "name": "Radfahren", "duration": 53 * 60,
                           "tss": 70, "metrics": {}}])
    db.set_cache("stream:garmin:7", today, {"hr": {}, "power": {"60": 600, "720": 300}})
    test = services.ftp_test_pending()
    assert test["ftp"] == 270 and test["current"] == 250 and test["test"] == "12-min-Test mit Sprint"
    assert services.ftp_test_decide("garmin:7", True)["ftp"] == 270
    assert services.ftp_test_pending() is None  # entschieden → keine zweite Frage
