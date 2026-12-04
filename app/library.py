"""Planen: Workouts kopieren (einzeln oder eine ganze Woche) und eigene Workout-Bibliothek. Reine Funktionen.

Eine Kopie bzw. ein Bibliothekseintrag übernimmt nur den Inhalt des Workouts (COPY_KEYS) – nie Sync-Infos (sonst
würde die Kopie das Original auf Garmin & Co. überschreiben oder löschen), Status, Ist-Werte oder Feedback.
"""
import copy
from datetime import date, timedelta

COPY_KEYS = ("sport", "name", "description", "target", "template", "steps", "circuit")
MAX_COPIES = 60


def blueprint(workout: dict) -> dict:
    """Nur der Inhalt: Sport, Name, Beschreibung, Ziel, Vorlage, Schritte, Zirkel."""
    return {k: copy.deepcopy(workout[k]) for k in COPY_KEYS if workout.get(k) is not None}


def copy_to(workout: dict, day: str) -> dict:
    """Neues, geplantes Workout mit dem Inhalt von `workout` am Tag `day` (JJJJ-MM-TT)."""
    return {**blueprint(workout), "date": date.fromisoformat(day).isoformat(), "status": "planned"}


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def shift_week(workouts: list[dict], source: date, target: date) -> list[dict]:
    """Workouts der Woche von `source` in die Woche von `target` kopieren (gleicher Wochentag)."""
    offset = week_start(target) - week_start(source)
    return [copy_to(w, (date.fromisoformat(w["date"]) + offset).isoformat()) for w in workouts]
