"""Kraft: Belastung nach Anstrengung, Gewichte merken und steigern, Dehnen auf der Garmin-Uhr, Schwimm-Wettkämpfe."""
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import db, periodization, races, services, strength, templates, zones
from app.main import app
from app.sync import garmin
from app.workouts import estimate_tss, flatten

from helpers import SETTINGS

TODAY = date.today()


def session(days_ago: int, weight, rpe=None, reps=10, status="done", name="Goblet-Kniebeuge", **kw) -> dict:
    ex = {"name": name, "reps": reps, **({"weight": weight} if weight else {})}
    return db.save_workout({"date": (TODAY - timedelta(days=days_ago)).isoformat(), "sport": "strength", "name": "Kraft",
                            "status": status, "rpe": rpe, "steps": [{"kind": "steady", "duration": 3600, "low": 0, "high": 0}],
                            "circuit": {"work": 45, "rest": 45, "rounds": 3, "round_rest": 120, "exercises": [ex]}, **kw})


def recorded(days_ago: int, rpe=None, sport="strength", source="pauschal", tss=40.0, id_="garmin:1"):
    db.upsert_activities([{"id": id_, "date": (TODAY - timedelta(days=days_ago)).isoformat(), "sport": sport, "name": "Kraft",
                           "duration": 3600, "tss": tss, "distance": 0, "metrics": {"tss_source": source}}])
    if rpe is not None:
        db.save_feedback(id_, {"rpe": rpe})


def load_of(id_="garmin:1") -> float:
    return db.get_activity(id_)["tss"]


def test_strength_load_follows_effort():
    hour = lambda rpe, sport="strength": zones.activity_tss(sport, 3600, SETTINGS, rpe=rpe)  # noqa: E731
    assert [hour(x)[0] for x in (None, 3, 6, 9, 10)] == [40, 20, 40, 60, 66.7]
    assert hour(0)[0] > 0 and hour(None)[1] == "pauschal" and hour(8)[1] == "rpe"
    assert hour(9, "mobility") == (10, "pauschal")  # Dehnen bleibt gleich
    w = {"sport": "strength", "steps": [{"kind": "steady", "duration": 3600, "low": 0, "high": 0}], "rpe": 9}
    assert estimate_tss({**w, "status": "planned"}) == 40 and estimate_tss({**w, "status": "done"}) == 60


def test_recorded_strength_uses_feedback_or_the_workout_of_the_day():
    recorded(3)
    assert load_of() == 40
    done = session(3, None, rpe=9)          # Anstrengung steht nur im Workout (Timer), die Uhr hat mitgeschrieben
    assert load_of() == 60
    db.save_feedback("garmin:1", {"rpe": 3})  # eigenes Feedback geht vor
    assert load_of() == 20
    db.save_feedback("garmin:1", {})
    session(3, None, rpe=3)                   # zwei Krafteinheiten am Tag: nicht raten
    assert load_of() == 40
    db.delete_workout(done["id"])
    recorded(3, rpe=9, source="garmin", tss=55.0, id_="garmin:2")  # gemessene Belastung bleibt
    recorded(3, rpe=9, sport="mobility", tss=10.0, id_="garmin:3")
    assert load_of("garmin:2") == 55 and load_of("garmin:3") == 10


def test_weights_are_remembered_and_raised_when_easy():
    entry = lambda weight, rpe, reps=10: {"date": "2026-01-01", "weight": weight, "reps": reps, "rpe": rpe}  # noqa: E731
    up = lambda *e: strength.next_weight([entry(*x) for x in e])  # noqa: E731
    assert up((20, 6), (20, 7)) == 21 and up((40, 5), (40, 6)) == 42.5 and up((8, 5), (8, 5)) == 8.5 and up((120, 5), (120, 5)) == 125
    for same in ([(20, 6)], [(20, 8), (20, 6)], [(20, 6), (20, 8)], [(18, 6), (20, 6)], [(20, None), (20, 6)], [(20, 6, 8), (20, 6, 10)]):
        assert up(*same) == 20, same
    for kg in (5, 9.5, 10, 24, 25, 99, 100, 200):  # ACSM: 2–10 % mehr
        assert 1.02 <= up((kg, 5), (kg, 5)) / kg <= 1.101

    session(9, 20, rpe=6)
    session(6, 20, rpe=6, name="Goblet Kniebeugen")            # anders geschrieben, dieselbe Übung
    session(4, 50, status="planned")                            # geplant und nie gemacht
    session(-2, 60, status="planned")
    session(3, None, rpe=5)                                     # ohne Gewicht
    item, = services.lifts()
    assert [e["weight"] for e in item["entries"]] == [20, 20] and item["next"] == 21 and item["garmin"] == "SQUAT/GOBLET_SQUAT"
    session(2, 22, status="planned")                            # von der Uhr aufgezeichnet = gemacht, mit deren Anstrengung
    recorded(2, rpe=8)
    assert services.lifts()[0]["entries"][-1] == {"date": (TODAY - timedelta(days=2)).isoformat(), "weight": 22.0, "reps": 10, "rpe": 8}


