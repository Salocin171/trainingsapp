"""Belastung, Vorschläge, Konflikte mit Wettkämpfen, Wochenstunden und Ziele (Seitenleiste)."""
from fastapi import APIRouter, HTTPException

from .. import db, services, volume
from ..schemas import ApplyConflictsIn, GoalIn, IllnessIn, RecoveredIn
from ..workouts import summarize

router = APIRouter(prefix="/api")


@router.get("/load")
def load(days: int = 90):
    return services.load_series(days)


@router.get("/recommendations")
def recommendations(horizon: int = 7):
    return services.recommendations(horizon)


@router.get("/conflicts")
def list_conflicts():
    """Geplante Workouts, die nicht zu Taper/Erholung eines Wettkampfs passen – mit Änderungsvorschlag."""
    return [{**c, "proposal": summarize(c["proposal"]) if c["proposal"] else None} for c in services.current_conflicts()]


@router.post("/conflicts/apply")
def apply_conflicts(body: ApplyConflictsIn):
    return services.apply_conflicts(body.workout_ids)


@router.get("/weeks")
def weeks(before: int | None = None, after: int | None = None):
    """Wochenstunden; ohne Angabe zwei ganze Belastungszyklen (vorheriger + laufender)."""
    return services.weeks(before, after)


@router.get("/week-summary")
def week_summary(start: str):
    """Statistik einer Woche (Montag oder beliebiger Tag der Woche, JJJJ-MM-TT) für die Wochenansicht."""
    try:
        return services.week_summary(start[:10])
    except ValueError:
        raise HTTPException(400, "Datum im Format JJJJ-MM-TT erwartet") from None


@router.get("/goals")
def list_goals():
    return services.goals()


@router.post("/goals")
def save_goal(body: GoalIn):
    if body.period not in volume.GOAL_PERIODS or body.metric not in volume.GOAL_METRICS:
        raise HTTPException(400, "Unbekannter Zeitraum oder Einheit")
    if body.period == "custom" and not (body.start and body.end and body.start <= body.end):
        raise HTTPException(400, "Für einen eigenen Zeitraum Start- und Enddatum angeben")
    return db.save_goal(body.model_dump())


@router.delete("/goals/{goal_id}")
def delete_goal(goal_id: int):
    db.delete_goal(goal_id)
    return {"ok": True}


# --- Krankheit ------------------------------------------------------------------

@router.get("/illness")
def list_illnesses():
    return services.illnesses()


@router.post("/illness")
def report_illness(body: IllnessIn):
    return services.report_illness(body.start, body.end, body.fever, body.easy)


@router.post("/illness/devices")
def update_devices(skip: int = 0):
    """Geräte stückweise an den Plan angleichen (krank: abräumen, gesund: wieder senden)."""
    return services.update_devices(max(0, skip))


@router.post("/illness/{illness_id}/still")
def still_ill(illness_id: int):
    return _found(services.still_ill, illness_id)


@router.post("/illness/{illness_id}/recovered")
def recovered(illness_id: int, body: RecoveredIn):
    return _found(services.recover, illness_id, body.end, body.fever, body.easy)


@router.delete("/illness/{illness_id}")
def delete_illness(illness_id: int):
    """Krankmeldung zurücknehmen: herausgenommene Trainings kommen wieder in den Plan."""
    return _found(services.delete_illness, illness_id)


def _found(action, *args):
    try:
        return action(*args)
    except LookupError as e:
        raise HTTPException(404, str(e)) from None
