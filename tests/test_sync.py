"""Übertragung an Garmin, intervals.icu, Zwift und die Kalender-App."""
from pathlib import Path
from threading import Barrier
from xml.etree import ElementTree

import pytest

from app import db, templates
from app.sync import garmin, intervals, zwift
from app.workouts import repeat, step

from helpers import SETTINGS


def test_zwo_is_valid_xml_with_intervals(intervals_workout):
    root = ElementTree.fromstring(zwift.to_zwo(intervals_workout, SETTINGS))
    blocks = root.find("workout")
    assert [b.tag for b in blocks] == ["Warmup", "IntervalsT", "Cooldown"]
    assert blocks[1].get("Repeat") == "5"
    assert float(blocks[1].get("OnPower")) == pytest.approx(1.14)


def test_garmin_json_uses_watts_and_repeat_group(intervals_workout):
    data = garmin.to_garmin_json(intervals_workout, {**SETTINGS, "ftp": 300})
    steps = data["workoutSegments"][0]["workoutSteps"]
    assert steps[1]["type"] == "RepeatGroupDTO" and steps[1]["numberOfIterations"] == 5
    work = steps[1]["workoutSteps"][0]
    assert (work["targetValueOne"], work["targetValueTwo"]) == (330, 354)


def test_garmin_profile_parsing():
    # Antwortformat wie von Garmin Connect geliefert (gekürzt)
    profile = garmin.parse_profile(
        [{"sport": "CYCLING", "functionalThresholdPower": 353}],
        {"speed_and_heart_rate": {"speed": 0.41388773, "heartRate": 185, "heartRateCycling": 183},
         "power": {"weight": 85.0}},
        [{"sport": "DEFAULT", "maxHeartRateUsed": 203}, {"sport": "CYCLING", "maxHeartRateUsed": 200}],
    )
    assert profile == {"ftp": 353, "lthr_run": 185, "lthr_ride": 183, "threshold_pace": 242, "max_hr": 203,
                       "weight": 85.0}
    assert garmin.parse_profile(None, None, None) == {}


def test_intervals_text(intervals_workout):
    text = intervals.to_text(intervals_workout)
    assert "- 10m ramp 50-70%" in text
    assert "5x\n- 4m 110-118%\n- 4m 50-55%" in text
    nested = [repeat(2, repeat(2, step("interval", 1, 110)), step("recovery", 2, 60))]  # verschachtelt geht dort nicht
    assert intervals.to_text({"sport": "run", "target": "pace", "steps": nested}).splitlines() == [
        "2x", "- 1m 110% Pace", "- 1m 110% Pace", "- 2m 60% Pace"]


def test_steps_can_use_their_own_target():
    """Einlaufen nach Puls, Intervalle nach Pace – unabhängig vom Ziel des Workouts."""
    from app import plan_import
    from app.sync import maccal
    settings = {**SETTINGS, "lthr_run": 170, "threshold_pace": 240}
    run = {"sport": "run", "name": "Tempo", "target": "pace", "steps": [
        step("warmup", 15, 70, 80) | {"target": "hr"},
        repeat(4, step("interval", 4, 100), step("recovery", 2, 60, 70) | {"target": "hr"}),
    ]}
    first, rep = garmin.to_garmin_json(run, settings)["workoutSegments"][0]["workoutSteps"]
    assert first["targetType"] == garmin.TARGET_TYPES["hr"] and first["targetValueOne"] == pytest.approx(119)
    on, off = rep["workoutSteps"]
    assert on["targetType"] == garmin.TARGET_TYPES["pace"] and on["targetValueOne"] == pytest.approx(1000 / 240, abs=0.001)
    assert off["targetType"] == garmin.TARGET_TYPES["hr"]
    text = maccal.event_text(run, settings)[1]
    assert "119–136 bpm" in text and "4:00 /km" in text
    assert "- 15m ramp 70-80% LTHR" in intervals.to_text(run)
    assert "- 4m 100% Pace" in intervals.to_text(run)
    steps = plan_import.compact_steps("w15@70-80hr, 4x(i4@100, r2@60-70 puls)", "Test")
    assert steps[0]["target"] == "hr" and "target" not in steps[1]["steps"][0]
    assert plan_import.parse_steps("w15@70-80hr, i4@100", "Test")[0]["target"] == "hr"
    with pytest.raises(plan_import.PlanError):
        plan_import.parse_steps([{"kind": "steady", "minutes": 5, "low": 70, "target": "rpe"}], "Test")


