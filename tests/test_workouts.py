"""Workout-Format, Dauer, TSS, Vorlagen und Zirkel-Timer."""
from datetime import date

import pytest

from app import db, templates
from app.sync import garmin
from app.workouts import estimate_tss, step, total_duration

from helpers import SETTINGS


def test_duration_and_tss(intervals_workout):
    assert total_duration(intervals_workout["steps"]) == 60 * 60
    # Eine Stunde konstant an der FTP = 100 TSS
    assert estimate_tss({"sport": "ride", "steps": [step("steady", 60, 100)]}) == 100


def test_build_for_tss_hits_target():
    w = templates.build_for_tss("endurance", "ride", 70)
    assert abs(estimate_tss(w) - 70) < 10


def test_steps_can_end_after_a_distance():
    from app import plan_import, services
    from app.sync import intervals, maccal
    from app.workouts import amount, estimate_distance, flatten

    s = {**SETTINGS, "threshold_pace": 240, "css": 100, "ftp": 250, "weight": 75}
    build = lambda sport, steps, **kw: plan_import.build_workout({"sport": sport, "steps": steps, **kw}, date(2026, 11, 3), s)  # noqa: E731
    run = build("run", "w10@72-82, 5x(i1km@100, r400mtr@80), c1500mtr@75", name="Schwelle 5×1 km")
    on, off = run["steps"][1]["steps"]
    assert (on["distance"], on["duration"], off["distance"], off["duration"]) == (1000, 240, 400, 120)  # 4:00/km, 80 % davon 5:00/km
    assert run["steps"][2]["duration"] == 480 and "distance" not in run["steps"][0]
    assert estimate_distance(run, s) == pytest.approx(5 * 1400 + 1500 + 600 / (240 / 0.77) * 1000, abs=2)
    assert [amount(x) for x in list(flatten(run["steps"]))[:3]] == ["10 min", "1000 m", "400 m"]
    # Puls: dieselbe Anstrengung über das Zonenmodell; ohne Ziel wie Grundlage; Schwimmen in Metern je CSS
    assert build("run", [{"kind": "steady", "km": 10, "low": 95, "target": "hr"}])["steps"][0]["duration"] == pytest.approx(10 * 240 / 0.95, abs=30)
    assert build("swim", "10x(i100mtr@100, r20s)")["steps"][0]["steps"][0]["duration"] == 100
    ride = build("bike", "s40km@72")["steps"][0]
    assert 4000 < ride["duration"] < 4800  # 180 W in der Ebene ≈ 32–34 km/h
    for bad in ("i5mtr@100", "i500km@70"):
        with pytest.raises(plan_import.PlanError, match="Strecke"):
            build("run", bad)
    with pytest.raises(plan_import.PlanError, match="Strecken gibt es nur"):
        build("strength", "i1km@0")

    j = garmin.to_garmin_json(run, s)["workoutSegments"][0]["workoutSteps"]
    assert (j[0]["endCondition"]["conditionTypeKey"], j[0]["endConditionValue"]) == ("time", 600)
    assert (j[1]["workoutSteps"][0]["endCondition"], j[1]["workoutSteps"][0]["endConditionValue"]) == ({"conditionTypeId": 3, "conditionTypeKey": "distance"}, 1000.0)
    text = intervals.to_text(run)
    assert "- 1km 100% Pace" in text and "- 400mtr 80% Pace" in text and "- 1500mtr" in text
    assert any("1000 m Intervall" in line for line in maccal.step_lines(run, run["steps"], s))
    # die geschätzte Dauer folgt beim Speichern den aktuellen Schwellen
    db.save_settings({"threshold_pace": 300})
    saved = services.store_workout({**run, "status": "planned"})["workout"]
    assert saved["steps"][1]["steps"][0]["duration"] == 300 and saved["steps"][1]["steps"][0]["distance"] == 1000


