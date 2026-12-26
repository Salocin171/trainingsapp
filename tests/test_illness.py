"""Krankheit: Trainings pausieren, Geräte abräumen und wieder füllen, lockerer Wiedereinstieg."""
from datetime import date, timedelta

import pytest

from app import calendar_feed, db, illness, services
from app.sync import TARGETS
from app.workouts import step, total_duration

from helpers import SETTINGS

TODAY = date.today()


def day(offset):
    return (TODAY + timedelta(days=offset)).isoformat()


@pytest.fixture
def devices(monkeypatch):
    """Garmin und Zwift, die sich merken, welche Trainings darauf liegen. offline: Garmin nimmt nichts an."""
    held = {"garmin": set(), "zwift": set(), "offline": False}
    for name in ("garmin", "zwift"):
        def push(w, settings, name=name):
            if held["offline"] and name == "garmin":
                raise RuntimeError("nicht erreichbar")
            held[name].discard(((w.get("sync") or {}).get(name) or {}).get("ref"))  # wie die echten: alte Fassung weg
            held[name].add(w["name"])
            return {"ref": w["name"]}

        def remove(w, name=name):
            if held["offline"] and name == "garmin":
                raise RuntimeError("nicht erreichbar")
            held[name].discard(w["sync"][name]["ref"])
        monkeypatch.setattr(TARGETS[name], "push", push)
        monkeypatch.setattr(TARGETS[name], "remove", remove)
    monkeypatch.setattr(services, "connected", lambda settings=None: {"garmin": True, "zwift": True})
    db.save_settings({**{k: SETTINGS[k] for k in ("ftp", "threshold_pace", "css")}, "auto_sync": ["garmin", "zwift"]})
    return held


def plan(name, offset, minutes=60, sport="ride", low=65, high=72):
    return services.store_workout({"date": day(offset), "sport": sport, "name": name, "target": "power", "status": "planned",
                                   "steps": [step("steady", minutes, low, high)]})["workout"]


def names(first=-30, last=60):
    return [w["name"] for w in db.list_workouts(day(first), day(last))]


def finish_devices():
    while services.illness_status()["jobs"]:
        services.update_devices()


def test_sick_days_leave_the_plan_and_the_devices(devices):
    for name, offset in (("gestern", -1), ("heute", 0), ("morgen", 1), ("in zwei Wochen", 14)):
        plan(name, offset)
    db.save_workout({**plan("vorgestern", -2), "status": "done"})
    res = services.report_illness(day(-2), None, False, True)
    assert res["removed"] == 2 and res["current"]["days"] == 3 and not res["ask"]
    assert names() == ["vorgestern", "morgen", "in zwei Wochen"]  # Erledigtes und Kommendes bleiben
    finish_devices()
    assert devices["garmin"] == devices["zwift"] == {"vorgestern"}
    # neue Trainings bleiben in der App, bis man gesund ist; Vorschläge gibt es keine
    assert plan("neu", 3)["paused"] == ["garmin", "zwift"] and "neu" not in devices["garmin"]
    assert services.recommendations(7)["days"] == []
    assert b"morgen" not in calendar_feed.ics() and b"vorgestern" in calendar_feed.ics()
    with pytest.raises(services.ServiceError):
        services.bulk_sync("garmin", 30, True)

    services.recover(res["current"]["id"], day(-1), fever=False, easy=False)
    finish_devices()
    assert names() == ["vorgestern", "heute", "morgen", "neu", "in zwei Wochen"]  # heute gesund: das Training kommt zurück
    assert devices["garmin"] == devices["zwift"] == {"vorgestern", "heute", "morgen", "neu", "in zwei Wochen"}
    assert not any(w.get("paused") for w in db.list_workouts(day(0), day(60)))


def test_editor_decides_where_a_workout_goes(devices):
    w = plan("Rad", 3)
    assert devices["garmin"] == devices["zwift"] == {"Rad"}
    w = services.store_workout(w, chosen=["garmin"])["workout"]  # Zwift abgewählt: dort weg
    assert devices["zwift"] == set() and devices["garmin"] == {"Rad"} and set(w["sync"]) == {"garmin"} and not w.get("paused")
    assert services.store_workout({**w, "id": None, "sync": {}, "name": "Nur hier"}, chosen=[])["workout"]["sync"] == {}
    ill = services.report_illness(day(0), None, False, True)["current"]["id"]
    finish_devices()
    w = services.store_workout(db.get_workout(w["id"]), chosen=["zwift"])["workout"]
    assert w["paused"] == ["zwift"] and devices["garmin"] == set()  # krank: gemerkt für später
    services.recover(ill, day(0), fever=False, easy=False)
    finish_devices()
    assert devices["zwift"] == {"Rad"} and devices["garmin"] == set()