def test_swim_target_uses_css():
    workout = {"sport": "swim", "target": "pace", "steps": [step("steady", 10, 100)]}
    target = garmin.to_garmin_json(workout, {**SETTINGS, "css": 86})["workoutSegments"][0]["workoutSteps"][0]
    assert target["targetValueOne"] == pytest.approx(100 / 86, abs=0.001)


def test_garmin_strength_circuit():
    """Stabi geht als Zirkel an Garmin: je Übung ein Schritt mit Katalog-Übung, Pausen, Rundenpause."""
    workout = {"date": "2026-10-29", "status": "planned", **templates.build("stabi", "strength", 34)}
    j = garmin.to_garmin_json(workout, db.DEFAULT_SETTINGS)
    [rounds] = j["workoutSegments"][0]["workoutSteps"]  # kein Aufwärmen, kein Abkühlen dazu
    assert (rounds["numberOfIterations"], rounds["skipLastRestStep"]) == (3, True)
    framed = {**workout, "steps": templates.circuit_block(workout["circuit"], [step("warmup", 5, 0), step("cooldown", 3, 0)])}
    kinds = [s["stepType"]["stepTypeKey"] for s in garmin.to_garmin_json(framed, db.DEFAULT_SETTINGS)["workoutSegments"][0]["workoutSteps"]]
    assert kinds == ["warmup", "repeat", "cooldown"]  # ausdrücklich geplant bleibt es
    first, rest = rounds["workoutSteps"][:2]
    assert (first["description"], first["category"], first["exerciseName"], first["endConditionValue"]) == ("Plank", "PLANK", "PLANK", 40)
    assert (rest["stepType"]["stepTypeKey"], rest["endConditionValue"]) == ("rest", 20)
    assert rounds["workoutSteps"][-1]["endConditionValue"] == 120  # Rundenpause
    assert garmin.exercise("Bird Dog")["exerciseName"] == "OPPOSITE_ARM_AND_LEG_BALANCE"
    assert "category" not in garmin.exercise("Copenhagen Adduktoren") and garmin.exercise("Copenhagen Adduktoren")["description"] == "Copenhagen Adduktoren"
    assert garmin.exercise("Kniebeugen einbeinig")["exerciseName"] == "PARTIAL_SINGLE_LEG_SQUAT"
    reps = {**workout, "circuit": {"work": 50, "rest": 0, "rounds": 1, "round_rest": 0, "exercises": [
        {"name": "Split Squat", "reps": 8, "weight": 12.5}, {"name": "Liegestütze", "reps": 0}, {"name": "Wandsitz", "seconds": 45}]}}
    split, push, wall = garmin.to_garmin_json(reps, db.DEFAULT_SETTINGS)["workoutSegments"][0]["workoutSteps"][0]["workoutSteps"]
    assert (split["endCondition"]["conditionTypeKey"], split["endConditionValue"]) == ("reps", 8)
    assert split["description"] == "Split Squat · 12,5 kg" and "weightValue" not in split  # Einheit von weightValue unklar
    assert push["endCondition"]["conditionTypeKey"] == "lap.button" and "endConditionValue" not in push
    assert (wall["endCondition"]["conditionTypeKey"], wall["endConditionValue"]) == ("time", 45)
    ride = garmin.to_garmin_json({"sport": "ride", "steps": [repeat(2, step("interval", 1, 100))]}, db.DEFAULT_SETTINGS)
    assert ride["workoutSegments"][0]["workoutSteps"][0]["skipLastRestStep"] is False


