"""Mehr als Triathlon: Schwerpunkt-Sportart, Rudern, Wettkampfarten, Vorschläge abschaltbar, Aktivitäten ohne Garmin
(FIT/GPX/TCX-Dateien, von Hand), intervals.icu-Zugang aus den Einstellungen."""
import sqlite3
import struct
from datetime import date, datetime, timedelta, timezone

import pytest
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
    assert set(meta["default_patterns"]) == set(meta["main_sports"]) == {"triathlon", "run", "ride", "row", "swim", "strength"}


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


def _fit(sport: int, sub_sport: int, start: datetime, seconds: int, meters: int, avg_hr: int, laps=(), points=()) -> bytes:
    """Minimale FIT-Datei (Felder und Typen laut FIT-Profil): eine session, dazu laps [(ab Sekunde, Dauer, Meter, Puls, Watt)]
    und points [(Sekunde, Meter, Puls, Watt, Kadenz)]."""
    at = lambda s: int((start - datetime(1989, 12, 31, tzinfo=timezone.utc)).total_seconds()) + s  # noqa: E731

    def message(number: int, fields: list[tuple]) -> bytes:  # (Feld, Bytes, Wert)
        base = {1: 0x02, 2: 0x84, 4: 0x86}
        return (bytes([0x40, 0, 0]) + struct.pack("<HB", number, len(fields)) + b"".join(bytes([f, size, base[size]]) for f, size, _ in fields)
                + bytes([0x00]) + b"".join(struct.pack({1: "<B", 2: "<H", 4: "<I"}[size], v) for _, size, v in fields))

    body = b"".join(message(20, [(253, 4, at(s)), (5, 4, m * 100), (3, 1, hr), (7, 2, w), (4, 1, rpm)]) for s, m, hr, w, rpm in points)
    body += b"".join(message(19, [(253, 4, at(s + n)), (2, 4, at(s)), (7, 4, n * 1000), (8, 4, n * 1000), (9, 4, m * 100), (15, 1, hr),
                                  (19, 2, w)]) for s, n, m, hr, w in laps)
    body += message(18, [(253, 4, at(seconds)), (2, 4, at(0)), (5, 1, sport), (6, 1, sub_sport), (7, 4, seconds * 1000),
                         (8, 4, seconds * 1000), (9, 4, meters * 100), (16, 1, avg_hr)])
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


def test_laps_and_recording_of_a_file_are_kept():
    start = datetime(2026, 11, 28, 7, 30, tzinfo=timezone.utc)
    points = [(s, s * 10, 150, 0 if s % 4 == 0 else 280, 90) for s in range(1201)]  # 20 min, 36 km/h, ein Viertel der Zeit rollen
    client = TestClient(app)
    upload = lambda name, data: client.post(f"/api/activities/file?name={name}", content=data).json()["id"]  # noqa: E731

    ride = upload("rad.fit", _fit(2, 0, start, 1200, 12000, 150, [(0, 500, 5000, 148, 210), (500, 700, 7000, 152, 215)], points))
    res = client.get(f"/api/activities/{ride}/laps").json()
    assert res["source"] == "laps" and [(s["duration"], s["distance"], s["hr"], s["power"]) for s in res["segments"]] == [
        (500, 5000, 148, 210), (700, 7000, 152, 215)]
    mmp = db.get_activity(ride)["metrics"]["mmp"]
    assert mmp["1"] == 280 and mmp["1200"] == 210  # zählt für Leistungskurve und Rekorde

    single = upload("rad2.fit", _fit(2, 0, start + timedelta(days=1), 1200, 12000, 150, [(0, 1200, 12000, 150, 210)], points))
    res = client.get(f"/api/activities/{single}/laps").json()
    assert res["source"] == "splits" and [s["to"] for s in res["segments"]] == [5000, 10000, 12000]
    assert res["segments"][0]["power"] == pytest.approx(210, abs=2)  # Rollen zählt mit

    run = upload("lauf.fit", _fit(1, 0, start + timedelta(days=2), 1200, 12000, 150, [], points))
    assert client.get(f"/api/activities/{run}/laps").json()["segments"][0]["cadence"] == 180  # FIT zählt nur ein Bein
    # vor diesem Stand hochgeladen: keine Runden, aber ein Hinweis
    db.upsert_activities([{"id": "file:alt", "date": "2026-11-01", "sport": "run", "name": "Lauf", "duration": 60, "tss": 1, "distance": 1}])
    assert "noch einmal hoch" in client.get("/api/activities/file:alt/laps").json()["message"]


