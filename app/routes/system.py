"""Einstellungen, Verbindungen, Import, Analyse, Einrichtung, Autostart und Updates."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from .. import autostart, config, db, exercises, insights, periodization, plan_import, services, updater, zones
from ..schemas import (FtpTestDecisionIn, GarminLoginIn, IntervalsSetupIn, ManualActivityIn, NoticeSeenIn, SettingsIn,
                       SetupEstimateIn, ZonesIn)
from ..sync import TARGETS
from ..workouts import FLAT_TSS_PER_HOUR

router = APIRouter(prefix="/api")

DAY_OR_MONTH = r"^(\d{4}-(0[1-9]|1[0-2])(-(0[1-9]|[12]\d|3[01]))?)?$"


def local_only() -> None:
    """Greift in diesen Computer ein (Update, Autostart, Kalender-App) – online darf das kein Nutzer."""
    if config.ONLINE_HOST:
        raise HTTPException(404, "Gibt es in der Online-Version nicht")


LOCAL_ONLY = [Depends(local_only)]


@router.get("/meta")
def meta():
    """Konstanten, die auch die Oberfläche braucht – damit sie nicht doppelt in app.js stehen."""
    return {
        "flat_tss_per_hour": FLAT_TSS_PER_HOUR,
        "strength_rpe": zones.STRENGTH_RPE,  # Anstrengung, für die der Wert bei Kraft gilt
        "circuit_limits": plan_import.CIRCUIT_LIMITS,
        "exercise_limits": plan_import.EXERCISE_LIMITS,
        # Garmin-Übungen: Zuordnung frei geschriebener Namen (wie beim Senden) und zusätzliche Suchbegriffe;
        # den Katalog selbst lädt die Oberfläche aus /static/garmin-exercises.json
        "exercise_patterns": exercises.PATTERNS,
        "exercise_aliases": exercises.ALIASES,
        "exercise_common": exercises.COMMON,
        "race_types": periodization.RACE_TYPES,
        "main_sports": db.MAIN_SPORTS,
        "default_patterns": db.DEFAULT_PATTERNS,
        # Kalender-App (AppleScript) gibt es nur auf dem Mac – die Oberfläche blendet sie sonst aus
        "platform": "online" if config.ONLINE_HOST else "mac" if config.IS_MAC else "windows" if config.IS_WINDOWS else "other",
        "mac_calendar": config.IS_MAC and not config.ONLINE_HOST,
        # Schwellen: harte Grenzen, Herkunft, Niveaus der Einrichtung, Standardwerte (Platzhalter) und das Zonenmodell
        "threshold_limits": zones.THRESHOLD_LIMITS,
        "threshold_labels": zones.THRESHOLD_LABELS,
        "threshold_sources": zones.SOURCES,
        "threshold_unconfirmed": zones.UNCONFIRMED,
        "threshold_defaults": {k: db.DEFAULT_SETTINGS[k] for k in zones.THRESHOLD_KEYS},
        "levels": zones.LEVELS,
        "lthr_keys": zones.LTHR_KEY,
        "zone_model": zones.zone_table(),
        "distributions": insights.DISTRIBUTIONS,
    }


# --- Einstellungen & Status --------------------------------------------------

@router.get("/settings")
def get_settings():
    return services.settings_with_hints()


@router.put("/settings")
def put_settings(values: SettingsIn):
    return services.save_settings(values.model_dump(exclude_unset=True))


@router.post("/settings/garmin")
def refresh_settings_from_garmin():
    """Leistungswerte aus Garmin übernehmen (die Oberfläche ruft das bei jedem Öffnen auf)."""
    return {**services.refresh_settings_from_garmin(), "settings": services.settings_with_hints()}


@router.get("/notice")
def get_notice():
    """Einmaliger Hinweis nach einem Update (None = nichts Neues)."""
    return services.update_notice()


@router.post("/notice/seen")
def post_notice_seen(body: NoticeSeenIn):
    return services.notice_seen(body.confirm)


@router.get("/status")
def get_status():
    return services.connected()


@router.get("/calendars", dependencies=LOCAL_ONLY)
def mac_calendars():
    """Kalender der Kalender-App des Macs (für die Auswahl, wohin Trainings eingetragen werden)."""
    try:
        return TARGETS["calendar"].calendars()
    except Exception as e:  # noqa: BLE001 – z. B. fehlende Berechtigung
        raise HTTPException(502, str(e)) from e


# --- Import & Analyse ----------------------------------------------------------
# „-> dict“ an großen Antworten: FastAPI schreibt das JSON dann direkt, ohne jeden Wert vorher einzeln umzuwandeln

@router.post("/import/{source}")
def import_data(source: str, days: int = 120):
    return services.import_activities(source, days)


@router.post("/activities/file")
async def upload_activity(request: Request, name: str, sport: str = ""):
    """FIT-, GPX- oder TCX-Datei als Aktivität speichern. Die Datei kommt als roher Body (kein Formular nötig)."""
    return services.import_file(name, await request.body(), sport)


@router.post("/activities/manual")
def add_manual_activity(body: ManualActivityIn):
    return services.add_manual_activity(body.model_dump())


@router.get("/zones/sources")
def zone_sources():
    """Eigene Daten zum Vorausfüllen des Zonenrechners (Wettkämpfe, Garmin-Prognosen, Leistungskurve, Einstellungen)."""
    return services.zone_sources()


@router.post("/zones")
def calculate_zones(body: ZonesIn):
    """Schwellen und Trainingszonen aus Wettkampf- und Testergebnissen schätzen (Modelle siehe app/zones.py)."""
    return services.zones_calculate(body.model_dump())


@router.get("/ftp-test")
def ftp_test():
    return services.ftp_test_pending()


@router.post("/ftp-test/{activity_id}")
def ftp_test_decide(activity_id: str, body: FtpTestDecisionIn):
    try:
        return services.ftp_test_decide(activity_id, body.accept)
    except services.ServiceError as e:
        raise HTTPException(409, str(e)) from None


@router.get("/analysis")
def get_analysis(refresh: bool | None = None) -> dict:
    """Efficiency Factor, Zonen, Leistungskurve (aus importierten Aktivitäten) und Garmin-Kennzahlen (gecacht)."""
    return services.analysis_data(refresh)


@router.get("/insights")
def get_insights(period: str = "", first: Annotated[str, Query(pattern=DAY_OR_MONTH)] = "",
                 last: Annotated[str, Query(pattern=DAY_OR_MONTH)] = "", unit: str = "week", sports: str = "",
                 year: Annotated[int | None, Query(ge=1990, le=2100)] = None, preload: int = 0) -> dict:
    """Analyse-Seite: Zeitraum relativ (period: 1w, 4w, 3m, 6m, year, 12m) oder von/bis (first, last: Tag oder Monat),
    Auflösung (unit: day, week, month, quarter), Sportarten (Komma-Liste, leer = alle), Jahr der Heatmap, Vorbelastung in kJ."""
    if not period and not (first and last):
        period = "3m"
    return services.insights_data(period, first, last, unit, [s for s in sports.split(",") if s], year, preload)


@router.get("/season")
def get_season():
    """Saisonprofil für die Kopfleiste: Fitness und Ermüdung bis zum Wettkampf, Blöcke und Wettkämpfe."""
    return services.season()


# --- Einrichtung (erster Start) und Autostart -----------------------------------

@router.post("/setup/garmin")
def setup_garmin(body: GarminLoginIn):
    return services.setup_garmin(body.email, body.password, body.code)


@router.post("/setup/intervals")
def setup_intervals(body: IntervalsSetupIn):
    return services.setup_intervals(body.api_key, body.athlete_id)


@router.post("/setup/estimate")
def setup_estimate(body: SetupEstimateIn):
    """Startwerte aus Geburtsjahr, Geschlecht und Niveau (nichts wird gespeichert)."""
    return services.setup_estimate(body.birth_year, body.sex, body.level, body.weight)


@router.get("/setup/autostart")
def autostart_status():
    return autostart.status()


@router.post("/setup/autostart", dependencies=LOCAL_ONLY)
def autostart_install():
    try:
        return autostart.install()
    except RuntimeError as e:
        raise HTTPException(400, str(e)) from None


# --- Updates von GitHub --------------------------------------------------------

@router.get("/update", dependencies=LOCAL_ONLY)
def update_status(force: bool = False):
    return updater.status(force)


@router.post("/update", dependencies=LOCAL_ONLY)
def update_apply():
    try:
        return updater.apply()
    except updater.UpdateError as e:
        raise HTTPException(409, str(e)) from None