def test_app_asks_again_the_next_day(devices):
    plan("heute", 0)
    ill = services.report_illness(day(0), None, False, True)["current"]
    db.save_illness({**db.list_illnesses()[0], "start": day(-1), "asked": day(-1), "removed": []})  # einen Tag später …
    plan("heute 2", 0)
    assert services.illness_status()["ask"]
    res = services.still_ill(ill["id"])
    assert res["removed"] == 1 and not res["ask"] and names() == []


def test_first_days_after_illness_are_short_and_easy(devices):
    plan("Intervalle", 0, 60, low=110, high=118)
    plan("Kraft", 0, 45, sport="strength")
    plan("07:30 · Locker lang", 1, 150)
    plan("Dehnen", 1, 30, sport="mobility")
    plan("Grundlage", 2, 45)
    plan("Tempo", 9, 60, low=95, high=100)
    before = {w["id"]: w for w in db.list_workouts(day(0), day(30))}
    res = services.report_illness(day(-3), day(-1), False, True)  # 3 Tage krank → 3 Tage locker
    assert res["easy"]["easy_until"] == day(2) and res["easy"]["minutes"] == 20 and res["eased"] == 3
    finish_devices()
    got = {w["date"] + w["sport"]: w for w in db.list_workouts(day(0), day(30))}
    assert [total_duration(got[day(i) + "ride"]["steps"]) / 60 for i in (0, 1, 2, 9)] == [20, 40, 45, 60]
    assert got[day(1) + "ride"]["name"] == "07:30 · Regeneration (statt Locker lang)"
    assert day(0) + "strength" not in got and got[day(1) + "mobility"]["name"] == "Dehnen"
    assert devices["garmin"] == {w["name"] for w in got.values()}

    services.delete_illness(res["easy"]["id"])  # zurückgenommen: alles wie vorher, auch auf den Geräten
    finish_devices()
    now = db.list_workouts(day(0), day(30))
    assert sorted((w["date"], w["name"], w["steps"]) for w in now) == sorted((w["date"], w["name"], w["steps"]) for w in before.values())
    assert devices["garmin"] == {w["name"] for w in now}


def test_fever_needs_two_weeks_without_intensity():
    assert illness.easy_until("2026-12-01", "2026-12-01", False) == "2026-12-03"
    assert illness.easy_until("2026-12-01", "2026-12-20", False) == "2026-12-27"
    assert illness.easy_until("2026-12-01", "2026-12-03", True) == "2026-12-17"


def test_unreachable_device_is_tried_again_later(devices):
    plan("morgen", 1)
    plan("übermorgen", 2)
    services.report_illness(day(0), None, False, True)
    devices["offline"] = True
    res = services.update_devices()
    assert (res["left"], res["failed"], len(res["errors"])) == (0, 2, 2) and devices["zwift"] == set()
    assert services.update_devices(skip=2) == {"left": 0, "failed": 2, "errors": []}
    devices["offline"] = False
    finish_devices()
    assert devices["garmin"] == set()


def test_suggestions_stay_easy_after_illness():
    db.save_settings({**{k: SETTINGS[k] for k in SETTINGS if k not in ("threshold_meta",)}, "suggestions": True})
    services.report_illness(day(-6), day(-1), False, True)
    days = [d for d in services.recommendations(7)["days"] if d.get("workout") and d["date"] < day(6)]
    per_day = {}
    for d in days:
        if d["sport"] != "mobility":
            per_day[d["date"]] = per_day.get(d["date"], 0) + total_duration(d["workout"]["steps"]) / 60
    assert days and all(minutes <= illness.limit(day(-1), iso) for iso, minutes in per_day.items())


def test_wrong_dates_are_refused():
    services.report_illness(day(-3), day(-2), False, True)
    for start, end in ((day(1), None), (day(-1), day(-2)), (day(-1), day(1)), (day(-4), day(-3)), (day(-9), None)):
        with pytest.raises(services.ServiceError):
            services.report_illness(start, end, False, True)
    with pytest.raises(LookupError):
        services.still_ill(99)
