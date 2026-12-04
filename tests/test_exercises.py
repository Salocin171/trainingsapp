"""Garmin-Übungskatalog: nur gültige Übungen gehen an die Uhr, alte Zirkel funktionieren weiter."""
import json
import random
import re
from datetime import date

import pytest

from app import db, exercises, plan_import, plan_prompt, services, templates
from app.sync import garmin

from helpers import SETTINGS

CATALOG = {(e["c"], e["e"]) for e in exercises.catalog()["exercises"]}


def strength(*items, **circuit) -> dict:
    return {"date": "2026-12-07", "sport": "strength", "name": "Kraft", "steps": [],
            "circuit": {"work": 40, "rest": 20, "rounds": 2, "round_rest": 60, **circuit, "exercises": list(items)}}


def exercise_steps(workout: dict) -> list[dict]:
    """Alle Übungsschritte aus dem Garmin-JSON (auch in Wiederholungen)."""
    out = []

    def walk(steps):
        for s in steps:
            if s["type"] == "RepeatGroupDTO":
                walk(s["workoutSteps"])
            elif s["stepType"]["stepTypeKey"] == "interval":
                out.append(s)
    walk(garmin.to_garmin_json(workout, SETTINGS)["workoutSegments"][0]["workoutSteps"])
    return out


def sent_pairs(workout: dict) -> list[tuple[str, str]]:
    return [(s["category"], s["exerciseName"]) for s in exercise_steps(workout) if "category" in s]


def test_catalog_file_is_complete():
    cat = exercises.catalog()
    assert len(cat["categories"]) >= 40 and len(cat["exercises"]) >= 1500
    assert cat["source"].startswith("https://connect.garmin.com/")
    for e in cat["exercises"]:
        assert e["c"] in cat["categories"] and e["de"] and e["en"]
        assert set(e["m"] + e["m2"]) <= set(cat["muscles"])
    assert exercises.get("plank/side_plank")["de"] == "Seitstütz"
    assert exercises.get({"category": "PLANK", "exerciseName": "SIDE_PLANK"}) is not None


def test_fit_flag_matches_fit_profile():
    """„fit": false genau dann, wenn das FIT-Profil (fitdecode) die Übung nicht kennt – ältere Uhren evtl. auch nicht."""
    from fitdecode import profile

    fit = {}
    for category in profile.FIELD_TYPES["exercise_category"].enum.values():
        field = profile.FIELD_TYPES.get(f"{category}_exercise_name")
        fit[category.upper()] = {n.upper() for n in field.enum.values()} if field else set()
    for e in exercises.catalog()["exercises"]:
        known = e["c"] in fit and (e["e"] == e["c"] or e["e"].lstrip("_") in fit[e["c"]])
        assert known == (e.get("fit") is not False), (e["c"], e["e"])


def test_every_fixed_key_in_the_code_exists():
    keys = [k for _, k in exercises.PATTERNS] + list(exercises.ALIASES) + exercises.COMMON
    assert [k for k in keys if not exercises.is_valid(k)] == []
    # die Muster nutzt auch die Oberfläche (JavaScript) – keine Python-eigene Regex-Syntax
    for pattern, _ in exercises.PATTERNS:
        re.compile(pattern)
        assert not re.search(r"\(\?P|\\A|\\Z|\(\?[aiLmsux]", pattern), pattern


def test_only_catalog_pairs_are_sent():
    """Der Kern: was garmin.py als category + exerciseName schickt, steht immer im Katalog."""
    rng = random.Random(7)
    picked = rng.sample(exercises.catalog()["exercises"], 300)
    items = [{"name": e["de"], "garmin": f"{e['c']}/{e['e']}"} for e in picked[:30]]
    assert sent_pairs(strength(*items)) == [(e["c"], e["e"]) for e in picked[:30]]
    # Namen statt Kennung: alle Katalognamen, freie Texte, Müll – gesendet wird nur, was es gibt
    names = [e[k] for e in picked for k in ("de", "en")] + [
        "Plank", "Bird Dog", "Rudern mit Band | 12 Wdh", "Copenhagen Plank", "Nordic Hamstring Curl", "x", "Ü!"]
    for i in range(0, len(names), 30):
        assert set(sent_pairs(strength(*names[i:i + 30]))) <= CATALOG