def test_circuit_settings(tmp_path):
    """Zirkel-Timer: Stabi-Vorlage bringt Übungen mit, Plan-Import prüft Grenzen, die API speichert den Zirkel."""
    from fastapi.testclient import TestClient
    from app import plan_import
    from app.main import app

    stabi = templates.build("stabi", "strength", 34)
    assert stabi["circuit"]["rounds"] == 3 and stabi["circuit"]["exercises"][0] == {"name": "Plank", "garmin": "PLANK/PLANK"}
    assert all(e["name"] in stabi["description"] and e["garmin"] for e in stabi["circuit"]["exercises"])

    raw = {"sport": "strength", "template": "stabi", "minutes": 30,
           "circuit": {"work": 45, "rest": 15, "rounds": 60, "exercises": [
               "Burpees", " ", "Rudern | 12 Wdh", "Liegestütze | Wdh", "Wandsitz | 45 s", {"name": "Split Squat", "reps": 8}]}}
    circuit = plan_import.build_workout(raw, date(2026, 10, 29))["circuit"]
    assert circuit == {"work": 45, "rest": 15, "rounds": 60, "round_rest": 120, "exercises": [
        {"name": "Burpees"}, {"name": "Rudern", "reps": 12}, {"name": "Liegestütze", "reps": 0},
        {"name": "Wandsitz", "seconds": 45}, {"name": "Split Squat", "reps": 8}]}
    for bad, message in [({"rounds": 61}, "rounds: 61"), ({"exercises": [{"name": "X", "reps": 500}]}, "reps: 500")]:
        with pytest.raises(plan_import.PlanError, match=message):
            plan_import.build_workout({**raw, "circuit": bad}, date(2026, 10, 29))

    # Dauer = Zirkel, ohne automatisches Aufwärmen und Abkühlen
    assert stabi["steps"] == [step("steady", 30, 0)]  # 3 × 8:40 min + 2 × 2 min Rundenpause
    own = {"sport": "strength", "circuit": {"work": 60, "rest": 30, "rounds": 2, "round_rest": 90, "exercises": [
        "Aufwärmen: Katze-Kuh", {"name": "Split Squat", "reps": 8}, {"name": "Wandsitz", "seconds": 30}]}}  # 210 s + 90 s + 210 s
    build = lambda **extra: plan_import.build_workout({**own, **extra}, date(2026, 10, 29))["steps"]  # noqa: E731
    assert build() == build(template="stabi", minutes=40) == [step("steady", 8.5, 0)]
    assert build(steps="w5, c3") == [step("warmup", 5, 0), step("steady", 8.5, 0), step("cooldown", 3, 0)]
    assert build(steps="w10, s70, c10")[1] == step("steady", 70, 0)  # eigene Dauer gilt

    db.set_db_path(tmp_path / "circuit.db")
    client = TestClient(app)
    saved = client.post("/api/workouts", json={"date": "2026-10-29", "sport": "strength", "circuit": circuit}).json()
    assert db.get_workout(saved["workout"]["id"])["circuit"] == circuit


def test_step_target_survives_save_and_unknown_step_fields_are_rejected(tmp_path):
    from app import plan_import
    db.set_db_path(tmp_path / "t.db")
    w = plan_import.build_workout({"sport": "run", "target": "hr", "steps": "w10@70-80, 6x(i20s@95-103pace, r60s)"},
                                  date(2026, 11, 26))
    saved = db.get_workout(db.save_workout(w)["id"])
    on = saved["steps"][1]["steps"][0]
    assert on["target"] == "pace" and "target" not in saved["steps"][0]
    gs = garmin.to_garmin_json(saved, {**SETTINGS, "threshold_pace": 240})["workoutSegments"][0]["workoutSteps"]
    assert gs[0]["targetType"] == garmin.TARGET_TYPES["hr"]
    assert gs[1]["workoutSteps"][0]["targetType"] == garmin.TARGET_TYPES["pace"]
    with pytest.raises(plan_import.PlanError, match="target_type"):
        plan_import.parse_steps([{"kind": "interval", "seconds": 20, "low": 95, "high": 103, "target_type": "pace"}], "T")
