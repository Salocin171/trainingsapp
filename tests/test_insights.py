"""Analyse-Seite: Zeitraum, Dauer, Konstanz, Intensität, Schwelle, Bestwerte, Körper (app/insights.py)."""
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import db, insights, reports, services, zones
from app.main import app
from app.sync import TARGETS
from app.sync.garmin import parse_body, parse_stream
from app.sync.intervals import parse_body as parse_intervals_body

from helpers import SETTINGS
from test_reports import act

TODAY = date(2026, 12, 15)


# --- Zeitraum -------------------------------------------------------------------------------------------------------

def test_window_relative_months_and_days():
    assert insights.window("3m", "", "", TODAY) == (date(2026, 9, 16), TODAY)
    assert insights.window("1w", "", "", TODAY) == (date(2026, 12, 9), TODAY)
    assert insights.window("year", "", "", TODAY) == (date(2026, 1, 1), TODAY)
    assert insights.window("3m", "", "", date(2026, 5, 31))[0] == date(2026, 3, 1)  # 28.2. + 1 Tag
    assert insights.window("", "2026-02", "2026-02", TODAY) == (date(2026, 2, 1), date(2026, 2, 28))
    assert insights.window("", "2026-10", "2026-12", TODAY)[1] == TODAY  # nie in der Zukunft
    assert insights.window("", "2026-10-05", "2026-10-07", TODAY) == (date(2026, 10, 5), date(2026, 10, 7))
    for bad in (("", "2026-12-01", "2026-11-01"), ("", "2023-01", "2026-12"), ("99m", "", "")):
        with pytest.raises(ValueError):
            insights.window(*bad, TODAY)


def test_previous_period_has_the_same_length():
    assert insights.previous(date(2026, 9, 16), TODAY) == (date(2026, 6, 17), date(2026, 9, 15))


@pytest.mark.parametrize("unit, expected", [
    ("week", ["KW 38", "KW 39", "KW 40"]), ("month", ["Sep 26", "Okt 26"]), ("quarter", ["Q3 26", "Q4 26"])])
def test_buckets_are_cut_at_the_window(unit, expected):
    spans = insights.buckets(date(2026, 9, 16), date(2026, 10, 2), unit)
    assert [label for *_, label in spans] == expected
    assert spans[0][0] == date(2026, 9, 16) and spans[-1][1] == date(2026, 10, 2)
    assert all(b[0] - a[1] == timedelta(days=1) for a, b in zip(spans, spans[1:]))


# --- Dauer und Konstanz ---------------------------------------------------------------------------------------------

def items(*acts):
    return reports.done_items(list(acts), [])


def test_duration_totals_previous_period_and_years():
    data = items(act("2026-12-14", "run", 3600), act("2026-12-08", "ride", 7200), act("2026-12-07", "swim", 1800),
                 act("2025-12-10", "run", 600))
    d = insights.duration(data, date(2026, 12, 9), TODAY, "day")
    assert len(d["buckets"]) == 7 and d["units"] == 7
    assert d["total"]["seconds"] == 3600 and list(d["sports"]) == ["run"]
    assert d["previous"]["seconds"] == 9000  # 2. bis 8.12.
    assert d["buckets"][5]["total"]["seconds"] == 3600 and d["buckets"][5]["previous"]["seconds"] == 1800  # 14.12. gegen 7.12.
    lines = {line["key"]: line for line in d["running"]}
    assert set(lines) == {"current", "previous", "1"}  # 2024 ohne Daten fehlt
    assert lines["current"]["seconds"][-1] == 3600 and lines["1"]["seconds"] == [0, 600, 600, 600, 600, 600, 600]


def test_running_totals_compare_the_same_calendar_day_after_a_leap_day():
    data = items(act("2024-02-29", "run", 100), act("2024-03-01", "run", 1000))
    lines = {line["key"]: line for line in insights.duration(data, date(2025, 1, 1), date(2025, 3, 1), "week")["running"]}
    assert lines["1"]["end"] == "2024-03-01" and lines["1"]["seconds"][-2:] == [0, 1100]


