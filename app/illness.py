"""Krankheit: wie lange der Wiedereinstieg locker bleibt und wie geplante Trainings dafür kürzer werden.

Reine Funktionen ohne Datenbank; der Ablauf (Pause, Geräte, Rückfrage beim Öffnen) steht in services.py.

Grundlage: Schwellnus et al. 2022 (IOC-Konsens zu Atemwegsinfekten, BJSM). Erst wieder trainieren, wenn die Beschwerden in
Ruhe weg sind, mit 10–20 min locker beginnen und nur bei unauffälligem Verlauf steigern. Nach Fieber oder Gliederschmerzen
intensives Training frühestens nach 2–4 Wochen und ärztlich abgeklärt. Wie viele Tage nach einem leichten Infekt und wie
schnell der Umfang steigt, ist eine eigene Annahme: so viele lockere Tage wie Krankheitstage, jeden Tag 20 min mehr."""
from datetime import date, timedelta

from . import templates
from .conflicts import replacement
from .workouts import total_duration

EASY_DAYS = (2, 7)     # leichter Infekt: mindestens, höchstens
FEVER_EASY_DAYS = 14
STEP_MINUTES = 20      # am 1. Tag höchstens 20 min, am 2. 40 min …
RECOVERY_DAYS = 2      # so lange „Regeneration“, danach Grundlage


def easy_until(start: str, end: str, fever: bool) -> str:
    """Letzter Tag ohne Intensität; end = letzter Krankheitstag."""
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    low, high = EASY_DAYS
    days = FEVER_EASY_DAYS if fever else min(max((last - first).days + 1, low), high)
    return (last + timedelta(days=days)).isoformat()


def limit(end: str, day: str) -> int:
    """So viele Minuten sind an diesem Tag nach der Krankheit höchstens drin."""
    return STEP_MINUTES * (date.fromisoformat(day) - date.fromisoformat(end)).days


def comeback(workouts: list[dict], end: str, until: str) -> list[tuple[dict, dict | None]]:
    """Trainings, die im Wiedereinstieg (nach end bis until) zu hart oder zu lang sind → [(Training, Ersatz)], Ersatz None =
    fällt weg. Dehnen bleibt. Mehrere Trainings am Tag teilen sich die Minuten."""
    left: dict[str, int] = {}
    out = []
    for w in sorted(workouts, key=lambda w: w["date"]):
        day, sport = w["date"], w.get("sport")
        if not end < day <= until or sport == "mobility":
            continue
        room = left.setdefault(day, limit(end, day))
        minutes = round(total_duration(w.get("steps", [])) / 60)
        if w.get("status") != "done" and (minutes > room or templates.is_hard_workout(w)):
            kind = "recovery" if room <= STEP_MINUTES * RECOVERY_DAYS else "endurance"
            shorter = min(minutes, room)
            if sport not in templates.ENDURANCE_SPORTS or shorter < templates.limits(kind, sport)[0]:
                out.append((w, None))
                continue
            out.append((w, replacement(w, kind, sport, shorter, "der Krankheit")))
            minutes = shorter
        left[day] = room - minutes
    return out
