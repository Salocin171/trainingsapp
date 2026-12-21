"""Mehr als Triathlon: Schwerpunkt-Sportart, Rudern, Wettkampfarten, Vorschläge abschaltbar, Aktivitäten ohne Garmin
(FIT/GPX/TCX-Dateien, von Hand), intervals.icu-Zugang aus den Einstellungen."""
import sqlite3
import struct
from datetime import date, datetime, timezone

from fastapi.testclient import TestClient

from app import activity_files, db, nutrition, periodization, plan_prompt, recommend, templates
from app.main import app
from app.sync import garmin, intervals
from app.workouts import estimate_distance, estimate_tss

from helpers import SETTINGS

RUNNER = {**SETTINGS, "main_sport": "run", "race_type": "run_half", "goal_name": "Halbmarathon",
          "goal_date": "2027-04-11", "week_pattern": db.DEFAULT_PATTERNS["run"], "heat_training": False}


# --- Einstellungen und Datenbank ---------------------------------------------------------------------------------

def test_heat_training_is_off_for_new_and_kept_for_old_databases(tmp_path):
    db.set_db_path(tmp_path / "neu.db")
    assert db.get_settings()["heat_training"] is False
    db._initialized.clear()  # zweiter Start der App mit derselben (inzwischen alten) Datenbank
    assert db.get_settings()["heat_training"] is False

    old = tmp_path / "alt.db"
    with sqlite3.connect(old) as conn:
        conn.executescript(db.SCHEMA)
    db.set_db_path(old)
    assert db.get_settings()["heat_training"] is True


def test_settings_accept_new_sports_and_race_types():
    client = TestClient(app)
    ok = client.put("/api/settings", json={"main_sport": "row", "race_type": "row_2k", "row_pace": 118,
                                           "suggestions": False, "watch_platform": "polar"})
    assert ok.status_code == 200 and ok.json()["main_sport"] == "row" and ok.json()["race_type"] == "row_2k"
    for bad in ({"main_sport": "golf"}, {"race_type": "darts"}, {"watch_platform": "nokia"}):
        assert client.put("/api/settings", json=bad).status_code == 422, bad
    meta = client.get("/api/meta").json()
    assert set(meta["default_patterns"]) == set(meta["main_sports"]) == {"triathlon", "run", "ride", "row"}


def test_suggestions_can_be_switched_off():
    client = TestClient(app)
    assert client.get("/api/recommendations").json()["suggestions"] is True
    db.save_settings({"suggestions": False})
    rec = client.get("/api/recommendations").json()
    assert rec["days"] == [] and rec["suggestions"] is False and "ctl" in rec["status"]


# --- Periodisierung und Vorschläge je Sportart ------------------------------------------------------------------

def test_race_plans_exist_for_every_race_type():
    from app import races
    assert set(periodization.RACE_PLANS) == set(races.DISTANCES)
    five_k = {**RUNNER, "race_type": "run_5k", "goal_date": "2027-04-11"}
    assert periodization.week_info(five_k, date(2027, 4, 5))["block"] == "taper"   # Rennwoche
    assert periodization.week_info(five_k, date(2027, 3, 29))["block"] == "peak"   # 1 Woche Taper
    no_race = {**RUNNER, "goal_date": ""}
    assert periodization.week_info(no_race, date(2027, 1, 4))["focus"] == periodization.NO_RACE_FOCUS


def test_runner_gets_only_runs_and_no_brick_or_heat():
    days = recommend.plan_days(RUNNER, date(2027, 3, 1), {"ctl": 50, "atl": 45}, [], [], {}, 14)
    sports = {d["sport"] for d in days if d.get("sport")}
    assert sports <= {"run", "strength", "mobility"} and "run" in sports
    assert not any(d["kind"] == "brick" or d.get("heat") for d in days)


def test_run_pause_without_bike_drops_the_run():
    race = [{"name": "Marathon", "date": "2027-03-14", "priority": "B", "race_type": "run_marathon"}]
    days = recommend.plan_days(RUNNER, date(2027, 3, 15), {"ctl": 80, "atl": 70}, [], [], {}, 5, None, race)
    assert not any(d.get("sport") in ("run", "ride") for d in days)


def test_rowing_templates_targets_and_tss():
    w = templates.build("endurance", "row", 60)
    assert w["target"] == "pace" and "500 m" in w["description"]
    # Leistung ~ Geschwindigkeit³: 60 min locker ≈ IF 0,6–0,7 → 35–50 TSS, weniger als ein lockerer Lauf
    assert 35 <= estimate_tss(w) <= 50 < estimate_tss(templates.build("endurance", "run", 60))
    assert 11000 <= estimate_distance(w, {**SETTINGS, "row_pace": 120}) <= 14000
    assert templates.is_hard_workout(templates.build("threshold", "row", 50))