def test_consistency_counts_days_pauses_and_weeks():
    # 1. bis 3.9., dann Pause bis 14.9., danach jede Woche ein Tag (zweimal am selben Tag zählt einmal)
    acts = [act(d) for d in ("2026-09-01", "2026-09-02", "2026-09-03", "2026-09-14", "2026-09-21", "2026-09-28")]
    c = insights.consistency(items(*acts, act("2026-09-28", "swim", 900)), date(2026, 9, 14), date(2026, 9, 30), 2026,
                             date(2026, 9, 30))
    assert c["of_year"] == {"from": "2026-09-01", "days": 30, "active": 6, "per_week": 1.4, "longest_pause": 10,
                            "longest_streak": 3}
    assert c["of_period"]["active"] == 3 and c["of_period"]["longest_pause"] == 6
    assert c["days"]["2026-09-28"] == {"run": 3600, "swim": 900} and c["sessions"] == 7 and c["years"] == [2026]


def test_consistency_without_data():
    c = insights.consistency([], date(2026, 9, 1), TODAY, 2026, TODAY)
    assert c["of_year"]["active"] == 0 and c["of_year"]["longest_pause"] == 0 and c["days"] == {}


def test_pause_counts_until_today_and_from_the_start_if_there_was_training_before():
    active = [date(2026, 1, 1), date(2026, 6, 10)]
    r = insights.regularity(active, date(2026, 6, 1), date(2026, 6, 30))
    assert r["longest_pause"] == 20 and r["days"] == 30


# --- Intensität -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("split, kind", [
    ((77, 11, 12), "pyramidal"), ((75, 5, 20), "polarized"), ((70, 20, 10), "pyramidal"), ((50, 40, 10), "threshold"),
    ((95, 3, 2), "base"), ((20, 10, 70), "high"), ((80, 0, 20), "polarized"), ((0, 0, 0), None)])
def test_distribution(split, kind):
    assert insights.distribution(*split) == kind


def test_intensity_by_heart_rate_power_and_pace():
    ride = {**act("2026-12-14", "ride"), "metrics": {"hr_zones": [600, 1800, 600, 300, 300], "zones_source": "own",
                                                     "signal_levels": {"easy": 2400, "moderate": 600, "hard": 600},
                                                     "signal_zones": [600, 1800, 600, 300, 300], "zone_check": {"fits": False}}}
    swim = {**act("2026-12-15", "swim"), "metrics": {"hr_zones": [0, 900, 0, 300, 0], "zones_source": "pace"}}
    stretch = {**act("2026-12-15", "mobility"), "metrics": {"hr_zones": [900, 0, 0, 0, 0], "zones_source": "device"}}
    out = insights.intensity([ride, swim, stretch], date(2026, 12, 9), TODAY, "day", {ride["id"]})
    assert out["hr"]["total"] == {"easy": 2400, "moderate": 600, "hard": 600} and list(out["hr"]["sports"]) == ["ride"]
    assert out["power"]["total"]["hard"] == 600 and out["pace"]["total"]["hard"] == 300
    assert out["hr"]["buckets"][5]["easy"] == 2400 and out["pace"]["buckets"][6]["easy"] == 900
    assert (out["sessions"], out["hard"], out["checked"], out["mismatch"]) == (2, 1, 1, 1)


# --- Schwelle und Puls je Tempo ---------------------------------------------------------------------------------------

def steady_run(day: str, pace: int, hr: int, minutes: int = 40):
    a = act(day, "run", minutes * 60, 8000)
    return a, {f"stream:{a['id']}": {"minutes": [[1000 / pace, hr]] * minutes}}


def runs(*args):
    acts, stats = [], {}
    for a, entry in (steady_run(*x) for x in args):
        acts.append(a)
        stats.update(entry)
    return acts, stats