@pytest.mark.parametrize("bad", ["PLANK/SQUAT", "SQUAT/SIDE_PLANK", "PLANK", "PLANK/", "/SIDE_PLANK", "YOGA/PLANK",
                                 {"category": "PLANK"}, 42, "PLANK/SIDE PLANKS"])
def test_invalid_garmin_key_falls_back_to_the_name(bad):
    """Kennung, die es nicht gibt (z. B. Übung aus einer anderen Kategorie) → nie senden, Name entscheidet."""
    known, unknown = exercise_steps(strength({"name": "Seitstütz", "garmin": bad}, {"name": "Copenhagen", "garmin": bad}))[:2]
    assert (known["category"], known["exerciseName"]) == ("PLANK", "SIDE_PLANK")
    assert "category" not in unknown and "exerciseName" not in unknown and unknown["description"] == "Copenhagen"


def test_old_circuits_keep_their_mapping():
    """Alte Zirkel (nur Namen, Text-Kurzform) werden wie bisher zugeordnet; unbekannt bleibt Notiz."""
    old = strength("Plank", "Seitstütz", "Glute Bridge einbeinig", "Dead Bug", "Ausfallschritte", "Wadenheben",
                   "Kniebeugen einbeinig", "Rudern mit Band", "Split Squat", "Liegestütze", "Wandsitz", "Superman",
                   "Mobilisation Schulter")
    assert sent_pairs(old) == [
        ("PLANK", "PLANK"), ("PLANK", "SIDE_PLANK"), ("HIP_RAISE", "SINGLE_LEG_HIP_RAISE"), ("HIP_STABILITY", "DEAD_BUG"),
        ("LUNGE", "LUNGE"), ("CALF_RAISE", "STANDING_CALF_RAISE"), ("SQUAT", "PARTIAL_SINGLE_LEG_SQUAT"),
        ("BANDED_EXERCISES", "ROW"), ("LUNGE", "DUMBBELL_BULGARIAN_SPLIT_SQUAT"), ("PUSH_UP", "PUSH_UP"),
        ("SQUAT", "BODY_WEIGHT_WALL_SQUAT"), ("HYPEREXTENSION", "SUPERMAN_FROM_FLOOR")]
    assert garmin.unmatched(old) == ["Mobilisation Schulter"]
    # gespeicherter Stabi-Zirkel einer alten Version (nur Text) und die heutige Vorlage senden dasselbe
    new = {"date": "2026-12-07", "status": "planned", **templates.build("stabi", "strength", 34)}
    legacy = {**new, "circuit": {**new["circuit"], "exercises": list(templates.STABI_EXERCISES)}}
    assert sent_pairs(new) == sent_pairs(legacy) and garmin.unmatched(new) == []
    # ganz alte Stabi-Workouts ohne gespeicherten Zirkel
    assert sent_pairs({k: v for k, v in new.items() if k != "circuit"}) == sent_pairs(new)


def test_weight_goes_as_note_and_reps_stay():
    rows = exercise_steps(strength({"name": "Goblet-Kniebeuge", "garmin": "SQUAT/GOBLET_SQUAT", "reps": 10, "weight": 12.5},
                                   {"name": "Seitstütz", "seconds": 30}))
    goblet, side = rows[:2]
    assert (goblet["category"], goblet["exerciseName"], goblet["description"]) == ("SQUAT", "GOBLET_SQUAT",
                                                                                  "Goblet-Kniebeuge · 12,5 kg")
    assert (goblet["endCondition"]["conditionTypeKey"], goblet["endConditionValue"]) == ("reps", 10)
    assert (side["endCondition"]["conditionTypeKey"], side["endConditionValue"]) == ("time", 30)
    assert all("weightValue" not in s for s in rows)  # Einheit von weightValue ist nicht verlässlich belegt


