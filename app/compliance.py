"""Compliance: geplant vs. erledigt, Farben wie bei TrainingPeaks (Athlete User Guide).

    grün   80–120 % des Plans
    gelb   50–79 % oder 121–150 %
    orange < 50 % oder > 150 %, oder anderes Training als geplant
    rot    verpasst (Tag vorbei, nichts erledigt)
    grau   ungeplante Aktivität

Am selben Tag und in derselben Sportart wird jede Aktivität einem Workout zugeordnet. Sie gilt grob als dasselbe
Training, wenn der Name passt oder die Dauer ungefähr stimmt und die Härte grob passt (hartes Workout: harte Belastung
erkennbar, lockeres Workout: nicht überwiegend hart). Sonst heißt es „anders als geplant“: 30 min locker sind keine 5×1000 m. Von Hand lässt sich das je Aktivität
festlegen (`plan_link` im Feedback: Workout-ID, 0 = gehört zu keinem Plan).

Prozent und Farbe kommen aus der Dauer: Plan-TSS (aus Tempo/Watt) und Garmin-TSS sind beim Laufen nicht vergleichbar.
Nur von Hand erledigte Workouts ohne Aktivität werden über ihren Ist-TSS bewertet.
"""
import re
from datetime import date

from . import zones
from .workouts import FLAT_TSS_PER_HOUR, estimate_tss, hard_steps, step_pct, total_duration

# Erlaubte Abweichung der Dauer (Ist / Plan), danach ist es nicht mehr dasselbe Training
DURATION_RANGE = {"swim": (0.5, 2.0), "strength": (0.4, 2.0), "mobility": (0.4, 2.0)}
DEFAULT_DURATION_RANGE = (0.6, 1.6)
SHORT_REP_SECONDS = 120  # bei kürzeren Wiederholungen reagiert der Puls kaum, also großzügiger prüfen
MUCH_HARDER_SHARE = 0.15  # lockerer Plan, aber so viel der Zeit hart (Watt/Tempo bzw. Pulszone 4–5): anderes Training
HR_SPORTS = ("run", "ride", "row")  # Puls zum Prüfen (beim Schwimmen zu ungenau)
# Allgemeine Wörter sagen nichts darüber, ob es dasselbe Training ist
NAME_NOISE = {"laufen", "lauf", "radfahren", "rad", "schwimmen", "schwimmbad", "indoor", "locker", "min", "training"}


def color(pct: float) -> str:
    if 80 <= pct <= 120:
        return "green"
    if 50 <= pct <= 150:
        return "yellow"
    return "orange"


def _name_tokens(name: str | None) -> set[str]:
    return {t for t in re.findall(r"\w+", (name or "").lower()) if len(t) > 2 and not t.isdigit() and t not in NAME_NOISE}


def _name_matches(workout: dict, activity: dict) -> bool:
    plan = _name_tokens(workout.get("name"))
    shared = plan & _name_tokens(activity.get("name"))
    return len(shared) >= 2 or (bool(shared) and len(shared) * 2 >= len(plan))


def _duration_problem(workout: dict, seconds: float) -> str | None:
    planned = total_duration(workout.get("steps", []))
    if not planned:
        return None
    low, high = DURATION_RANGE.get(workout.get("sport"), DEFAULT_DURATION_RANGE)
    if low <= seconds / planned <= high:
        return None
    return f"{round(seconds / 60)} statt {round(planned / 60)} min"


def _looks_hard(hard: list[dict], activity: dict, settings: dict) -> bool:
    """Passt die Aktivität zu den harten Schritten? Zuerst das Zielsignal (Watt, Tempo/GAP aus dem Verlauf), nur ohne
    Signal der Puls. Ohne Signal und Puls lässt sich das nicht widerlegen."""
    m = activity.get("metrics") or {}
    hr_zones, mmp, levels = m.get("hr_zones"), m.get("mmp"), m.get("signal_levels")
    if not hr_zones and not mmp and not levels:
        return True
    longest = max(s["duration"] for s in hard)
    short = longest < SHORT_REP_SECONDS
    if mmp and settings.get("ftp"):
        durations = [int(d) for d in mmp if int(d) <= longest]
        target = max(step_pct({"sport": "ride"}, s)[0] for s in hard) / 100 * settings["ftp"]
        if durations and mmp[str(max(durations))] >= 0.9 * target:
            return True
    if levels:  # Watt bzw. Tempo über der Hart-Grenze – kurze Wiederholungen großzügig (Steigerungen)
        planned = sum(s["duration"] for s in hard)
        return levels["hard"] >= (min(60, planned / 2) if short else max(120, 0.5 * planned))
    lthr = settings.get(zones.LTHR_KEY[activity["sport"]]) if activity.get("sport") in HR_SPORTS else None
    if short and lthr and (m.get("max_hr") or 0) >= 0.9 * lthr:
        return True
    if not hr_zones:
        return False
    above_easy = sum(hr_zones[2:])
    return above_easy >= (60 if short else max(180, 0.25 * sum(s["duration"] for s in hard)))


