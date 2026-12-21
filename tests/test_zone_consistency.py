"""Zonen, Ziele und Einordnung passen für alle Leistungsklassen zusammen – vier erfundene Beispielathlet*innen."""
from datetime import date, timedelta

import pytest

from app import db, laps, plan_prompt, recommend, templates, workouts, zones
from app.sync import garmin, maccal
from app.workouts import flatten, total_duration

ATHLETES = {
    "einsteigerin": {"birth_year": 1971, "sex": "f", "level": "einsteiger", "weight": 68, "ftp": 110, "lthr_run": 150,
                     "lthr_ride": 145, "max_hr": 170, "threshold_pace": 450, "css": 165, "row_pace": 160},
    "freizeit": {"birth_year": 1986, "sex": "m", "level": "fortgeschritten", "weight": 80, "ftp": 180, "lthr_run": 165,
                 "lthr_ride": 158, "max_hr": 182, "threshold_pace": 345, "css": 125, "row_pace": 135},
    "agegrouper": {"birth_year": 1991, "sex": "m", "level": "leistung", "weight": 72, "ftp": 280, "lthr_run": 172,
                   "lthr_ride": 165, "max_hr": 190, "threshold_pace": 255, "css": 95, "row_pace": 115},
    "elite": {"birth_year": 1999, "sex": "f", "level": "leistung", "weight": 70, "ftp": 400, "lthr_run": 178,
              "lthr_ride": 172, "max_hr": 195, "threshold_pace": 190, "css": 70, "row_pace": 98},
}
TESTED = {k: {"source": "test", "date": "2026-11-01"} for k in zones.THRESHOLD_KEYS}


def settings_for(name: str, **extra) -> dict:
    return {**db.DEFAULT_SETTINGS, **ATHLETES[name], "lthr_row": None, "threshold_meta": dict(TESTED), **extra}


ALL = pytest.mark.parametrize("name", list(ATHLETES))


@ALL
def test_zones_are_gap_free_and_monotonic(name):
    s = zones.resolve(settings_for(name))
    for sport in ("ride", "run", "row"):
        table = zones.hr_zones(sport, s[zones.LTHR_KEY[sport]], s["max_hr"])
        lows = [z["low"] for z in table[1:]]
        assert lows == sorted(lows) and len(set(lows)) == 4, (sport, lows)
        for a, b in zip(table, table[1:]):
            assert b["low"] == a["high"] + 1
    for m in zones.ZONE_MODEL.values():
        assert list(m["signal"]) == sorted(m["signal"]) and (m["hr"] is None or list(m["hr"]) == sorted(m["hr"]))


@ALL
def test_endurance_by_power_or_pace_is_heart_rate_zone_2(name):
    s = settings_for(name)
    goals = zones.zone_table()
    for sport in ("ride", "run", "row"):
        lo, hi = goals[sport]["goals"]["endu"]["low"], goals[sport]["goals"]["endu"]["high"]
        target = "power" if sport == "ride" else "pace"
        assert zones.zone_of(sport, (lo + hi) / 2, target) == 2
        hr_pct = zones.convert(sport, (lo + hi) / 2, target, "hr")
        lthr = zones.resolve(s)[zones.LTHR_KEY[sport]]
        z2 = zones.hr_zones(sport, lthr)[1]
        assert z2["low"] <= lthr * hr_pct / 100 <= z2["high"], sport


def _all_templates():
    for kind, t in templates.TEMPLATES.items():
        for sport in t.sports:
            if sport in templates.ENDURANCE_SPORTS:
                yield kind, sport