def test_calendar_event_text():
    from app.sync import maccal

    w = {"id": 5, "date": "2026-11-03", "sport": "ride", "target": "power", "name": "Sweet Spot 3x12",
         "description": "Knapp unter der Schwelle.",
         "steps": [step("warmup", 15, 50, 75), repeat(3, step("interval", 12, 88, 93), step("recovery", 5, 50, 55))]}
    title, text = maccal.event_text(w, {**SETTINGS, "ftp": 300})
    assert title == "Radfahren – Sweet Spot 3x12"
    assert "1:06 h" in text and not text.startswith("Sweet Spot")
    assert "• 12 min Intervall – 264–279 W" in text and "3×" in text
    run = {**w, "sport": "run", "target": "pace", "steps": [step("steady", 30, 80, 80)]}
    assert "5:15 /km" in maccal.event_text(run, {**SETTINGS, "threshold_pace": 252})[1]
    swim = {**w, "sport": "swim", "target": "pace", "steps": [step("interval", 4, 100, 100), step("recovery", 0.5, 0)]}
    text = maccal.event_text(swim, {**SETTINGS, "css": 86})[1]
    assert "1:26 /100 m" in text and "• 30 s Erholung\n" in text + "\n"


def test_calendar_title_short_program_long_in_description():
    from app.sync import maccal

    def text(sport, name):
        return maccal.event_text({"date": "2026-11-03", "sport": sport, "name": name, "steps": []}, SETTINGS)
    from app.workouts import SPORTS
    assert set(maccal.SPORT_DE) >= set(SPORTS) and text("row", "Technik")[0] == "Rudern – Technik"

    assert text("run", "Locker 40")[0] == "Laufen – Locker 40"
    title, desc = text("ride", "FTP-Test 20 min (nur bei HRV ok, sonst 75 min Z2)")
    assert title == "Radfahren – FTP-Test 20 min" and desc.startswith("FTP-Test 20 min (nur bei HRV ok, sonst 75 min Z2)")
    title, desc = text("swim", "Technik & Speed: 3x(4x100 @103-108%) + Pull + 8x50")
    assert title == "Schwimmen – Technik & Speed" and "3x(4x100" in desc
    title, desc = text("run", "10x30 s @ 3:45-3:55/km / 90 s Traben")
    assert title == "Laufen" and desc.startswith("10x30 s @")
    assert text("strength", "Stabi / Kraft")[0] == "Stabi / Kraft"


def test_calendar_push_update_move_remove(monkeypatch):
    from app.sync import maccal

    calls = []

    def fake(script, *args, timeout=120):
        calls.append((script, args))
        return "UID-1" if script is maccal._PUSH else ""

    monkeypatch.setattr(maccal, "_osascript", fake)
    monkeypatch.setattr(maccal.sys, "platform", "darwin")
    w = {"id": 1, "date": "2026-11-03", "sport": "run", "name": "Locker", "steps": [step("steady", 40, 75)]}
    settings = {**SETTINGS, "mac_calendar": "Trainingsplan"}
    first = maccal.push(w, settings)
    assert first == {"uid": "UID-1", "calendar": "Trainingsplan"}
    assert calls[0][1][:3] == ("Trainingsplan", "Trainingsplan", "") and calls[0][1][-3:] == ("2026", "11", "3")
    maccal.push({**w, "sync": {"calendar": first}}, settings)            # ändern: gleiche uid
    assert calls[1][1][2] == "UID-1"
    maccal.push({**w, "sync": {"calendar": first}}, {**settings, "mac_calendar": "Sport"})  # Kalender gewechselt
    assert calls[2][1][:3] == ("Sport", "Trainingsplan", "UID-1")
    maccal.remove({**w, "sync": {"calendar": first}})
    assert calls[3] == (maccal._REMOVE, ("Trainingsplan", "UID-1"))
    with pytest.raises(RuntimeError, match="Kein Kalender gewählt"):
        maccal.push(w, {**SETTINGS, "mac_calendar": ""})


