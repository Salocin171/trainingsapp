"""Langzeit-Auswertungen: Fitness-Verlauf mit Prognose, Umfang, Jahresvergleich, Bestleistungen (app/reports.py)."""
from datetime import date, timedelta

from app import db, reports
from app.load import compute_series, daily_tss
from app.workouts import step


def act(day: str, sport: str = "run", seconds: int = 3600, meters: float = 10000, tss: float = 60, **metrics) -> dict:
    return {"id": f"x:{day}:{sport}:{seconds}", "date": day, "sport": sport, "name": f"{sport} {day}",
            "duration": seconds, "distance": meters, "tss": tss, "metrics": metrics}


def test_fitness_chart_projects_planned_workouts_to_race_day():
    today = date(2026, 12, 4)
    tss = {(today - timedelta(days=i)).isoformat(): 80.0 for i in range(1, 60)}
    planned = {"2026-12-06": 100.0, "2026-12-08": 50.0, "2026-11-30": 999.0}  # Vergangenheit zählt nicht als Plan
    races = [{"name": "Crosslauf", "date": "2026-12-20", "priority": "B"},
             {"name": "Alt", "date": "2026-11-01", "priority": "C"},
             {"name": "Vor der ersten Einheit", "date": "2026-01-01", "priority": "C"}]
    chart = reports.fitness_chart(tss, planned, races, today)
    series = chart["series"]
    assert series[0]["date"] == "2026-10-06" and series[-1]["date"] == "2026-12-20"  # bis zum Wettkampf
    assert not any(p["forecast"] for p in series if p["date"] <= "2026-12-04")
    assert all(p["forecast"] for p in series if p["date"] > "2026-12-04")
    assert chart["planned_until"] == "2026-12-08" and chart["planned_tss"] == 150
    # gleiche Rechnung wie die Seitenleiste (load.compute_series) – Prognose = Plan-TSS an den Tagen eintragen
    expected = compute_series({**tss, "2026-12-06": 100.0, "2026-12-08": 50.0}, date(2026, 10, 6), date(2026, 12, 20))
    assert [p["ctl"] for p in series] == [p["ctl"] for p in expected]
    race = {r["name"]: r for r in chart["races"]}
    assert race["Crosslauf"]["forecast"] and race["Crosslauf"]["tsb"] == expected[-1]["tsb"]
    assert race["Crosslauf"]["tsb"] > 25 and race["Crosslauf"]["form"].startswith("Sehr frisch")  # 12 Tage Ruhe
    assert race["Alt"]["forecast"] is False and "Vor der ersten Einheit" not in race
    assert chart["ramp"] is not None and chart["peak"]["date"] <= "2026-12-04"


def test_fitness_chart_current_ignores_workouts_still_planned_today():
    today = date(2026, 12, 4)
    tss = {"2026-12-01": 100.0, "2026-12-04": 50.0}
    chart = reports.fitness_chart(tss, {"2026-12-04": 80.0}, [], today)
    actual = compute_series(tss, today, today)[-1]
    assert chart["current"]["ctl"] == actual["ctl"] and chart["series"][-1]["ctl"] > actual["ctl"]
    assert chart["series"][-1]["tss"] == 130 and chart["series"][-1]["planned"] == 80


def test_fitness_chart_without_data_is_a_single_day():
    chart = reports.fitness_chart({}, {}, [], date(2026, 12, 4))
    assert [p["date"] for p in chart["series"]] == ["2026-12-04"]
    assert chart["peak"] is None and chart["planned_until"] is None and chart["races"] == []
    assert reports.fitness_chart({}, {"2026-12-06": 50.0}, [], date(2026, 12, 4))["series"][-1]["date"] == "2026-12-06"  # Geplantes


def test_planned_tss_skips_done_and_past_workouts():
    today = date(2026, 12, 4)
    w = {"sport": "ride", "target": "power", "steps": [step("steady", 60, 75)]}
    workouts = [{**w, "date": "2026-12-05", "status": "planned"}, {**w, "date": "2026-12-06", "status": "done"},
                {**w, "date": "2026-12-03", "status": "planned"}]
    assert reports.planned_tss(workouts, today) == {"2026-12-05": 56.2}


def test_done_items_count_manual_workouts_only_without_activity():
    acts = [act("2026-12-01", "run")]
    workouts = [{"date": "2026-12-01", "sport": "run", "status": "done", "steps": [step("steady", 30, 70)]},
                {"date": "2026-12-02", "sport": "strength", "status": "done", "actual_tss": 25, "steps": [step("steady", 40, 50)]},
                {"date": "2026-12-03", "sport": "ride", "status": "planned", "steps": [step("steady", 60, 70)]}]
    items = reports.done_items(acts, workouts)
    assert [(i["date"], i["sport"], i["seconds"], i["tss"]) for i in items] == [
        ("2026-12-01", "run", 3600, 60.0), ("2026-12-02", "strength", 2400, 25.0)]


def test_daily_tss_counts_manual_workouts_once():
    acts = [act("2026-12-01", "run")]
    done = {"status": "done", "target": "power", "steps": [step("steady", 60, 75)]}
    workouts = [{**done, "date": "2026-12-01", "sport": "run", "actual_tss": 70},   # dieselbe Einheit wie die Aktivität
                {**done, "date": "2026-12-02", "sport": "ride", "actual_tss": 80},
                {**done, "date": "2026-12-03", "sport": "ride"},                    # nur abgehakt: geschätzt
                {**done, "date": "2026-12-04", "sport": "ride", "status": "planned"}]
    assert {d: round(v, 1) for d, v in daily_tss(acts, workouts).items()} == {
        "2026-12-01": 60.0, "2026-12-02": 80.0, "2026-12-03": 56.2}