def test_plan_import_exercises():
    raw = {"sport": "strength", "template": "stabi", "minutes": 30, "circuit": {"exercises": [
        {"name": "Seitstütz", "garmin": "plank/side_plank"}, {"garmin": "SQUAT/GOBLET_SQUAT", "reps": 10, "weight": 16},
        "Wandsitz | 45 s", {"name": "Rudern", "weight": 0}]}}
    circuit = plan_import.build_workout(raw, date(2026, 12, 7))["circuit"]
    assert circuit["exercises"] == [
        {"name": "Seitstütz", "garmin": "PLANK/SIDE_PLANK"},
        {"name": "Goblet-Kniebeuge", "garmin": "SQUAT/GOBLET_SQUAT", "reps": 10, "weight": 16},
        {"name": "Wandsitz", "seconds": 45}, {"name": "Rudern"}]
    bad = {**raw, "circuit": {"exercises": [{"name": "Seitstütz", "garmin": "SQUAT/SIDE_PLANK"}]}}
    with pytest.raises(plan_import.PlanError, match="SQUAT/SIDE_PLANK.*gibt es im Garmin-Katalog nicht.*PLANK/SIDE_PLANK"):
        plan_import.build_workout(bad, date(2026, 12, 7))
    with pytest.raises(plan_import.PlanError, match="weight: 600"):
        plan_import.build_workout({**raw, "circuit": {"exercises": [{"name": "X", "weight": 600}]}}, date(2026, 12, 7))
    # Plan-Vorschau: unbekannte Kennung nur als Warnung, die Übung bleibt (ohne Kennung)
    warnings = []
    plan = {"start": "2026-12-07", "weeks": [{"week": 1, "days": {"mon": [bad]}}]}
    workouts, _, _ = plan_import.parse(plan, date(2026, 12, 1), warnings=warnings)
    assert workouts[0]["circuit"]["exercises"] == [{"name": "Seitstütz"}]
    assert any("SQUAT/SIDE_PLANK" in w for w in warnings)


def test_search_finds_german_english_and_aliases():
    first = lambda q, **kw: exercises.search(q, **kw)[0]["garmin"]  # noqa: E731
    assert first("seitstütz") == "PLANK/SIDE_PLANK"
    assert first("side plank") == "PLANK/SIDE_PLANK"
    assert first("bird dog") == "WARM_UP/OPPOSITE_ARM_AND_LEG_BALANCE"
    assert first("wandsitz") == "SQUAT/BODY_WEIGHT_WALL_SQUAT"
    assert all(h["garmin"].startswith("PLANK/") for h in exercises.search("", category="PLANK", limit=50))
    assert all("CALVES" in exercises.get(h["garmin"])["m"] + exercises.get(h["garmin"])["m2"]
               for h in exercises.search("", muscle="calves", limit=50))
    assert exercises.search("gibtesnicht") == []


def test_api_meta_static_catalog_and_sync_warning():
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)
    meta = client.get("/api/meta").json()
    assert meta["exercise_patterns"][0] == list(exercises.PATTERNS[0]) and meta["exercise_limits"]["weight"] == [0, 500]
    assert len(client.get("/static/garmin-exercises.json").json()["exercises"]) == len(CATALOG)
    w = db.save_workout(strength({"name": "Seitstütz", "garmin": "PLANK/SIDE_PLANK"}, "Hampelmann rückwärts"))
    assert services._sync_warnings(w, ["garmin"]) == {
        "warnings": ["Garmin kennt diese Übungen nicht, auf der Uhr stehen sie nur als Notiz: Hampelmann rückwärts"]}
    assert services._sync_warnings(w, ["intervals"]) == {}


def test_ki_prompt_lists_only_valid_keys():
    text = plan_prompt.build({**db.DEFAULT_SETTINGS}, date(2026, 12, 7), 2, [])
    line = next(x for x in text.splitlines() if x.startswith('- "garmin"'))
    assert all(exercises.is_valid(k) for k in re.findall(r"[A-Z_]+/[A-Z_0-9]+", line))


def test_mcp_find_exercises():
    import asyncio
    from app import mcp_server

    res = json.loads(asyncio.run(mcp_server.server.call_tool("find_exercises", {"query": "goblet squat"})).content[0].text)
    assert res["exercises"][0]["garmin"] == "SQUAT/GOBLET_SQUAT"
    none = json.loads(asyncio.run(mcp_server.server.call_tool("find_exercises", {"query": "xyz"})).content[0].text)
    assert none["exercises"] == [] and "PLANK" in none["categories"]
