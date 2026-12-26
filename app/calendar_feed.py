"""Geplante Workouts als Kalender-Abo (iCal) – nur Online-Version, die keine Kalender-App steuern kann (sync/maccal.py)."""
from datetime import date, datetime, timedelta, timezone

from . import config, db
from .sync.maccal import event_text

PAST_DAYS = 90  # ältere Termine verschwinden aus dem Abo


def ics(today: date | None = None) -> bytes:
    """Alle Workouts ab PAST_DAYS vor heute als ganztägige Termine, wie beim Eintragen in die Kalender-App."""
    from icalendar import Calendar, Event  # erst hier: wird sonst nicht gebraucht

    settings = db.get_settings()
    first = (today or date.today()) - timedelta(days=PAST_DAYS)
    ill = any(not i["end"] for i in db.list_illnesses())  # krank: kommende Trainings sind pausiert
    cal = Calendar()
    for key, value in (("prodid", "-//Trainingsapp//DE"), ("version", "2.0"), ("x-wr-calname", "Trainingsplan"),
                       ("x-published-ttl", "PT1H")):  # Bitte um stündlichen Abruf; nicht jedes Programm hält sich daran
        cal.add(key, value)
    for w in db.list_workouts(first.isoformat(), "9999-12-31"):
        if ill and w.get("status") != "done" and w["date"] >= (today or date.today()).isoformat():
            continue
        title, description = event_text(w, settings)
        day = date.fromisoformat(w["date"])
        event = Event()
        for key, value in (("uid", f"workout-{w['id']}@{config.ONLINE_HOST}"), ("dtstamp", datetime.now(timezone.utc)),
                           ("dtstart", day), ("dtend", day + timedelta(days=1)), ("summary", title),
                           ("description", description), ("transp", "TRANSPARENT")):  # blockiert den Tag nicht als „belegt“
            event.add(key, value)
        cal.add_component(event)
    return cal.to_ical()