def test_threshold_from_easy_and_hard_runs():
    # Schwelle 5:00/km bei LTHR 170: 100 % LTHR gehört im Zonenmodell zu 101 % Tempo
    pace = round(300 / 1.01)
    acts, stats = runs(*[(f"2026-12-{d:02d}", pace, 170) for d in (1, 5, 9, 13)])
    t = insights.threshold(acts, stats, "run", SETTINGS, date(2026, 12, 1), TODAY)
    last = t["points"][-1]
    assert last["date"] == "2026-12-15" and abs(last["value"] - 300) <= 2
    assert last["fast"] < last["value"] < last["slow"] and last["slow"] - last["fast"] < 15
    assert t["setting"] == 300 and t["tips"] == []
    assert [p["key"] for p in t["predictions"]] == ["5k", "10k", "half", "marathon"]
    assert t["predictions"][0]["pace"] < 300 < t["predictions"][3]["pace"]


def test_threshold_is_less_certain_far_from_threshold_and_says_so():
    acts, stats = runs(*[(f"2026-12-{d:02d}", 390, 142) for d in (1, 5, 9)])
    t = insights.threshold(acts, stats, "run", SETTINGS, date(2026, 12, 1), TODAY)
    assert t["points"][-1]["slow"] - t["points"][-1]["fast"] > 30
    assert "Eine Einheit nahe der Schwelle" in [tip["title"] for tip in t["tips"]]


def test_threshold_tips_when_the_setting_does_not_fit():
    acts, stats = runs(*[(f"2026-12-{d:02d}", 250, 170) for d in (1, 5, 9)])
    settings = {**SETTINGS, "threshold_meta": {}}
    t = insights.threshold(acts, stats, "run", settings, date(2026, 12, 1), TODAY)
    assert [tip["title"] for tip in t["tips"]] == ["Eingestellte Schwelle prüfen", "Schwellenpuls messen"]


def test_threshold_needs_three_sessions():
    acts, stats = runs(("2026-12-01", 300, 170), ("2026-12-05", 300, 170))
    assert insights.threshold(acts, stats, "run", SETTINGS, date(2026, 12, 1), TODAY) is None


def test_pulse_by_pace_compares_with_the_period_before():
    new = [(f"2026-12-{d:02d}", pace, hr) for d, pace, hr in ((9, 300, 165), (10, 330, 155), (11, 360, 145))]
    old = [(f"2026-12-{d:02d}", pace, hr + 5) for d, pace, hr in ((2, 300, 165), (3, 330, 155), (4, 360, 145))]
    acts, stats = runs(*new, *old)
    p = insights.pulse_by_pace(acts, stats, "run", date(2026, 12, 9), TODAY)
    assert [(c["x"], c["hr"]) for c in p["current"]] == [(300, 165), (330, 155), (360, 145)]
    assert p["delta"] == -5 and p["previous_end"] == "2026-12-08"


# --- Bestwerte ------------------------------------------------------------------------------------------------------

def test_best_segment_inside_a_longer_run():
    # 14 km: erst 6 km in 6:00/km, dann 5 km in 4:00/km, dann 3 km in 6:00/km; Messpunkt alle 10 s
    t, meters, d = [], [], 0.0
    for i in range(445):
        t.append(i * 10)
        meters.append(d)
        d += 10 * (1000 / 240 if 6000 <= d < 11000 else 1000 / 360)
    stats = zones.stream_stats({"t": t, "distance": meters, "speed": [3] * len(t)}, "run", weight=70)
    five = stats["bests"]["d"]["5000"]
    assert abs(five[0] - 1200) <= 12  # 5 km in 20 min
    assert five[zones.PRELOADS.index(400)] == five[0]  # die schnellen 5 km beginnen bei 420 kJ
    assert five[zones.PRELOADS.index(500)] > 1200 and five[zones.PRELOADS.index(1000)] is None
    assert "42195" not in stats["bests"]["d"]


def test_best_times_include_stops():
    t = [i * 10 for i in range(301)]
    meters = [x * 2.5 for x in t]
    clock = [x + (300 if x > 1500 else 0) for x in t]  # nach 25 min 5 min Pause (Uhr angehalten)
    moving = zones.stream_stats({"t": t, "distance": meters}, "run")["bests"]["d"]["5000"][0]
    honest = zones.stream_stats({"t": t, "distance": meters, "elapsed": clock}, "run")["bests"]["d"]["5000"][0]
    assert moving == 2000 and honest == 2300


