"""Kalender, Workouts, Übertragung an Geräte, Feedback zu Aktivitäten, Vorlagen."""
from fastapi import APIRouter, HTTPException

from .. import db, library, services, templates
from ..schemas import ApplyLibraryIn, BulkSyncIn, CopyIn, CopyWeekIn, FeedbackIn, LibraryIn, PlanLinkIn, SyncIn, WorkoutIn
from ..sync import TARGETS
from ..workouts import summarize
from . import workout_or_404

router = APIRouter(prefix="/api")


@router.get("/calendar")
def calendar(start: str, end: str) -> dict:
    return services.calendar(start[:10], end[:10])


@router.post("/workouts")
def save_workout(body: WorkoutIn):
    existing = db.get_workout(body.id) if body.id else {}
    if body.id and not existing:
        raise HTTPException(404, "Workout nicht gefunden")
    if unknown := set(body.targets or []) - TARGETS.keys():
        raise HTTPException(400, f"Unbekannte Ziele: {unknown}")
    return services.store_workout({**(existing or {}), **body.model_dump(exclude={"targets"})}, chosen=body.targets)


@router.get("/workouts/{workout_id}")
def get_workout(workout_id: int):
    return services.workout_details(workout_or_404(workout_id))


@router.delete("/workouts/{workout_id}")
def delete_workout(workout_id: int):
    return {"ok": True, "errors": services.remove_workout(workout_or_404(workout_id))}


@router.post("/workouts/{workout_id}/sync")
def sync_workout(workout_id: int, body: SyncIn):
    workout = workout_or_404(workout_id)
    unknown = set(body.targets) - TARGETS.keys()
    if unknown:
        raise HTTPException(400, f"Unbekannte Ziele: {unknown}")
    return services.sync_workout(workout, body.targets)


@router.post("/workouts/{workout_id}/copy")
def copy_workout(workout_id: int, body: CopyIn):
    """Kopien auf anderen Tagen anlegen (ohne Sync-Infos – jede Kopie wird ein eigenes Workout auf den Geräten)."""
    return services.copy_workout(workout_or_404(workout_id), [d.isoformat() for d in body.dates])


@router.post("/weeks/copy")
def copy_week(body: CopyWeekIn):
    return services.copy_week(body.source, body.target)


# --- Eigene Vorlagen ------------------------------------------------------------

@router.get("/library")
def list_library():
    return [summarize(x) for x in library.unique(db.list_library())]


@router.post("/library")
def add_to_library(body: LibraryIn):
    workout = workout_or_404(body.workout_id) if body.workout_id else body.workout
    if not workout:
        raise HTTPException(400, "workout_id oder workout fehlt")
    try:
        return summarize(services.add_to_library(workout, body.name, body.id))
    except LookupError as e:
        raise HTTPException(404, str(e)) from None


@router.delete("/library/{item_id}")
def delete_library(item_id: int):
    try:
        services.remove_from_library(item_id)
    except LookupError as e:
        raise HTTPException(404, str(e)) from None
    return {"ok": True}


@router.post("/library/{item_id}/apply")
def apply_library(item_id: int, body: ApplyLibraryIn):
    item = db.get_library(item_id)
    if not item:
        raise HTTPException(404, "Nicht in der Bibliothek")
    return services.apply_library(item, body.date.isoformat())


@router.post("/sync/bulk")
def bulk_sync(body: BulkSyncIn):
    return services.bulk_sync(body.target, body.days, body.resend)


@router.post("/nutrition")
def nutrition_plan(body: WorkoutIn):
    """Verpflegung vor/während/nach einer (auch ungespeicherten) Einheit, z. B. für Vorschläge."""
    return services.nutrition_plan(body.model_dump())


@router.put("/activities/{activity_id}/feedback")
def save_activity_feedback(activity_id: str, body: FeedbackIn):
    """RPE / Befinden / Notiz zu einer importierten Aktivität (leer = löschen)."""
    services.save_activity_feedback(activity_id, body.model_dump())
    return {"ok": True}


@router.put("/activities/{activity_id}/plan")
def link_activity(activity_id: str, body: PlanLinkIn):
    """Zuordnung Aktivität ↔ geplantes Workout von Hand festlegen, wenn die Erkennung danebenliegt."""
    services.link_activity(activity_id, body.workout_id)
    return {"ok": True}


@router.delete("/activities/{activity_id}")
def delete_activity(activity_id: str):
    """Importierte Aktivität aus der App löschen (z. B. doppelt hochgeladen); spätere Importe überspringen sie."""
    if not db.delete_activity(activity_id):
        raise HTTPException(404, "Aktivität nicht gefunden")
    return {"ok": True}


@router.get("/activities/{activity_id}/laps")
def activity_laps(activity_id: str):
    """Abschnitte einer Aktivität: Zwischenzeiten, Puls und Pace/Leistung je Intervall, mit Ziel aus dem Plan."""
    try:
        return services.activity_laps(activity_id)
    except LookupError as e:
        raise HTTPException(404, str(e)) from None


@router.get("/activities/{activity_id}/route")
def activity_route(activity_id: str):
    """GPS-Punkte einer Aktivität [[Breite, Länge, Höhe, Meter]], leer ohne GPS."""
    try:
        return services.activity_route(activity_id)
    except LookupError as e:
        raise HTTPException(404, str(e)) from None


@router.get("/templates")
def list_templates():
    return [{"key": k, "name": t.name, "min": t.min, "max": t.max, "hard": t.hard, "sports": t.sports,
             "limits": {s: templates.limits(k, s) for s in t.sports}}
            for k, t in templates.TEMPLATES.items()]


@router.get("/templates/{kind}")
def build_template(kind: str, sport: str = "ride", minutes: int = 60):
    if kind not in templates.TEMPLATES:
        raise HTTPException(404, "Unbekannte Vorlage")
    return summarize(services.build_template(kind, sport, minutes))


@router.get("/lifts")
def list_lifts():
    """Gewichte je Übung aus erledigten Kraft-Einheiten, dazu der Vorschlag für das nächste Mal."""
    return services.lifts()
