"""Vorschläge (recommend) und Feedback-Regeln."""
from datetime import date

import pytest

from app import periodization, recommend, templates
from app.workouts import step, total_duration

from helpers import SETTINGS


def _kinds(days, iso=None):
    return [d["kind"] for d in days if iso is None or d["date"] == iso]


def test_recommendations_respect_fatigue_and_pattern():
    today = date(2026, 10, 26)  # Montag → Ruhetag + Dehnen laut Standardmuster
    days = recommend.plan_days(SETTINGS, today, {"ctl": 50, "atl": 95}, [], [], {}, 7)
    assert _kinds(days, "2026-10-26") == ["rest", "mobility"]
    # Dienstag ist "hart", aber TSB ist stark negativ → keine harte Einheit
    assert not any(templates.is_hard(k) for k in _kinds(days, "2026-10-27"))


def test_multiple_sessions_per_day():
    today = date(2026, 11, 3)  # Dienstag: Rad hart + Stabi
    days = recommend.plan_days(SETTINGS, today, {"ctl": 50, "atl": 45}, [], [], {}, 1)
    assert [d["sport"] for d in days] == ["ride", "strength"]
    assert templates.is_hard(days[0]["kind"])


def test_own_spacing_rules_skip_hard_gap_check():
    today = date(2026, 11, 3)  # Dienstag: Rad hart, am Montag schon hartes Rad erledigt
    hard_ride = [{"date": "2026-11-02", "sport": "ride", "tss": 90, "duration": 3600}]
    state = {"ctl": 50, "atl": 45}
    default = recommend.plan_days(SETTINGS, today, state, [], hard_ride, {}, 1)
    assert not templates.is_hard(default[0]["kind"])
    own = recommend.plan_days({**SETTINGS, "own_spacing_rules": True}, today, state, [], hard_ride, {}, 1)
    assert templates.is_hard(own[0]["kind"])


def test_recovery_week_removes_intensity():
    # 4er-Rhythmus, rückwärts vom Rennen gezählt: 26.10.2026 ist eine Entlastungswoche
    info = periodization.week_info(SETTINGS, date(2026, 10, 26))
    assert info["recovery"] and info["block"] == "base"
    days = recommend.plan_days(SETTINGS, date(2026, 10, 27), {"ctl": 50, "atl": 45}, [], [], {}, 1)
    assert not any(templates.is_hard(k) for k in _kinds(days))


def test_heat_sessions_are_easy_ride_or_run():
    days = recommend.plan_days(SETTINGS, date(2027, 5, 24), {"ctl": 70, "atl": 65}, [], [], {}, 7)
    heat = [d for d in days if d.get("heat")]
    assert 0 < len(heat) <= periodization.week_info(SETTINGS, date(2027, 5, 24))["heat_sessions"]
    assert all(d["sport"] in ("ride", "run") and d["kind"] in ("endurance", "recovery") for d in heat)


def test_brick_run_after_long_ride_in_peak():
    days = recommend.plan_days(SETTINGS, date(2027, 5, 29), {"ctl": 70, "atl": 65}, [], [], {}, 1)
    assert _kinds(days)[-1] == "brick"


def test_planned_workouts_fill_their_slot():
    today = date(2026, 11, 3)
    planned = [{"date": today.isoformat(), "sport": "ride", "steps": [step("steady", 60, 70)]}]
    days = recommend.plan_days(SETTINGS, today, {"ctl": 50, "atl": 45}, planned, [], {}, 1)
    assert [d["sport"] for d in days] == ["strength"]  # Rad ist schon geplant, Stabi fehlt noch


def test_suggestions_match_week_hours():
    monday = date(2026, 11, 2)
    days = recommend.plan_days(SETTINGS, monday, {"ctl": 50, "atl": 45}, [], [], {}, 7)
    hours = sum(total_duration(d["workout"]["steps"]) for d in days
                if d.get("workout") and d["sport"] in templates.ENDURANCE_SPORTS) / 3600
    target = periodization.week_info(SETTINGS, monday)["target_hours"]
    assert abs(hours - target) / target < 0.25


