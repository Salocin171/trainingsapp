"""Ziele für die Workout-Übertragung. Neues Ziel = Modul mit push()/remove() + Eintrag hier."""
from . import garmin, intervals, maccal, zwift

TARGETS = {
    "garmin": garmin,       # → Garmin-Uhr / -Radcomputer (über Garmin-Connect-Kalender)
    "intervals": intervals, # → Wahoo u. a. (über intervals.icu); liefert auch Aktivitäten von Polar, Suunto, Coros …
    "zwift": zwift,         # → Zwift (lokale .zwo-Datei)
    "calendar": maccal,     # → Kalender-App des Macs (iCloud, Outlook … – je nach gewähltem Kalender)
}


# Sportarten, die ein Ziel versteht (fehlt der Eintrag: alle)
SUPPORTED_SPORTS = {"zwift": {"ride"}}  # Laufen in Zwift nutzt kaum jemand


def supports(target: str, sport: str) -> bool:
    return sport in SUPPORTED_SPORTS.get(target, {sport})


def status(settings: dict) -> dict:
    """Welche Ziele eingerichtet sind. settings: aktuelle Einstellungen (Zwift-Ordner, Kalender)."""
    try:
        zwift_ok = zwift.workouts_dir(settings.get("zwift_dir", "")).is_dir()
    except RuntimeError:
        zwift_ok = False
    return {"garmin": garmin.is_connected(), "intervals": intervals.is_connected(settings), "zwift": zwift_ok,
            "calendar": maccal.is_connected(settings)}