def _much_harder(workout: dict, activity: dict) -> str | None:
    """Lockerer Plan, aber deutlich härter gefahren/gelaufen? Zuerst nach Watt bzw. Tempo (bzw. IF auf dem Rad), nur
    ohne Signal nach Puls (nicht beim Schwimmen – der Puls am Handgelenk ist im Wasser zu ungenau)."""
    m = activity.get("metrics") or {}
    if m.get("signal_levels") or (workout.get("sport") == "ride" and m.get("if")):
        easy, hard = zones.activity_level("ride", {"if": m["if"]}) if m.get("if") else (None, False)
        levels = m.get("signal_levels") or {}
        # Anteil statt fester 10 min: lange hügelige Ausfahrten sammeln die auch bei ruhigem Schnitt (ungeglättete Watt)
        if hard or levels.get("hard", 0) >= max(zones.HARD_MIN_SECONDS, MUCH_HARDER_SHARE * sum(levels.values())):
            return "deutlich härter als geplant (nach " + ("Watt)" if workout.get("sport") == "ride" else "Tempo)")
        return None
    hr_zones = zones.five(m.get("hr_zones"))
    if workout.get("sport") in HR_SPORTS and sum(hr_zones) and sum(hr_zones[3:]) >= MUCH_HARDER_SHARE * sum(hr_zones):
        return "deutlich härter als geplant (nach Puls)"
    return None


def hr_note(workout: dict, activities: list[dict]) -> str | None:
    """Puls als eigener Hinweis neben der Bewertung: der Abgleich Watt/Tempo gegen Puls, wenn er nicht passt, sonst
    bei lockerem Plan viel Zeit in Puls-Zone 4–5, obwohl Watt/Tempo locker waren."""
    for a in activities:
        m = a.get("metrics") or {}
        check = m.get("zone_check")
        if check and not check["fits"]:
            return check["text"]
        zs = zones.five(m.get("hr_zones"))
        if (m.get("signal_levels") and workout.get("sport") in HR_SPORTS and not hard_steps(workout) and sum(zs)
                and sum(zs[3:]) >= MUCH_HARDER_SHARE * sum(zs)):
            return f"Puls zu {round(sum(zs[3:]) / sum(zs) * 100)} % in Zone 4–5, obwohl Watt/Tempo locker waren."
    return None


def _difference(workout: dict, activity: dict, settings: dict) -> str | None:
    """Warum die Aktivität nicht dieses Workout war – None, wenn es grob passt."""
    if _name_matches(workout, activity):
        return None
    problem = _duration_problem(workout, activity.get("duration") or 0)
    if problem:
        return problem
    hard = hard_steps(workout)
    if hard and not _looks_hard(hard, activity, settings):
        return "keine harte Belastung erkennbar"
    if not hard:
        return _much_harder(workout, activity)
    return None