def test_feedback_rules():
    from app import feedback

    today = date(2026, 11, 5)
    easy_but_hard = {"date": "2026-11-04", "sport": "run", "rpe": 8, "feel": 3, "easy": True, "hard": False, "label": "GA"}
    fb = feedback.evaluate([easy_but_hard], tsb=0, ctl=60, today=today)
    assert fb["warnings"] and fb["easy_until"] == "2026-11-06"
    # Vorschlag für morgen (Do, hart laut Muster) wird entschärft
    days = recommend.plan_days(SETTINGS, today, {"ctl": 50, "atl": 45}, [], [], {}, 2, fb)
    assert not any(templates.is_hard(d["kind"]) for d in days)

    tired = [{**easy_but_hard, "date": f"2026-11-0{i}", "rpe": 7, "easy": False, "feel": 2} for i in (3, 4, 5)]
    fb = feedback.evaluate(tired, tsb=-5, ctl=60, today=today)
    assert fb["reduce_until"] == "2026-11-06"

    too_easy = [{"date": d, "sport": "ride", "rpe": 3, "feel": 4, "easy": False, "hard": True, "label": "VO2"}
                for d in ("2026-10-20", "2026-10-28")]
    assert "zu niedrig" in feedback.evaluate(too_easy, tsb=0, ctl=60, today=today)["hints"][0]


def test_b_race_taper_and_recovery():
    races = [{"name": "70.3 Kraichgau", "date": "2026-11-08", "priority": "B", "race_type": "half"}]
    days = recommend.plan_days(SETTINGS, date(2026, 11, 5), {"ctl": 60, "atl": 55}, [], [], {}, 7, None, races)
    by_day = lambda iso: [d for d in days if d["date"] == iso]  # noqa: E731
    assert [d["kind"] for d in by_day("2026-11-08")] == ["race"]
    assert [d["kind"] for d in by_day("2026-11-07")] == ["openers"]            # Vortag: nur Aktivierung
    assert not any(templates.is_hard(d["kind"]) for d in days)                 # Mini-Taper + Erholung
    assert all(d["kind"] == "recovery" for d in by_day("2026-11-09") if d.get("sport") in ("swim", "ride", "run"))
    assert not any(d.get("sport") == "strength" for d in by_day("2026-11-06") + by_day("2026-11-09"))


def test_taper_before_goal():
    settings = {**SETTINGS, "goal_date": "2026-11-01", "goal_name": "Rennen"}
    days = recommend.plan_days(settings, date(2026, 10, 29), {"ctl": 60, "atl": 60}, [], [], {}, 4)
    assert _kinds(days, "2026-10-30") == ["rest"]       # 2 Tage vorher
    assert _kinds(days, "2026-10-31") == ["openers"]    # Vortag: nur kurz aktivieren
    assert _kinds(days)[-1] == "race"


def test_week_target_includes_strength_and_mobility():
    """Das Wochen-Soll umfasst alles: Ausdauer bekommt nur, was nach Stabi und Dehnen übrig bleibt."""
    from datetime import timedelta
    today = date(2026, 11, 2)
    budgets = recommend._week_budgets(SETTINGS, today, today)
    week = budgets[today.isoformat()]
    slots = [(i, n, s) for i in range(7) for n, s in enumerate(recommend.slots_for(SETTINGS, today + timedelta(days=i)))]
    hours = week["info"]["target_hours"]
    endurance = sum(week["per_weight"] * recommend._weight(s) for i, n, s in slots
                    if s["sport"] in recommend.ENDURANCE and (i, n) not in week["dropped"])
    fixed = sum(recommend._fixed_minutes(s, week["info"]["block"], week["fixed_share"]) or 0 for _, _, s in slots
                if s["sport"] not in recommend.ENDURANCE)
    assert fixed > 0
    assert endurance + fixed == pytest.approx(hours * 60)