def test_rowing_on_garmin_and_calendar():
    w = {**templates.build("threshold", "row", 50), "date": "2027-01-05"}
    data = garmin.to_garmin_json(w, SETTINGS)
    steps = data["workoutSegments"][0]["workoutSteps"]
    assert data["sportType"]["sportTypeKey"] == "other"
    assert steps[1]["workoutSteps"][0]["targetType"]["workoutTargetTypeKey"] == "no.target"
    assert "/500 m" in data["description"]  # Split steht im Text
    assert garmin.sport_from_text("indoor_rowing") == "row" and garmin.sport_from_text("running") == "run"


def test_short_race_has_no_race_phase_fueling():
    long_run = {**templates.build("long", "run", 100), "date": "2027-03-01", "name": "Langer Lauf"}
    ten_k = {**RUNNER, "race_type": "run_10k", "goal_date": "2027-04-11", "weight": 70}
    marathon = {**ten_k, "race_type": "run_marathon"}
    assert nutrition.plan(long_run, ten_k)["phases"]["during"]["carbs"]["high"] == 60
    assert nutrition.plan(long_run, marathon)["phases"]["during"]["carbs"]["high"] == 90


def test_plan_prompt_fits_the_sport():
    text = plan_prompt.build({**RUNNER, "weight": 65}, date(2027, 1, 4), 2, [])
    assert "Lauftrainer" in text and "FTP" not in text and "CSS" not in text and "Zonen Laufen" in text
    assert "sport: run | strength | mobility" in text and "Koppel" not in text.split("## Regeln")[1]


# --- Aktivitäten ohne Garmin ----------------------------------------------------------------------------------------

_CRC = [0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
        0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400]


def _crc(data: bytes) -> int:
    crc = 0
    for byte in data:
        for nibble in (byte & 0xF, byte >> 4):
            tmp = _CRC[crc & 0xF]
            crc = (crc >> 4) & 0x0FFF
            crc ^= tmp ^ _CRC[nibble]
    return crc


def _fit(sport: int, sub_sport: int, start: datetime, seconds: int, meters: int, avg_hr: int) -> bytes:
    """Minimale FIT-Datei mit einer session-Nachricht (Felder und Typen laut FIT-Profil)."""
    fit_time = lambda dt: int((dt - datetime(1989, 12, 31, tzinfo=timezone.utc)).total_seconds())  # noqa: E731
    fields = [(253, 4, 0x86, fit_time(start) + seconds), (2, 4, 0x86, fit_time(start)), (5, 1, 0x00, sport),
              (6, 1, 0x00, sub_sport), (7, 4, 0x86, seconds * 1000), (8, 4, 0x86, seconds * 1000),
              (9, 4, 0x86, meters * 100), (16, 1, 0x02, avg_hr)]
    definition = bytes([0x40, 0, 0]) + struct.pack("<HB", 18, len(fields)) + b"".join(
        bytes([num, size, base]) for num, size, base, _ in fields)
    record = bytes([0x00]) + b"".join(struct.pack({1: "<B", 4: "<I"}[size], v) for _, size, _, v in fields)
    body = definition + record
    header = struct.pack("<BBHI4s", 14, 0x20, 2132, len(body), b".FIT")
    header += struct.pack("<H", _crc(header))
    return header + body + struct.pack("<H", _crc(header + body))


def test_fit_file_becomes_activity():
    start = datetime(2026, 11, 28, 7, 30, tzinfo=timezone.utc)
    data = _fit(4, 14, start, 1800, 7000, 150)  # fitness_equipment / indoor_rowing
    a = activity_files.parse_file("einheit.FIT", data, SETTINGS)
    assert a["sport"] == "row" and a["duration"] == 1800 and a["distance"] == 7000
    assert a["metrics"]["avg_hr"] == 150 and a["metrics"]["indoor"] is True
    # Puls-TSS über die Pulsspalte: 150 von 165 bpm = 91 % LTHR → 85,4 % der Schwellenleistung → 0,5 h × 0,854² × 100
    assert a["tss"] == 36.5 and a["metrics"]["tss_source"] == "hr"
    assert a["id"] == activity_files.parse_file("kopie.fit", data, SETTINGS)["id"]  # gleiche Datei, gleiche ID
    run = activity_files.parse_file("lauf.fit", _fit(1, 0, start, 3600, 12000, 160), SETTINGS)
    assert run["sport"] == "run" and run["metrics"]["speed"] == round(12000 / 3600, 3)


GPX = b"""<?xml version="1.0"?>
<gpx xmlns="http://www.topografix.com/GPX/1/1" xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1">
 <trk><type>running</type><trkseg>
  <trkpt lat="50.0000" lon="8.0000"><time>2026-11-28T08:00:00Z</time><extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>140</gpxtpx:hr></gpxtpx:TrackPointExtension></extensions></trkpt>
  <trkpt lat="50.0010" lon="8.0000"><time>2026-11-28T08:00:20Z</time><extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>150</gpxtpx:hr></gpxtpx:TrackPointExtension></extensions></trkpt>
  <trkpt lat="50.0020" lon="8.0000"><time>2026-11-28T08:10:00Z</time></trkpt>
  <trkpt lat="50.0030" lon="8.0000"><time>2026-11-28T08:10:25Z</time></trkpt>
 </trkseg></trk></gpx>"""