def _pair_sport_day(planned: list[dict], actual: list[dict], settings: dict) -> dict[int, dict]:
    """Ein Tag, eine Sportart → {Workout-ID: {"activities", "reason"}}, reason gesetzt = anders als geplant."""
    def closeness(w, a):  # Namensgleichheit zuerst, dann die ähnlichste Dauer
        planned_sec = total_duration(w.get("steps", [])) or 1
        return (not _name_matches(w, a), abs((a.get("duration") or 0) / planned_sec - 1))

    pairs: dict[int, dict] = {}
    free = list(actual)
    for w, a in sorted(((w, a) for w in planned for a in actual), key=lambda p: closeness(*p)):
        if w["id"] not in pairs and a in free and _difference(w, a, settings) is None:
            pairs[w["id"]] = {"activities": [a], "reason": None}
            free.remove(a)

    # Unterbrochene Aufzeichnung: weitere Stücke gehören dazu, solange das Workout nicht deutlich überschritten wird
    for w in planned:
        pair = pairs.get(w["id"])
        for a in list(free) if pair else []:
            total = sum(x.get("duration") or 0 for x in pair["activities"]) + (a.get("duration") or 0)
            if total <= 1.25 * total_duration(w.get("steps", [])):
                pair["activities"].append(a)
                free.remove(a)

    for w in planned:
        if w["id"] in pairs or not free:
            continue
        reason = _duration_problem(w, sum(a.get("duration") or 0 for a in free))
        if reason is None and len(free) > 1:  # mehrere Stücke ergeben zusammen das Workout
            pairs[w["id"]] = {"activities": free, "reason": None}
            free = []
            continue
        a = min(free, key=lambda x: closeness(w, x)[1])
        pairs[w["id"]] = {"activities": [a], "reason": _difference(w, a, settings)}
        free.remove(a)
    return pairs


def _pair(workouts: list[dict], activities: list[dict], settings: dict) -> dict[int, dict]:
    pairs: dict[int, dict] = {}
    by_id = {w["id"]: w for w in workouts}
    groups: dict[tuple[str, str], dict] = {}
    for w in workouts:
        groups.setdefault((w["date"], w.get("sport")), {"planned": [], "actual": []})["planned"].append(w)
    for a in activities:
        link = (a.get("feedback") or {}).get("plan_link")
        if link == 0:
            continue
        linked = by_id.get(link)
        if linked and linked["date"] == a["date"]:
            pairs.setdefault(link, {"activities": [], "reason": None})["activities"].append(a)
        elif (a["date"], a["sport"]) in groups:
            groups[(a["date"], a["sport"])]["actual"].append(a)
    for group in groups.values():
        planned = [w for w in group["planned"] if w["id"] not in pairs]
        pairs.update(_pair_sport_day(planned, group["actual"], settings))
    return pairs


def evaluate(workouts: list[dict], activities: list[dict], today: date,
             settings: dict | None = None) -> tuple[dict[int, dict], set[str], dict[str, dict]]:
    """→ ({Workout-ID: {"color", "pct", "basis", "match", "reason"}}, {IDs ungeplanter Aktivitäten},
    {Aktivitäts-ID: {"workout_id", "match"}}). match: "same" | "different"."""
    pairs = _pair(workouts, activities, settings or {})
    result, links = {}, {}
    for w in workouts:
        pair = pairs.get(w["id"])
        planned_sec = total_duration(w.get("steps", []))
        if pair:
            match = "different" if pair["reason"] else "same"
            seconds = sum(a.get("duration") or 0 for a in pair["activities"])
            pct = round(seconds / planned_sec * 100) if planned_sec else 100
            result[w["id"]] = {"color": "orange" if pair["reason"] else color(pct), "pct": pct, "basis": "Dauer",
                               "match": match, "reason": pair["reason"],
                               **({"hr_note": note} if (note := hr_note(w, pair["activities"])) else {})}
            for a in pair["activities"]:
                links[a["id"]] = {"workout_id": w["id"], "match": match}
        elif w.get("status") == "done":  # von Hand als erledigt markiert, ohne importierte Aktivität
            planned_tss = estimate_tss(w)
            use_tss = w.get("sport") not in FLAT_TSS_PER_HOUR and w.get("actual_tss") is not None and planned_tss > 0
            pct = round(w["actual_tss"] / planned_tss * 100) if use_tss else 100
            result[w["id"]] = {"color": color(pct), "pct": pct, "basis": "TSS" if use_tss else "Dauer"}
        elif w["date"] < today.isoformat():
            result[w["id"]] = {"color": "red", "pct": 0, "basis": ""}
    return result, {a["id"] for a in activities if a["id"] not in links}, links


def mark_matched(workouts: list[dict], activities: list[dict], today: date, settings: dict) -> list[dict]:
    """Workouts, die per Aktivität erledigt sind, gelten als erledigt (sonst zählen sie zusätzlich als noch geplant)."""
    rating = evaluate(workouts, activities, today, settings)[0]
    return [{**w, "status": "done"} if rating.get(w["id"], {}).get("match") == "same" else w for w in workouts]