def test_gps_jump_is_no_record():
    t = [i * 10 for i in range(101)]
    meters = [x * 3 + (4500 if x >= 500 else 0) for x in t]
    assert zones.stream_stats({"t": t, "distance": meters}, "run")["bests"] == {}


def test_best_power_after_preload():
    # 1 h 200 W (720 kJ), dann 20 min 250 W – frisch zählen die 250 W, nach 600 kJ auch, nach 1000 kJ nichts mehr
    power = [200] * 3600 + [250] * 1200
    stats = zones.stream_stats({"t": list(range(len(power) + 1)), "power": [*power, 0]}, "ride")
    twenty = dict(zip(zones.PRELOADS, stats["bests"]["p"]["1200"]))
    assert twenty[0] == 250 and twenty[600] == 250 and twenty[1000] is None
    assert stats["power"]["1200"] == 250


def test_bests_prefer_segments_and_fall_back_to_whole_sessions():
    long_run, race = act("2026-12-01", "run", 5400, 15000), act("2026-12-05", "run", 2700, 10100)
    ride = {**act("2026-12-06", "ride", 3600, 30000), "metrics": {"mmp": {"300": 280, "1200": 240}}}
    stats = {f"stream:{long_run['id']}": {"bests": {"d": {"5000": [1500, 1500] + [None] * 8}}}}
    now = insights.bests([long_run, race, ride], stats, "2026-12-01", "2026-12-15")
    run = {d["label"]: d["best"] for d in now["run"]["distances"]}
    assert run["5 km"]["seconds"] == 1500 and run["5 km"]["segment"]
    assert run["10 km"]["seconds"] == 2673 and not run["10 km"]["segment"] and run["Marathon"] is None
    assert {p["label"]: p["best"] and p["best"]["watts"] for p in now["ride"]["power"]}["5 min"] == 280
    loaded = insights.bests([long_run, race, ride], stats, "2026-12-01", "2026-12-15", preload=100)
    assert loaded["run"]["distances"][0]["best"]["seconds"] == 1500 and loaded["run"]["distances"][1]["best"] is None
    assert loaded["ride"]["power"][2]["best"] is None


def test_marathon_measured_a_little_short_still_counts():
    race = act("2026-12-05", "run", 12000, 42000)
    stats = {f"stream:{race['id']}": {"bests": {"d": {"5000": [1400] + [None] * 9}}}}
    best = {d["label"]: d["best"] for d in insights.bests([race], stats, "2026-12-01", "2026-12-15")["run"]["distances"]}
    assert best["Marathon"]["seconds"] == 12056 and not best["Marathon"]["segment"] and best["5 km"]["segment"]


def test_swim_bests_from_laps():
    lap = lambda start, seconds, meters, stroke="Kraul": {"start": start, "duration": seconds, "distance": meters, "stroke": stroke}  # noqa: E731
    laps = [lap(0, 200, 200), {"start": 200, "duration": 30.0, "distance": 0.0, "kind": "rest"}, lap(230, 360, 400),
            lap(590, 150, 300, "Technik"), lap(740, 1100, 1100)]
    bests = zones.swim_bests(laps)["d"]
    assert bests["400"][0] == 360 and bests["400"][1] is None  # die 300 m Technik in 2:30 zählen nicht
    assert bests["1500"][0] == 1610  # 400 m und 1100 m samt der Technik dazwischen
    assert set(bests) == {"400", "1500"} and zones.swim_bests([])["d"] == {} and zones.swim_bests([lap(0, 100, 400)])["d"] == {}
    swim = act("2026-12-05", "swim", 1650, 1700)
    best = insights.bests([swim], {f"stream:{swim['id']}": {"bests": {"d": bests}}}, "2026-12-01", "2026-12-15")["swim"]["distances"]
    assert [d["best"] and (d["best"]["seconds"], d["best"]["segment"]) for d in best] == [(360, True), (1610, True), None, None]