def test_calendar_script_keeps_allday_events_one_day():
    """Kalender-App: allday zuletzt bzw. Ende = Start + 1 Tag ergab 2-Tage-Termine; Datum per „set start date“
    zu ändern ebenso (bzw. Fehler beim Verschieben nach hinten) – getestet gegen die echte Kalender-App."""
    from app.sync import maccal

    make = next(line for line in maccal._PUSH.splitlines() if "make new event" in line)
    assert "with properties {allday event:true," in make and "end date:dt}" in make
    assert "set start date" not in maccal._PUSH and "set end date" not in maccal._PUSH


def test_calendar_pauses_after_missing_permission(monkeypatch):
    """Fehlt die macOS-Berechtigung, hängt nicht jedes Speichern: Pause, Auto-Sync überspringt, Auswahl fragt neu."""
    import subprocess

    from app.sync import maccal

    runs = []

    def hang(cmd, **kw):
        runs.append(cmd)
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))

    monkeypatch.setattr(maccal.sys, "platform", "darwin")
    monkeypatch.setattr(maccal.subprocess, "run", hang)
    monkeypatch.setattr(maccal, "_blocked_until", 0.0)
    w = {"id": 1, "date": "2026-11-03", "sport": "run", "name": "Locker", "steps": [step("steady", 40, 75)]}
    with pytest.raises(RuntimeError, match="antwortet nicht"):
        maccal.push(w, {**SETTINGS, "mac_calendar": "Trainingsplan"})
    with pytest.raises(RuntimeError, match="antwortet nicht"):   # zweiter Versuch wartet nicht erneut
        maccal.push(w, {**SETTINGS, "mac_calendar": "Trainingsplan"})
    assert len(runs) == 1
    monkeypatch.setattr(maccal.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "Trainingsplan\ttrue\n", ""))
    assert maccal.calendars() == [{"name": "Trainingsplan", "writable": True}]  # Auswahl fragt trotz Pause neu
    assert maccal._blocked_until == 0.0


def test_status_uses_zwift_folder_from_settings(tmp_path, monkeypatch):
    from app import sync

    monkeypatch.setattr(zwift, "zwift_roots", lambda home=None: [tmp_path / "gibt-es-nicht"])
    assert sync.status({**SETTINGS, "zwift_dir": str(tmp_path)})["zwift"] is True
    assert sync.status({**SETTINGS, "zwift_dir": str(tmp_path / "fehlt")})["zwift"] is False
    assert sync.status(SETTINGS)["zwift"] is False


def test_zwift_folder_is_found_under_onedrive(tmp_path):
    """Windows leitet „Dokumente“ oft nach OneDrive um – auch dort wird der Zwift-Ordner gefunden."""
    ids = tmp_path / "OneDrive" / "Dokumente" / "Zwift" / "Workouts" / "123456"
    ids.mkdir(parents=True)
    assert zwift.workouts_dir(home=tmp_path) == ids


def test_renamed_workout_leaves_one_file_in_zwift(tmp_path):
    """Auch bei nur anderer Groß-/Kleinschreibung: Auf Mac und Windows ist das dieselbe Datei, sie darf nicht wegfallen."""
    settings, sent = {**SETTINGS, "zwift_dir": str(tmp_path)}, {}
    for name in ("sweet spot", "Sweet Spot", "Schwelle"):
        w = {"id": 5, "date": "2027-01-05", "sport": "ride", "name": name, "steps": [step("steady", 30, 90)], "sync": {"zwift": sent}}
        sent = zwift.push(w, settings)
        assert len(list(tmp_path.iterdir())) == 1 and f"2027-01-05 {name}<" in Path(sent["path"]).read_text(encoding="utf-8")


