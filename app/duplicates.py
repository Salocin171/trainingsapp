"""Dieselbe Einheit aus zwei Quellen: intervals.icu bekommt oft dieselben Daten wie Garmin. Garmin gewinnt (mit Runden).

Niemand trainiert zweimal gleichzeitig – überschneidet sich eine Einheit von intervals.icu zeitlich mit einer von
Garmin, ist es dieselbe. Das passt auch, wenn Radcomputer und Uhr versetzt gestartet wurden oder ein Triathlon hier als
eine Einheit und dort in Teilen steht.

Ein Triathlon von Garmin besteht aus seinen Teilen (sync/garmin.import_activities); frühere Versionen speicherten ihn als
eine „Sonstiges“-Einheit.
"""
from datetime import timedelta

from . import db
from .analysis import start_of

SAME_START = timedelta(seconds=60)


def _span(activity: dict):
    start = start_of(activity)
    return start and (start, start + timedelta(seconds=activity.get("duration") or 0))


def twin(activity: dict, others: list[dict]) -> dict | None:
    """Die Einheit aus others, die dieselbe ist: gleicher Start oder mindestens die halbe Dauer gleichzeitig."""
    span = _span(activity)
    if not span:
        return None
    for other in others:
        o = _span(other)
        if o and (abs(o[0] - span[0]) <= SAME_START or min(o[1], span[1]) - max(o[0], span[0]) >= (span[1] - span[0]) / 2):
            return other
    return None


def replace_multisport(items: list[dict]) -> None:
    """Als Ganzes gespeicherte Triathlons entfernen, deren Teile (items) gerade importiert wurden. RPE, Notiz und Zuordnung
    wandern zum längsten Teil."""
    parts: dict[str, list[dict]] = {}
    for a in items:
        if whole := a["metrics"].get("multisport"):
            parts.setdefault(whole, []).append(a)
    for whole, mine in parts.items():
        feedback = db.get_feedback(whole)
        if not db.delete_activity(whole):
            continue
        db.undelete_activity(whole)  # ersetzt, nicht von Hand gelöscht: sonst kämen die Teile nicht wieder
        longest = max(mine, key=lambda a: a["duration"])["id"]
        db.save_feedback(longest, {**feedback, **db.get_feedback(longest)})


def _is_empty(activity: dict) -> bool:
    """Leere Hülle einer Strava-Einheit (siehe sync/intervals.py), von früheren Versionen noch importiert."""
    return not (activity["duration"] or activity["tss"] or activity["distance"])


def clean_up() -> set[str]:
    """Doppelte und leere Einheiten von intervals.icu löschen → ihre Kennungen. Gelöschte holt kein Import zurück;
    RPE, Notiz und Zuordnung wandern zur Garmin-Einheit, falls dort nichts steht."""
    activities = db.list_activities("0001-01-01", "9999-12-31")
    garmin = [a for a in activities if a["id"].startswith("garmin:")]
    removed = set()
    for a in activities:
        if not a["id"].startswith("intervals:"):
            continue
        same = twin(a, garmin)
        if same and a["feedback"]:
            db.save_feedback(same["id"], {**a["feedback"], **same["feedback"]})
        if same or _is_empty(a):
            db.delete_activity(a["id"])
            removed.add(a["id"])
    return removed