def test_templates_and_suggestions_bring_the_last_weight(monkeypatch):
    client = TestClient(app)
    first = lambda w: w["circuit"]["exercises"][0]  # noqa: E731
    assert "weight" not in first(client.get("/api/templates/kraft_a?sport=strength&minutes=45").json())
    session(9, 20, rpe=6)
    session(6, 20, rpe=6)
    kraft = client.get("/api/templates/kraft_a?sport=strength&minutes=45").json()
    assert first(kraft)["weight"] == 21 and "weight" not in kraft["circuit"]["exercises"][1]
    assert client.get("/api/lifts").json()[0]["next"] == 21
    assert client.get("/api/templates/mobility?sport=mobility&minutes=20").status_code == 200

    db.save_settings({"main_sport": "strength", "week_pattern": {d: [{"type": "hard", "sport": "strength"}] for d in
                      ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}, "goal_date": "", "week_hours": 6, "cycle_start": ""})
    for recovery, weight in ((False, 21), (True, 20)):  # Entlastungswoche: nicht steigern
        info = periodization.week_info
        monkeypatch.setattr(services.periodization, "week_info", lambda s, d: {**info(s, d), "recovery": recovery})
        days = [d for d in services.recommendations(4)["days"] if d["kind"] == "kraft_a"]
        assert days and all(first(d["workout"])["weight"] == weight for d in days)
        assert any("Mehr Gewicht" in r for r in days[0]["reasons"]) is not recovery
        monkeypatch.undo()
    assert "Goblet-Kniebeuge 20 kg × 10 (RPE 6)" in services.plan_brief("", 1, None)[0]
    assert client.get("/api/insights").json()["lifts"][0]["name"] == "Goblet-Kniebeuge"


@pytest.mark.parametrize("weekdays", [("mon", "wed", "fri"), ("sun",), ("tue", "thu", "sat", "sun"), ("mon", "tue", "wed", "thu", "fri", "sat", "sun")])
def test_strength_a_and_b_always_alternate(weekdays):
    from app import recommend
    s = {**SETTINGS, "week_pattern": {d: [{"type": "hard", "sport": "strength"}] for d in weekdays}}
    kinds = [k for i in range(60) if (k := recommend._strength_kind(s, date(2026, 12, 1) + timedelta(days=i))) != "stabi"]
    assert len(kinds) >= 8 and all(a != b for a, b in zip(kinds, kinds[1:]))


def test_stretching_reaches_the_watch_with_every_exercise():
    w = templates.build("mobility", "mobility", 25)
    out = garmin.to_garmin_json(w, SETTINGS)["workoutSegments"][0]
    group, = out["workoutSteps"]
    names = [s["description"] for s in group["workoutSteps"] if s["stepType"]["stepTypeKey"] == "interval"]
    assert names == templates.MOBILITY_EXERCISES and group["numberOfIterations"] == w["circuit"]["rounds"]
    assert out["sportType"]["sportTypeKey"] == "other" and not any("category" in s for s in group["workoutSteps"])
    # Wiederholungen: weiter mit der Runden-Taste, die Zahl steht in der Notiz; Aufwärmen bleibt davor
    own = {"sport": "mobility", "name": "Yoga", "steps": [{"kind": "warmup", "duration": 300, "low": 0, "high": 0}],
           "circuit": {"work": 30, "rest": 10, "rounds": 1, "round_rest": 0, "exercises": [{"name": "Katze-Kuh", "reps": 12}, "Plank"]}}
    warmup, group = garmin.to_garmin_json(own, SETTINGS)["workoutSegments"][0]["workoutSteps"]
    cat, plank = [s for s in group["workoutSteps"] if s["stepType"]["stepTypeKey"] == "interval"]
    assert warmup["endConditionValue"] == 300 and cat["description"] == "Katze-Kuh · 12 Wdh"
    assert cat["endCondition"]["conditionTypeKey"] == "lap.button" and (plank["description"], plank["endConditionValue"]) == ("Plank", 30)
    # viele Übungen: nie mehr als 50 Schritte, die Dauer bleibt
    many = {**own, "circuit": {**own["circuit"], "exercises": [{"name": f"Übung {i}"} for i in range(30)]}}
    steps = garmin.circuit_steps(many)
    assert sum(1 + len(s.get("steps", [])) for s in steps) <= garmin.MAX_STEPS
    assert sum(s["duration"] for s in flatten(steps)) == 300 + 30 * 40
    # ohne Übungen wie bisher nur die Dauer
    plain = {"sport": "mobility", "name": "Yoga", "steps": [{"kind": "steady", "duration": 1200, "low": 0, "high": 0}]}
    step, = garmin.to_garmin_json(plain, SETTINGS)["workoutSegments"][0]["workoutSteps"]
    assert step["endConditionValue"] == 1200


@pytest.mark.parametrize("race_type", [k for k, d in races.DISTANCES.items() if d.group == "swim"])
def test_swim_races_plan_taper_and_race_pace(race_type):
    s = {**SETTINGS, "main_sport": "swim", "race_type": race_type, "css": 100, "goal_date": "2027-06-20", "goal_name": "Seeschwimmen",
         "week_pattern": db.DEFAULT_PATTERNS["swim"], "week_hours": 6}
    lo, hi = zones.race_range("swim", race_type, s)
    seconds = zones.race_seconds(race_type, s)["swim"]
    assert 88 <= lo < hi <= 108 and seconds == pytest.approx(zones.RACE_METERS[race_type]["swim"] / ((lo + hi) / 200))
    w = templates.build("race_pace", "swim", 60, s)
    block = next(x for x in w["steps"] if x["kind"] == "repeat")
    assert (block["steps"][0]["low"], block["steps"][0]["high"]) == (lo, hi)
    assert block["count"] * block["steps"][0]["duration"] <= seconds  # nie länger als das Rennen selbst
    assert periodization.week_info(s, date(2027, 6, 15))["block"] == "taper"
    assert races.is_long(race_type, s) is (race_type == "swim_10k")