def test_zwift_only_steers_watts_other_targets_become_text():
    w = {"date": "2026-11-03", "sport": "ride", "name": "Puls", "target": "power", "id": 1,
         "steps": [{**step("warmup", 10, 60, 70), "target": "hr"},
                   repeat(3, {**step("interval", 5, 95, 100), "cadence": [90, 90]}, step("recovery", 3, 55)),
                   step("cooldown", 5, 0)]}
    blocks = ElementTree.fromstring(zwift.to_zwo(w, SETTINGS)).find("workout")
    assert [b.tag for b in blocks] == ["FreeRide", "IntervalsT", "FreeRide"]
    assert "bpm" in blocks[0].find("textevent").get("message")  # Puls nur als Text
    assert blocks[1].get("Cadence") == "90" and blocks[2].find("textevent") is None
    with pytest.raises(RuntimeError, match="nur Rad"):
        zwift.push({**w, "sport": "run"}, SETTINGS)


def test_cadence_in_garmin_and_intervals():
    w = {"date": "2026-11-03", "sport": "ride", "target": "power",
         "steps": [{**step("steady", 10, 70), "cadence": [85, 95]}, {**step("recovery", 5, 0), "cadence": [90, 90]}]}
    steps = garmin.to_garmin_json(w, SETTINGS)["workoutSegments"][0]["workoutSteps"]
    assert steps[0]["targetType"]["workoutTargetTypeKey"] == "power.zone"
    assert (steps[0]["secondaryTargetValueOne"], steps[0]["secondaryTargetValueTwo"]) == (85, 95)
    assert steps[1]["targetType"]["workoutTargetTypeKey"] == "cadence" and steps[1]["targetValueOne"] == 87
    assert intervals.to_text(w).splitlines() == ["- 10m 70% 85-95rpm", "- 5m 90rpm"]


def test_garmin_push_uploads_before_deleting_the_old_workout(monkeypatch, intervals_workout):
    calls = []

    class Client:
        def upload_workout(self, data):
            calls.append("upload")
            raise RuntimeError("Garmin nicht erreichbar")

        def delete_workout(self, workout_id):
            calls.append("delete")

    monkeypatch.setattr(garmin, "client", lambda: Client())
    with pytest.raises(RuntimeError):
        garmin.push({**intervals_workout, "sync": {"garmin": {"workout_id": 5}}}, SETTINGS)
    assert calls == ["upload"]  # alte Fassung bleibt auf der Uhr


def test_run_already_sent_to_zwift_saves_without_error():
    from app import services

    w = db.save_workout({"date": "2026-11-03", "sport": "run", "name": "Lauf", "steps": [step("steady", 30, 70)],
                         "sync": {"zwift": {"path": "/gibt/es/nicht.zwo"}}})
    assert services.store_workout(w, SETTINGS)["errors"] == {}


def test_devices_are_served_at_the_same_time(monkeypatch):
    """Gewartet wird nur auf das langsamste Ziel, ein Fehler hält die anderen nicht auf, doppelt genannte zählen einmal."""
    from app import services

    both = Barrier(2)  # löst erst aus, wenn zwei Ziele zugleich senden
    monkeypatch.setattr(garmin, "push", lambda w, s: both.wait(5) < 2 and {"workout_id": 1})
    monkeypatch.setattr(intervals, "push", lambda w, s: both.wait(5) < 2 and {"event_id": 2})
    w = db.save_workout({"date": "2026-11-03", "sport": "run", "name": "Lauf", "steps": [step("steady", 30, 70)]})
    res = services.sync_workout(w, ["garmin", "intervals", "zwift", "garmin"], SETTINGS)
    assert db.get_workout(w["id"])["sync"] == {"garmin": {"workout_id": 1}, "intervals": {"event_id": 2}}
    assert res["errors"] == {"zwift": "An Zwift gehen nur Rad-Workouts."}