@ALL
def test_templates_give_plausible_targets_tss_and_no_hr_above_max(name):
    s = settings_for(name)
    for kind, sport in _all_templates():
        w = templates.build(kind, sport, 60, s)
        hours = total_duration(w["steps"]) / 3600
        tss = workouts.estimate_tss(w)
        assert 10 <= tss / hours <= 130, (kind, sport, tss)
        assert 0.4 <= workouts.intensity_factor(w) <= 1.15, (kind, sport)
        hr = workouts.retarget(w, "hr") if sport != "swim" else w
        for step in flatten(hr["steps"]):
            t = zones.absolute_target(sport, workouts.step_target(hr, step), step["low"], step["high"], s)
            if not (step["low"] or step["high"]):
                continue
            assert t and t["low"] > 0, (kind, sport, step)
            if t["type"] == "hr":
                assert t["high"] <= s["max_hr"], (kind, sport, step)


@ALL
def test_planned_and_done_are_classified_the_same(name):
    s = settings_for(name)
    for sport in ("ride", "run", "row"):
        easy, hard = templates.build("endurance", sport, 60, s), templates.build("threshold", sport, 60, s)
        assert workouts.is_easy_workout(easy) and not templates.is_hard_workout(easy)
        assert templates.is_hard_workout(hard)
        # genau so ausgeführt: Puls dort, wo das Zonenmodell ihn erwartet
        lthr = zones.resolve(s)[zones.LTHR_KEY[sport]]
        target = "power" if sport == "ride" else "pace"

        def hr_hist(w):
            hist = {}
            for step in flatten(w["steps"]):
                pct, t = workouts.step_pct(w, step)
                bpm = str(round(lthr * zones.convert(sport, pct, t if t in ("hr", "power") else target, "hr") / 100))
                hist[bpm] = hist.get(bpm, 0) + step["duration"]
            return hist

        done_easy = {"hr_zones": zones.hr_zone_seconds(hr_hist(easy), lthr, sport)}
        done_hard = {"hr_zones": zones.hr_zone_seconds(hr_hist(hard), lthr, sport)}
        assert zones.activity_level(sport, done_easy) == (True, False), sport
        assert zones.activity_level(sport, done_hard)[1], sport


@ALL
def test_week_proposal_stays_near_the_target(name):
    for main in ("triathlon", "run", "ride"):
        for hours in (3, 4, 6, 10):
            s = settings_for(name, main_sport=main, week_pattern=db.DEFAULT_PATTERNS[main], week_hours=hours,
                             goal_date="")
            monday = date(2027, 1, 11)
            days = recommend.plan_days(s, monday, {"ctl": 40, "atl": 40}, [], [], {}, 7)
            total = sum(total_duration(d["workout"]["steps"]) for d in days if d.get("workout")) / 3600
            assert total <= hours * 1.1, (main, hours, total)


def test_missing_thresholds_give_no_crash_and_no_zero_targets():
    unknown = {**db.DEFAULT_SETTINGS, **{k: None for k in zones.THRESHOLD_KEYS}, "weight": 0}
    for kind, sport in _all_templates():
        w = {**templates.build(kind, sport, 60, unknown), "date": "2027-01-12"}
        data = garmin.to_garmin_json(w, unknown)
        for step in data["workoutSegments"][0]["workoutSteps"]:
            for s in step.get("workoutSteps", [step]):
                assert s.get("targetValueOne") != 0, (kind, sport)
        text = maccal.event_text(w, unknown)[1]
        assert " 0 W" not in text and "0:00" not in text
        for step in flatten(w["steps"]):
            assert laps.target_range(step, w, unknown) is None
    brief = plan_prompt.build(unknown, date(2027, 1, 11), 1, [])
    assert "FTP unbekannt" in brief and "FTP 0" not in brief
    # Laufen mit bekannter LTHR, aber ohne Schwellentempo → Ziele nach Puls statt 0-Tempo
    run = templates.build("endurance", "run", 60)
    t = zones.absolute_target("run", "pace", 72, 82, {**unknown, "lthr_run": 160})
    assert t["type"] == "hr" and t["converted"] and 125 < t["low"] < t["high"] < 160
    assert garmin.to_garmin_json({**run, "date": "2027-01-12"}, {**unknown, "lthr_run": 160})