TCX = b"""<?xml version="1.0"?>
<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">
 <Activities><Activity Sport="Biking"><Id>2026-11-29T09:00:00Z</Id>
  <Lap StartTime="2026-11-29T09:00:00Z"><TotalTimeSeconds>3600</TotalTimeSeconds><DistanceMeters>30000</DistanceMeters>
   <MaximumHeartRateBpm><Value>171</Value></MaximumHeartRateBpm>
   <Track><Trackpoint><Time>2026-11-29T09:00:00Z</Time><HeartRateBpm><Value>130</Value></HeartRateBpm></Trackpoint>
          <Trackpoint><Time>2026-11-29T09:30:00Z</Time><HeartRateBpm><Value>150</Value></HeartRateBpm></Trackpoint></Track>
  </Lap></Activity></Activities></TrainingCenterDatabase>"""


def test_gpx_and_tcx_files():
    g = activity_files.parse_file("lauf.gpx", GPX, SETTINGS)
    assert g["sport"] == "run" and g["duration"] == 45  # 20 s + 25 s, die Pause (9:40 min) zählt nicht
    assert 300 <= g["distance"] <= 360 and g["metrics"]["avg_hr"] == 145
    t = activity_files.parse_file("rad.tcx", TCX, SETTINGS)
    assert (t["sport"], t["duration"], t["distance"]) == ("ride", 3600, 30000)
    assert t["metrics"]["avg_hr"] == 140 and t["metrics"]["max_hr"] == 171
    assert activity_files.parse_file("rad.tcx", TCX, SETTINGS, sport="row")["sport"] == "row"


def test_upload_and_manual_entry_via_api():
    client = TestClient(app)
    r = client.post("/api/activities/file?name=lauf.gpx", content=GPX)
    assert r.status_code == 200 and db.get_activity(r.json()["id"])["sport"] == "run"
    assert client.post("/api/activities/file?name=bild.png", content=b"x").status_code == 400
    assert client.post("/api/activities/file?name=kaputt.fit", content=b"keine fit-datei").status_code == 400
    # gelöscht und bewusst erneut hochgeladen → wieder da
    client.delete(f"/api/activities/{r.json()['id']}")
    assert client.post("/api/activities/file?name=lauf.gpx", content=GPX).status_code == 200
    assert db.get_activity(r.json()["id"])

    m = client.post("/api/activities/manual", json={"date": "2026-11-27", "sport": "run", "minutes": 45, "km": 8,
                                                    "rpe": 4, "note": "locker"}).json()
    assert m["tss"] == round(0.75 * 0.7 ** 2 * 100, 1) and m["distance"] == 8000
    assert db.get_activity(m["id"])["feedback"] == {"rpe": 4, "note": "locker"}
    with_hr = client.post("/api/activities/manual", json={"date": "2026-11-27", "sport": "ride", "minutes": 60,
                                                          "avg_hr": 132}).json()
    # 132 von 153 bpm (Standard-LTHR Rad) = 86 % → Coggan-Pulsspalte ≈ 79 % FTP → 0,79² × 100 (früher (132/153)² = 74)
    assert with_hr["tss"] == 62.6
    assert client.post("/api/activities/manual", json={"date": "2026-11-27", "sport": "run", "minutes": 0}).status_code == 422


def test_intervals_credentials_from_settings(monkeypatch):
    monkeypatch.setattr(intervals.config, "INTERVALS_API_KEY", "")
    monkeypatch.setattr(intervals.config, "INTERVALS_ATHLETE_ID", "")
    assert not intervals.is_connected({})
    assert intervals.is_connected({"intervals_api_key": "k", "intervals_athlete_id": "i1"})
    calls = []
    monkeypatch.setattr(intervals, "import_activities", lambda s, days: calls.append(s) or [])
    client = TestClient(app)
    saved = client.post("/api/setup/intervals", json={"api_key": " k ", "athlete_id": "i1"}).json()
    assert saved["intervals_api_key"] == "k" and calls[0]["intervals_athlete_id"] == "i1"
    assert client.get("/api/status").json()["intervals"] is True


def test_gpx_with_mixed_time_zones():
    mixed = GPX.replace(b"2026-11-28T08:00:20Z", b"2026-11-28T08:00:20")  # ein Punkt ohne Zeitzone
    assert activity_files.parse_file("lauf.gpx", mixed, SETTINGS)["duration"] > 0


def test_file_with_two_points_at_the_same_second():
    """TCX-Runden wiederholen den Punkt an der Grenze – mal mit, mal ohne Tempo bzw. Watt."""
    from datetime import datetime, timedelta

    t = datetime(2026, 11, 28, 8)
    stream = activity_files._stream([(t, 120.0, None, None), (t, 120.0, None, 3.0), (t + timedelta(seconds=1), 121.0, None, 3.0)])
    assert stream["t"] == [0, 0, 1] and stream["speed"] == [None, 3.0, 3.0]