def test_route_of_files_and_garmin(monkeypatch):
    client = TestClient(app)
    points = lambda id_: client.get(f"/api/activities/{id_}/route").json()["points"]  # noqa: E731
    gpx = client.post("/api/activities/file?name=lauf.gpx", content=GPX).json()["id"]
    assert points(gpx) == [[50.0, 8.0, None, 0], [50.001, 8.0, None, 111], [50.002, 8.0, None, 222], [50.003, 8.0, None, 334]]
    tcx = client.post("/api/activities/file?name=rad.tcx", content=TCX).json()["id"]
    assert points(tcx) == []  # ohne Positionen

    n, calls = 1999, []
    raw = {"metricDescriptors": [{"key": k, "metricsIndex": i} for i, k in enumerate(("directLatitude", "directLongitude", "directElevation", "sumDistance"))],
           "activityDetailMetrics": [{"metrics": [None if i == 0 else 50 + i / 1e4, 8.0, 100 + i % 7, 90_000 + i * 11.1]} for i in range(n)]}

    class Garmin:
        def get_activity_details(self, activity_id, maxchart):
            calls.append(activity_id)
            return raw if activity_id == "5" else {"metricDescriptors": [], "activityDetailMetrics": []}

    monkeypatch.setattr(garmin, "client", Garmin)
    monkeypatch.setattr(garmin, "is_connected", lambda: True)
    run = {"date": "2026-11-28", "sport": "run", "name": "Kuckuckshausen Laufen", "duration": 60, "tss": 1, "distance": 1}
    db.upsert_activities([{**run, "id": "garmin:5"}, {**run, "id": "garmin:6"}, {**run, "id": "garmin:7", "metrics": {"indoor": True}}])
    got = points("garmin:5")
    assert len(got) <= 801 and got[0] == [50.0001, 8.0, 101, 0] and got[-1][3] == round((n - 2) * 11.1)  # zählt ab dem eigenen Start
    assert points("garmin:5") == got and points("garmin:6") == points("garmin:6") == [] and points("garmin:7") == []
    assert calls == ["5", "6"]  # gemerkt, und für die Rolle gar nicht erst gefragt
    client.delete("/api/activities/garmin:5")
    assert db.get_cache("route:garmin:5") is None
    assert client.get("/api/activities/garmin:5/route").status_code == 404


def test_long_recordings_are_thinned():
    n = 5000
    stream = {"t": [float(i) for i in range(n)], "distance": [float(i) for i in range(n)], "power": [i % 2 * 200 for i in range(n)],
              "hr": [150 if i % 3 else None for i in range(n)]}
    small = activity_files.thin(stream)
    assert {len(v) for v in small.values()} == {1668} and small["t"][-1] == n - 1 and small["t"][1] == 3
    assert set(small["hr"][:-1]) == {150} and sum(small["power"][:-1]) / 1667 == pytest.approx(100, abs=1)


def test_own_name_survives_the_next_import():
    a = {"id": "garmin:1", "date": "2026-11-28", "sport": "run", "name": "Kuckuckshausen Laufen", "duration": 60, "tss": 1, "distance": 1}
    db.upsert_activities([a])
    client = TestClient(app)
    put = lambda **body: client.put("/api/activities/garmin:1/feedback", json=body)  # noqa: E731
    put(rpe=5, name="  Volkslauf ")
    db.upsert_activities([a])
    assert db.get_activity("garmin:1")["name"] == "Volkslauf"
    put(rpe=6)  # z. B. Claude ändert nur die Anstrengung
    assert db.get_activity("garmin:1")["name"] == "Volkslauf"
    put(name="")
    assert db.get_activity("garmin:1")["name"] == "Kuckuckshausen Laufen" and db.get_feedback("garmin:1") == {}
    assert put(name="x" * 121).status_code == 422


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
    t = datetime(2026, 11, 28, 8)
    stream = activity_files._stream([{"time": t, "hr": 120.0}, {"time": t, "hr": 120.0, "speed": 3.0},
                                     {"time": t + timedelta(seconds=1), "hr": 121.0, "speed": 3.0}])
    assert stream["t"] == [0, 0, 1] and stream["speed"] == [None, 3.0, 3.0]