def test_plausibility_reports_lthr_at_or_above_max():
    problems = zones.check_thresholds({"max_hr": 170, "lthr_run": 172, "lthr_ride": 150})
    assert any(p["level"] == "error" and "lthr_run" in p["keys"] for p in problems)
    hints = zones.check_thresholds({"max_hr": 190, "lthr_run": 160, "lthr_ride": 168})
    assert [p["level"] for p in hints] == ["hint"]  # Rad-LTHR über Lauf-LTHR: nur ein Hinweis
    assert zones.check_thresholds({"threshold_pace": 18000})[0]["level"] == "error"  # „300“ statt „5:00“
    for name in ATHLETES:
        assert not [p for p in zones.check_thresholds(settings_for(name)) if p["level"] == "error"], name


def _minutes(sport: str, s_true: dict, pct: float, count: int = 50) -> list:
    """Gleichmäßige Grundlage: Signal bei `pct` der echten Schwelle, Puls dort, wo das Zonenmodell ihn erwartet."""
    r = zones.resolve(s_true)
    base = zones.signal_base(sport, r)
    value = base * pct / 100 if sport != "row" else base * (pct / 100) ** (1 / 3)
    hr = r[zones.LTHR_KEY[sport]] * zones.hr_for_signal(sport, pct) / 100
    return [[round(value, 3), round(hr)]] * count


@ALL
def test_agreement_is_silent_when_data_match_and_names_the_cause(name):
    true = settings_for(name)
    for sport, lthr_key, thr_key in (("ride", "lthr_ride", "ftp"), ("run", "lthr_run", "threshold_pace")):
        minutes = _minutes(sport, true, 65 if sport == "ride" else 78)
        check = zones.zone_agreement(sport, minutes, true)
        assert check["fits"] and check["expected"] == check["measured"] == 2, (sport, check)

        def trend(app: dict) -> dict | None:
            checks = [{**zones.zone_agreement(sport, minutes, app), "date": (date(2026, 12, 1) + timedelta(days=4 * i))
                       .isoformat()} for i in range(5)]
            return zones.threshold_trend(sport, checks, app)

        assert trend(true) is None
        # FTP bzw. Schwelle 15 % zu hoch eingestellt (alt), LTHR frisch getestet → Schwelle ist schuld
        faster = true[thr_key] * 1.15 if thr_key == "ftp" else true[thr_key] / 1.15
        meta = {**TESTED, thr_key: {"source": "manuell", "date": "2026-03-01"}}
        t = trend({**true, thr_key: faster, "threshold_meta": meta})
        assert t and t["direction"] == "high" and t["suspect"] == thr_key, (sport, t)
        assert t["suggest"][thr_key] == pytest.approx(true[thr_key], rel=0.04)
        # LTHR 10 bpm zu niedrig (alt), Schwelle frisch getestet → LTHR ist schuld
        meta = {**TESTED, lthr_key: {"source": "manuell", "date": "2026-03-01"}}
        t = trend({**true, lthr_key: true[lthr_key] - 10, "threshold_meta": meta})
        assert t and t["direction"] == "high" and t["suspect"] == lthr_key, (sport, t)
        assert t["suggest"][lthr_key] == pytest.approx(true[lthr_key], abs=3)


@ALL
def test_setup_estimates_plausible_start_values(name):
    a = ATHLETES[name]
    est = zones.estimate_thresholds(a["birth_year"], a["sex"], a["level"], a["weight"], 2026)
    assert not [p for p in zones.check_thresholds(est) if p["level"] == "error"], est
    assert est["lthr_ride"] < est["lthr_run"] < est["max_hr"]
    assert abs(est["max_hr"] - a["max_hr"]) <= 15  # Formeln für den Maximalpuls: ± 10–15 bpm sind normal
    assert 1.5 <= est["ftp"] / a["weight"] <= 4.5
    beginner = zones.estimate_thresholds(1971, "f", "einsteiger", 68, 2026)
    pro = zones.estimate_thresholds(1971, "f", "leistung", 68, 2026)
    assert beginner["ftp"] < pro["ftp"] and beginner["threshold_pace"] > pro["threshold_pace"]