def test_swims_loaded_earlier_get_their_bests_without_a_new_download(monkeypatch):
    db.upsert_activities([{**act(date.today().isoformat(), "swim", 700, 800), "id": "garmin:7"}])
    db.set_cache("stream:garmin:7", "2026-12-01T10:00", {"hr": {"130": 700}, "power": {}, "swim": [[360, 1.1]]})
    db.set_cache("laps:garmin:7", "2026-12-01T10:00", {"laps": [{"start": 0, "duration": 700, "distance": 800}]})
    monkeypatch.setattr(TARGETS["garmin"], "is_connected", lambda: True)
    monkeypatch.setattr(TARGETS["garmin"], "import_stream", lambda _: pytest.fail("nicht nötig"))
    assert services.fill_stream_stats() == 1 and services.fill_stream_stats() == 0
    entry = db.get_cache("stream:garmin:7")[1]
    assert entry["bests"]["d"]["400"][0] == 350 and entry["hr"] == {"130": 700}


def test_elapsed_time_comes_from_the_timestamps():
    raw = {"metricDescriptors": [{"key": k, "metricsIndex": i} for i, k in enumerate(("sumDuration", "directTimestamp", "sumDistance"))],
           "activityDetailMetrics": [{"metrics": m} for m in ([0, 1_000_000, 0], [10, 1_010_000, 30], [20, 1_080_000, 60])]}
    assert parse_stream(raw) == {"t": [0, 10, 20], "elapsed": [0, 10, 80], "distance": [0, 30, 60]}


# --- Körper ---------------------------------------------------------------------------------------------------------

def test_body_averages_per_bucket():
    wellness = {"2026-12-09": {"weight": 70.0, "sleep": 25200}, "2026-12-10": {"weight": 71.0}, "2026-12-08": {"weight": 72.0},
                "2026-12-11": {"readiness": 60}}
    b = insights.body(wellness, date(2026, 12, 9), TODAY, "week")
    assert b["weight"]["average"] == 70.5 and b["weight"]["previous"] == 72.0 and b["weight"]["days"] == 2
    assert [p["value"] for p in b["weight"]["points"]] == [70.5, None]  # KW 51 ohne Werte
    assert b["sleep"]["average"] == 25200 and "hrv" not in b


def test_parse_body_from_garmin_and_intervals():
    days = parse_body([{"calendarDate": "2026-12-01", "value": 48}],
                      [{"calendarDate": "2026-12-01", "values": {"totalSleepTimeInSeconds": 26000}}, {"calendarDate": None}],
                      [{"calendarDate": "2026-12-01", "lastNightAvg": 80, "status": "BALANCED"}, {"calendarDate": "2026-12-02", "lastNightAvg": None}],
                      {"dailyWeightSummaries": [{"summaryDate": "2026-12-02", "latestWeight": {"weight": 70350}},
                                                {"summaryDate": "2026-12-03", "allWeightMetrics": []}]})
    assert days == {"2026-12-01": {"resting_hr": 48, "sleep": 26000, "hrv": 80}, "2026-12-02": {"weight": 70.3}}
    assert parse_body(None, None, None, None) == {}
    assert parse_intervals_body([{"id": "2026-12-01", "weight": 70.4, "restingHR": 47, "hrv": None, "sleepSecs": 27000},
                                 {"id": "2026-12-02", "weight": None}]) == \
        {"2026-12-01": {"weight": 70.4, "resting_hr": 47, "sleep": 27000}}


def test_wellness_days_are_merged_not_replaced():
    db.upsert_wellness({"2026-12-01": {"readiness": 60, "hrv_status": "BALANCED"}})
    db.upsert_wellness({"2026-12-01": {"weight": 70.4, "readiness": None}})
    assert db.get_wellness("2026-12-01") == {"readiness": 60, "hrv_status": "BALANCED", "weight": 70.4}
    assert list(db.list_wellness()) == ["2026-12-01"]


def test_fill_body_loads_a_year_once_and_then_only_new_days(monkeypatch):
    calls = []

    def fake(settings, start, end):
        calls.append((start, end))
        return {end.isoformat(): {"weight": 70.0}}

    monkeypatch.setattr(TARGETS["garmin"], "import_body", fake)
    services.fill_body("garmin")
    today = date.today()
    assert calls[0][1] == today and calls[-1][0] == today - timedelta(days=services.BODY_DAYS)
    assert all(a[0] - b[1] == timedelta(days=1) for a, b in zip(calls, calls[1:]))  # lückenlos
    calls.clear()
    services.fill_body("garmin")
    assert calls == [(today - timedelta(days=services.BODY_OVERLAP), today)]