def test_periods_by_week_month_year():
    items = reports.done_items([act("2026-12-01", "run"), act("2026-12-03", "ride", 7200, 60000, 120),
                                act("2026-11-29", "run", 1800, 5000, 30), act("2025-06-01", "swim", 3600, 3000, 50)], [])
    today = date(2026, 12, 4)
    weeks = reports.periods(items, today, "week", 2)
    assert [(w["start"], w["label"], w["current"]) for w in weeks] == [("2026-11-23", "KW 48", False),
                                                                       ("2026-11-30", "KW 49", True)]
    assert weeks[1]["sports"] == {"run": {"seconds": 3600, "meters": 10000, "tss": 60, "count": 1},
                                  "ride": {"seconds": 7200, "meters": 60000, "tss": 120, "count": 1}}
    assert weeks[1]["total"]["seconds"] == 10800 and weeks[0]["total"]["count"] == 1
    months = reports.periods(items, today, "month", 13)
    assert months[0]["label"] == "Dez 25" and months[-1]["label"] == "Dez 26" and months[-1]["end"] == "2026-12-31"
    assert months[-2]["total"]["seconds"] == 1800
    years = reports.periods(items, today, "year", 2)
    assert [y["label"] for y in years] == ["2025", "2026"] and years[0]["sports"]["swim"]["meters"] == 3000


def test_year_compare_same_day_last_year():
    items = reports.done_items([act("2025-01-10", "run", 3600, 10000), act("2025-12-20", "run", 3600, 12000),
                                act("2026-01-05", "run", 1800, 6000), act("2026-02-01", "ride", 3600, 30000)], [])
    cmp_ = reports.year_compare(items, date(2026, 12, 4))
    assert cmp_["years"] == [2025, 2026] and list(cmp_["to_date"]) == ["all", "ride", "run"]
    assert cmp_["to_date"]["all"]["seconds"] == [3600, 5400]          # Vorjahr nur bis 4.12.
    assert cmp_["to_date"]["run"]["meters"] == [10000, 6000]


def test_year_compare_leap_day():
    cmp_ = reports.year_compare(reports.done_items([act("2023-02-28", "run")], []), date(2024, 2, 29))
    assert cmp_["to_date"]["all"]["seconds"] == [3600, 0]


def test_records_best_distances_and_power():
    acts = [act("2026-05-01", "run", 2900, 10300), act("2026-06-01", "run", 2700, 9900),      # 10 km in 2727 s
            act("2026-07-01", "run", 2400, 12000),                                            # zu lang für 10 km
            act("2026-08-01", "run", 1300, 5050, event_type="race"),
            act("2026-03-01", "ride", 7200, 70000, 150, mmp={"300": 330, "1200": 300}),
            act("2026-04-01", "ride", 3600, 35000, 70, mmp={"300": 350})]
    items = reports.done_items(acts, [])
    rec = reports.records(acts, items, [{"date": "2026-06-01", "ctl": 70.0}, {"date": "2026-09-01", "ctl": 60.0}])
    run = rec["sports"]["run"]
    ten = next(b for b in run["best_distances"] if b["label"] == "10 km")
    assert [e["date"] for e in ten["entries"]] == ["2026-06-01", "2026-05-01"]
    assert ten["entries"][0]["seconds"] == round(2700 * 10000 / 9900)
    five = next(b for b in run["best_distances"] if b["label"] == "5 km")
    assert five["entries"][0]["race"] is True
    assert run["farthest"][0]["meters"] == 12000 and run["longest"][0]["seconds"] == 2900
    power = {p["label"]: p["entries"][0]["watts"] for p in rec["sports"]["ride"]["power"]}
    assert power == {"5 min": 350, "20 min": 300}
    assert rec["peak_ctl"] == {"date": "2026-06-01", "ctl": 70.0}
    assert rec["best_week"]["hours"][0]["date"] == "2026-02-23"  # Woche mit der 2-h-Ausfahrt
    assert "swim" not in rec["sports"]
    assert reports.records(acts, items, [], since="2026-07-15")["sports"].keys() == {"run"}


def test_analysis_api_has_long_term_sections():
    from fastapi.testclient import TestClient
    from app.main import app

    today = date.today()
    db.upsert_activities([act((today - timedelta(days=i)).isoformat(), "run") for i in range(0, 40, 2)])
    db.save_workout({"date": (today + timedelta(days=3)).isoformat(), "sport": "run", "name": "Lang", "target": "pace",
                     "status": "planned", "steps": [step("steady", 90, 75)]})
    d = TestClient(app).get("/api/analysis").json()
    assert d["fitness"]["series"][-1]["forecast"] and d["fitness"]["planned_tss"] > 0
    assert d["volume"]["week"][-1]["current"] and len(d["volume"]["month"]) == 12
    assert d["records"]["all"]["sports"]["run"]["longest"][0]["seconds"] == 3600
    assert d["year_compare"]["to_date"]["all"]["seconds"][1] > 0