def test_strength_and_stretching_as_main_sport():
    """Kraft & Fitness: Die Wochenstunden gehen in Kraft und Dehnen, alles mit Übungen, Kraft A und B im Wechsel."""
    from app import plan_prompt, recommend, templates
    from app.workouts import total_duration
    s = {**SETTINGS, "main_sport": "strength", "goal_date": "", "week_hours": 4, "recovery_every": 0,
         "week_pattern": db.DEFAULT_PATTERNS["strength"]}
    days = recommend.plan_days(s, date(2027, 1, 11), {"ctl": 15, "atl": 15}, [], [], {}, 14)
    planned = [d for d in days if d.get("workout")]
    assert [d["kind"] for d in planned if d["sport"] == "strength"] == ["kraft_a", "kraft_b"] * 3 or \
        [d["kind"] for d in planned if d["sport"] == "strength"] == ["kraft_b", "kraft_a"] * 3
    assert all(d["workout"]["circuit"]["exercises"] for d in planned)
    assert sum(total_duration(d["workout"]["steps"]) for d in planned) / 3600 == pytest.approx(8, rel=0.15)
    rest = [d["date"] for d in days if d["kind"] == "rest"]
    assert rest == ["2027-01-14", "2027-01-17", "2027-01-21", "2027-01-24"]  # Dehnen ist hier Training, kein Ruhetag
    for kind in templates.CIRCUITS:  # die Übungen füllen die gewünschte Dauer
        lo, hi = templates.limits(kind, "")
        for minutes in (max(lo, 25), 45, hi):
            w = templates.build(kind, "strength", minutes)
            assert abs(total_duration(w["steps"]) / 60 - minutes) <= 8 and w["circuit"]["work"] in range(40, 91)

    text = plan_prompt.build(s, date(2027, 1, 11), 2, [], default_pattern=s["week_pattern"])
    assert "Kraft- und Fitnesstrainer" in text and "kraft_a" in text
    assert not any(x in text for x in ("LTHR Laufen", "Zonen ", "ftp_20", "% bedeutet"))
    mixed = {**s, "week_pattern": {**s["week_pattern"], "sun": [{"type": "easy", "sport": "row"}]}}
    assert "Zonen Rudern" in plan_prompt.build(mixed, date(2027, 1, 11), 2, [])


def test_estimates_differ_by_sex_and_manual_sessions_use_their_own_sport():
    from app import zones
    man, woman, unknown = (zones.estimate_thresholds(1990, x, "fortgeschritten", 65, 2026) for x in ("m", "f", ""))
    for key in ("threshold_pace", "css", "row_pace"):
        assert man[key] < unknown[key] < woman[key] <= man[key] * 1.12
    s = {**SETTINGS, "lthr_run": 160, "lthr_row": 150}

    def hard(sport, **kw):
        tss, source = zones.activity_tss(sport, 3600, s, **kw)
        return zones.activity_hard({"sport": sport, "duration": 3600, "tss": tss, "metrics": {"tss_source": source}})
    # Ø-Puls: hart ab Z4 der Sportart (95 % LTHR), Anstrengung ab 8; Kraft zählt nie als harte Ausdauereinheit
    assert [hard("run", avg_hr=x) for x in (135, 148, 154)] == [False, False, True]
    assert [hard("row", avg_hr=x) for x in (125, 138, 145)] == [False, False, True]
    assert [hard("run", rpe=x) for x in (4, 7, 8)] == [False, False, True] and not hard("strength", rpe=9)


def test_week_rhythm_without_race_survives_a_year_with_53_weeks():
    from app import periodization
    s = {**SETTINGS, "goal_date": "", "cycle_start": "", "recovery_every": 4}
    weeks = [periodization.week_info(s, date(2026, 12, 14) + timedelta(weeks=i))["cycle_week"] for i in range(5)]
    assert weeks == [3, 4, 1, 2, 3]