def test_few_hours_shrink_the_pattern_and_scale_strength():
    """Wenig Stunden: kürzere Stabi-/Dehn-Einheiten, weniger Ausdauereinheiten statt Vorlagen über ihrer Mindestdauer."""
    few = {**SETTINGS, "week_hours": 3, "goal_date": ""}
    monday = date(2027, 1, 11)
    week = recommend._week_budgets(few, monday, monday)[monday.isoformat()]
    assert week["dropped"]  # das Triathlon-Muster (9 Ausdauereinheiten) passt nicht in 3 h
    strength = {"type": "easy", "sport": "strength"}
    share = lambda hours: recommend._fixed_share([strength, {"type": "easy", "sport": "run"}], "base", hours)  # noqa: E731
    assert recommend._fixed_minutes(strength, "base", share(3)) == 20 < recommend._fixed_minutes(strength, "base", share(10)) == 45
    days = recommend.plan_days(few, monday, {"ctl": 30, "atl": 30}, [], [], {}, 7)
    hours = sum(total_duration(d["workout"]["steps"]) for d in days if d.get("workout")) / 3600
    assert hours <= 3 * 1.1


def test_form_limits_scale_with_fitness():
    from app.load import form_label

    for ctl, tsb, text in ((100, -31, "Überlastungsrisiko"), (100, -29, "Produktives Training"),   # wie Friels feste Werte
                           (130, -31, "Produktives Training"), (70, -24, "Überlastungsrisiko"),
                           (20, -15, "Produktives Training"), (0, 0, "Neutral"),                   # wenig Fitness: CTL 60
                           (86, 29, "Frisch – gut für Wettkämpfe"),   # 2 Wochen mit halbem Umfang ab CTL 100 (Bosquet 2007)
                           (77, 43, "Sehr frisch – Fitness geht zurück")):
        assert form_label(tsb, ctl) == text, (ctl, tsb)
    today = date(2026, 11, 3)  # Dienstag: Rad hart
    hard = lambda ctl, atl: templates.is_hard(recommend.plan_days(SETTINGS, today, {"ctl": ctl, "atl": atl}, [], [], {}, 1)[0]["kind"])  # noqa: E731
    assert hard(130, 158) and not hard(70, 98)  # beide TSB −28: −22 % gegen −40 % der Fitness


def test_fueling_note_only_before_long_races_and_with_the_calculated_amount():
    monday = date(2027, 3, 1)  # Aufbau 2 vor dem Rennen am 27.6.
    def notes(**s):
        days = recommend.plan_days({**SETTINGS, "weight": 75, **s}, monday, {"ctl": 80, "atl": 80}, [], [], {}, 7)
        return [d["workout"]["description"] for d in days if d.get("kind") in ("long", "race_pace")]
    assert any("Verpflegung wie im Rennen üben: 90 g" in t for t in notes(race_type="ironman", ftp=300))
    assert not any("Verpflegung wie im Rennen" in t for t in notes(race_type="run_10k", main_sport="run"))


@pytest.mark.parametrize("main,race_type,hours", [("swim", "swim_5k", 6), ("row", "row_2k", 6), ("run", "run_10k", 6), ("ride", "ride", 7),
                                                  ("triathlon", "ironman", 10), ("triathlon", "ironman", 14)])
@pytest.mark.parametrize("goal", ["2027-01-10", "2027-01-09"])
def test_race_week_keeps_intensity_and_rests_after_the_race(main, race_type, hours, goal):
    """Rennwoche: Das Soll geht an die Tage, an denen noch trainiert wird – nicht an die lange Einheit am Renntag."""
    from app import db
    s = {**SETTINGS, "main_sport": main, "race_type": race_type, "week_pattern": db.DEFAULT_PATTERNS[main], "week_hours": hours,
         "goal_date": goal, "heat_training": False, "taper_weeks": 0}
    monday, race = date(2027, 1, 4), date.fromisoformat(goal)
    days = recommend.plan_days(s, monday, {"ctl": 40, "atl": 35}, [], [], {}, 7)
    trained = [d for d in days if d.get("workout")]
    assert any(d["kind"] in ("race_pace", "threshold") for d in trained)
    assert not any(d["kind"] == "long" for d in trained)
    left = lambda d: (race - date.fromisoformat(d["date"])).days  # noqa: E731
    assert all(d["kind"] in ("openers", "mobility") for d in trained if left(d) <= 3)
    assert all(d["kind"] in ("rest", "mobility") for d in days if left(d) < 0)
    total = sum(total_duration(d["workout"]["steps"]) for d in trained) / 3600
    target = periodization.week_info(s, monday)["target_hours"]
    assert target * 0.5 <= total <= target * 1.25  # Rennen am Samstag: ein Trainingstag weniger