def test_fill_body_resumes_after_an_error(monkeypatch):
    seen = []

    def flaky(settings, start, end):
        seen.append(start)
        if len(seen) == 2:
            raise RuntimeError("zu viele Anfragen")
        return {}

    monkeypatch.setattr(TARGETS["garmin"], "import_body", flaky)
    services.fill_body("garmin")
    failed = seen[-1]
    services.fill_body("garmin")
    assert seen[3] == failed  # nach den neuesten Tagen geht es an der Fehlerstelle weiter


# --- Endpunkte ------------------------------------------------------------------------------------------------------

def test_insights_endpoint():
    client = TestClient(app)
    empty = client.get("/api/insights").json()
    assert empty["window"]["period"] == "3m" and empty["sports"] == {"available": [], "selected": []}
    assert empty["performance"] == {} and empty["body"] == {}
    today = date.today().isoformat()
    db.upsert_activities([act(today, "run"), act(today, "ride", 7200)])
    d = client.get("/api/insights?period=4w&unit=day&sports=run").json()
    assert d["sports"] == {"available": ["ride", "run"], "selected": ["run"]}
    assert d["duration"]["total"]["seconds"] == 3600 and len(d["duration"]["buckets"]) == 28
    assert client.get("/api/insights?period=12m&unit=day").json()["window"]["unit"] == "week"  # 365 Tagesbalken wären unlesbar
    assert client.get("/api/insights?period=abc").status_code == 400
    assert client.get("/api/insights?preload=123").status_code == 400
    assert client.get("/api/insights?first=gestern&last=heute").status_code == 422


def test_past_window_does_not_look_ahead():
    today = date.today()
    db.upsert_activities([act((today - timedelta(days=i)).isoformat(), tss=200 - i) for i in range(1, 121)])  # Fitness steigt
    day = lambda i: (today - timedelta(days=i)).isoformat()  # noqa: E731
    d = TestClient(app).get(f"/api/insights?first={day(90)}&last={day(60)}").json()
    assert d["records"]["peak_ctl"]["date"] == day(60) and d["records"]["sports"]["run"]["max_tss"][0]["date"] == day(60)


def test_forecast_fills_only_weeks_without_a_plan():
    monday, settings = date(2026, 12, 14), {**SETTINGS, "goal_date": "", "week_hours": 7, "recovery_every": 0}
    planned = {"2026-12-16": 50.0, "2026-12-31": 80.0}  # diese Woche und übernächste, dazwischen noch nichts
    days = services._season_tss(settings, planned, monday, "2027-01-04")
    assert sorted(days) == [f"2026-12-{d}" for d in range(21, 28)] + [f"2027-01-0{d}" for d in range(1, 5)]
    assert min(days.values()) > 0


def test_season_endpoint_runs_to_race_day():
    client = TestClient(app)
    today = date.today()
    race = today + timedelta(days=100)
    assert client.get("/api/season").json()["points"] == []
    db.save_settings({"goal_date": race.isoformat(), "goal_name": "Lauf in Kuckuckshausen", "race_type": "half", "week_hours": 8})
    db.upsert_activities([act((today - timedelta(days=i)).isoformat()) for i in range(1, 30)])
    s = client.get("/api/season").json()
    assert s["end"] == race.isoformat() and len(s["points"]) == 151 and s["blocks"][-1]["key"] == "taper"
    assert s["races"][-1]["name"] == "Lauf in Kuckuckshausen"
    assert s["points"][-20][0] > s["points"][60][0]  # ohne geplante Workouts zählt die Saisonplanung, keine Ruhetage
    fitness = client.get("/api/insights").json()["fitness"]  # Kopf und Fitness-Verlauf zeigen am Wettkampftag dasselbe
    assert [fitness["races"][-1][k] for k in ("ctl", "atl")] == s["points"][-1]
