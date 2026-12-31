"""Abschnitte einer erledigten Einheit: Zwischenzeiten, Puls, Pace/Leistung je Intervall – mit Ziel aus dem Plan.

Vier Wege, je nachdem, was Garmin liefert:
    steps  Workout lief auf der Uhr: Runden tragen den Workout-Schritt (wktStepIndex). Runden desselben Schritts
           werden zusammengefasst (z. B. 1000 m Auto-Runde + Rest), jeder Abschnitt bekommt sein Ziel aus dem Plan.
    plan   Keine Schritt-Runden, aber ein zugeordnetes Workout (typisch Rolle mit Zwift/ERG): der Verlauf wird nach
           den geplanten Schrittdauern ab Start der Aufzeichnung geschnitten.
    splits Nur eine Runde für die ganze Einheit (typisch Triathlon): der Verlauf wird nach Strecke geschnitten.
    laps   Sonst die Runden, wie sie sind (Auto-Runden pro km, Schwimmserien mit Pausen).

Reine Funktionen ohne Datenbank und Netz; Runden/Verlauf kommen aus sync/garmin.parse_laps bzw. parse_stream.
"""
from . import zones
from .workouts import step_target

TARGET_TOLERANCE = 0.02  # 2 % Spielraum, bevor ein Abschnitt als „außerhalb“ gilt
RATED_KINDS = ("interval", "steady")  # Pausen, Ein- und Auslaufen dürfen lockerer sein – dort keine Bewertung
STEP_COVERAGE = 0.8  # so viel der Zeit müssen Runden mit Workout-Schritt abdecken (sonst lief das Workout nicht mit)
PLAN_CUT_SPORTS = ("ride",)  # Rolle: Workouts laufen exakt nach Zeit; Laufen/Schwimmen weichen davon ab
SPLIT_METERS = {"run": 1000, "ride": 5000, "swim": 500, "row": 1000}  # Länge der Abschnitte, wenn es keine Runden gibt
HR_RATE_SECONDS = 180  # kürzere Abschnitte nicht nach Puls bewerten – der Puls hinkt 2–3 min hinterher


def fit_steps(steps: list[dict]) -> list[dict | None]:
    """Workout-Schritte in der Nummerierung der Uhr (FIT): Wiederholungen erst ihre Schritte, dann die Gruppe selbst.
    Index = wktStepIndex der Runden; None = Wiederholungsgruppe (kommt in Runden nicht vor)."""
    out: list[dict | None] = []
    for s in steps:
        if s.get("kind") == "repeat":
            out += fit_steps(s.get("steps", []))
            out.append(None)
        else:
            out.append(s)
    return out


def _leaf_steps(steps: list[dict]) -> list[tuple[dict, int]]:
    """Geplante Schritte in Ausführungsreihenfolge mit ihrem FIT-Index (zum Gruppieren gleicher Intervalle)."""
    index = {id(s): i for i, s in enumerate(fit_steps(steps)) if s is not None}
    out = []

    def walk(items):
        for s in items:
            if s.get("kind") == "repeat":
                for _ in range(int(s.get("count", 1))):
                    walk(s.get("steps", []))
            else:
                out.append((s, index[id(s)]))
    walk(steps)
    return out


def target_range(step: dict | None, workout: dict, settings: dict) -> dict | None:
    """Zielbereich eines geplanten Schritts in echten Einheiten: power (W), hr (bpm) oder pace (Geschwindigkeit m/s)."""
    if not step:
        return None
    sport = workout.get("sport")
    low, high = float(step.get("low", 0)), float(step.get("high", step.get("low", 0)))
    if not low or sport not in ("swim", "ride", "run", "row"):
        return None
    t = zones.absolute_target(sport, step_target(workout, step), low, high, settings)
    return {k: t[k] for k in ("type", "low", "high")} if t else None


def _value_for(segment: dict, kind: str):
    """Messwert zum Zieltyp; Tempo steigungsbereinigt (GAP), falls vorhanden – bergauf sonst immer „zu langsam“."""
    return {"power": segment.get("power"), "hr": segment.get("hr"),
            "pace": segment.get("gap") or segment.get("speed")}.get(kind)


def in_target(segment: dict, target: dict | None) -> bool | None:
    value = _value_for(segment, target["type"]) if target else None
    if not value or (target["type"] == "hr" and (segment.get("duration") or 0) < HR_RATE_SECONDS):
        return None
    return target["low"] * (1 - TARGET_TOLERANCE) <= value <= target["high"] * (1 + TARGET_TOLERANCE)


def hr_check(segment: dict, sport: str, settings: dict) -> dict | None:
    """Puls des Abschnitts gegen die Watt- bzw. Tempozone – auch wenn der Puls nicht das Ziel ist."""
    if (segment.get("duration") or 0) < HR_RATE_SECONDS or segment.get("kind") == "rest":
        return None
    value = segment.get("power") if sport == "ride" else segment.get("gap") or segment.get("speed")
    return zones.section_check(sport, value, segment.get("hr"), settings)


def _weighted(parts: list[dict], key: str) -> float | None:
    """Zeitgewichteter Mittelwert (Puls, Leistung, Kadenz) über Runden."""
    pairs = [(p[key], p.get("duration") or 0) for p in parts if p.get(key)]
    seconds = sum(d for _, d in pairs)
    return round(sum(v * d for v, d in pairs) / seconds, 1) if seconds else None


def combine(parts: list[dict]) -> dict:
    """Mehrere Runden zu einem Abschnitt: Summen für Zeit/Strecke, zeitgewichtete Mittel, Maxima."""
    duration = sum(p.get("duration") or 0 for p in parts)
    distance = sum(p.get("distance") or 0 for p in parts)
    out = {
        "start": parts[0].get("start"), "duration": round(duration, 1), "distance": round(distance, 1),
        "speed": round(distance / duration, 3) if distance and duration else None,
        "gap": _weighted(parts, "gap"), "hr": _weighted(parts, "hr"),
        "max_hr": max((p["max_hr"] for p in parts if p.get("max_hr")), default=None),
        "power": _weighted(parts, "power"), "cadence": _weighted(parts, "cadence"),
        # NP lässt sich aus Runden nicht exakt mitteln – nur bei einer einzelnen Runde übernehmen
        "np": parts[0].get("np") if len(parts) == 1 else None,
        "swolf": _weighted(parts, "swolf"),
        "strokes": sum(p["strokes"] for p in parts if p.get("strokes")) or None,
        "stroke": parts[0].get("stroke"),
    }
    return {k: v for k, v in out.items() if v is not None}


def _from_steps(laps: list[dict], workout: dict | None) -> list[dict]:
    """Runden mit Workout-Schritt: aufeinanderfolgende Runden desselben Schritts zusammenfassen."""
    plan = fit_steps(workout.get("steps", [])) if workout else []
    groups: list[list[dict]] = []
    for lap in laps:
        if groups and groups[-1][-1].get("step") == lap.get("step") and groups[-1][-1].get("kind") == lap.get("kind"):
            groups[-1].append(lap)
        else:
            groups.append([lap])
    segments = []
    for g in groups:
        step_index = g[0].get("step")
        planned = plan[step_index] if step_index is not None and 0 <= step_index < len(plan) else None
        segments.append({**combine(g), "kind": g[0].get("kind") or (planned or {}).get("kind"), "group": step_index,
                         "laps": len(g), "planned": planned})
    return segments


def _cut(stream: dict, start: float, stop: float) -> dict | None:
    """Ausschnitt des Verlaufs von start bis stop (Sekunden) mit Mittelwerten wie eine Runde."""
    idx = [i for i, x in enumerate(stream["t"]) if start <= x < stop]
    if not idx:
        return None

    def avg(key, digits=1):
        values = [v for i in idx if key in stream and ((v := stream[key][i]) or v == 0 and key == "power")]  # Rollen zählt mit
        return round(sum(values) / len(values), digits) if values else None
    duration = min(stop, stream["t"][-1]) - start
    dist = stream.get("distance")
    distance = (dist[idx[-1]] or 0) - (dist[idx[0]] or 0) if dist else 0
    seg = {"start": round(start), "duration": round(duration, 1), "distance": round(distance, 1),
           "speed": round(distance / duration, 3) if distance and duration else None,
           "gap": avg("gap", 3), "hr": avg("hr"), "power": avg("power"), "cadence": avg("cadence"),
           "max_hr": max((stream["hr"][i] for i in idx if "hr" in stream and stream["hr"][i]), default=None)}
    return {k: v for k, v in seg.items() if v is not None}


def _splits(stream: dict, sport: str) -> list[dict]:
    """Verlauf nach Strecke schneiden, z. B. je 1 km. to = Meter ab Start am Ende des Abschnitts. Die Zeit an der Grenze
    liegt zwischen zwei Messpunkten (alle paar Sekunden) und wird dazwischen linear gerechnet."""
    points = [(t, d) for t, d in zip(stream["t"], stream.get("distance") or []) if d is not None]
    points = [(t, d - points[0][1]) for t, d in points]  # im Triathlon zählt Garmin die Strecke über alle Teile weiter
    step = SPLIT_METERS.get(sport)
    if not step or not points or points[-1][1] < 2 * step:
        return []
    marks, goal = points[:1], step  # (Sekunde, Meter)
    for (t0, d0), (t1, d1) in zip(points, points[1:]):
        while d0 < goal <= d1:
            marks.append((t0 + (t1 - t0) * (goal - d0) / (d1 - d0), goal))
            goal += step
    if points[-1][1] - marks[-1][1] >= step / 20:  # Rest am Ende, ein paar Meter fallen weg
        marks.append(points[-1])
    out = []
    for (start, before), (stop, to) in zip(marks, marks[1:]):
        if seg := _cut(stream, start, stop):
            out.append({**seg, "distance": round(to - before, 1), "speed": round((to - before) / (stop - start), 3),
                        "to": round(to), "laps": 1})
    return out


def _from_plan(stream: dict, workout: dict) -> list[dict]:
    """Verlauf nach den geplanten Schrittdauern schneiden (ab Start der Aufzeichnung)."""
    t = stream["t"]
    end = t[-1] if t else 0
    segments, start = [], 0.0
    for step, group in _leaf_steps(workout.get("steps", [])):
        stop = start + float(step.get("duration", 0))
        if start >= end:
            break
        if seg := _cut(stream, start, stop):
            segments.append({**seg, "kind": step.get("kind"), "group": group, "laps": 1, "planned": step})
        start = stop
    if end - start >= 60 and (seg := _cut(stream, start, end + 1)):  # länger gefahren als geplant
        segments.append({**seg, "kind": "extra", "laps": 1})
    return segments


def _group_swim_sets(segments: list[dict]) -> None:
    """Schwimmen ohne Workout auf der Uhr: aufeinanderfolgende Serien gleicher Länge (Pausen dazwischen erlaubt)
    bilden eine Gruppe, z. B. 8 × 100 m."""
    group, last = 0, None
    for s in segments:
        if s.get("kind") == "rest":
            continue
        if s.get("distance") != last:
            group, last = group + 1, s.get("distance")
        s["group"] = group


def _number_repeats(segments: list[dict]) -> None:
    """Gleiche Intervalle durchzählen: „2/5“."""
    totals: dict = {}
    for s in segments:
        if s.get("group") is not None:
            totals[s["group"]] = totals.get(s["group"], 0) + 1
    seen: dict = {}
    for s in segments:
        g = s.get("group")
        if g is not None and totals[g] > 1:
            seen[g] = seen.get(g, 0) + 1
            s["rep"] = f"{seen[g]}/{totals[g]}"


def _interval_summaries(segments: list[dict]) -> list[dict]:
    """Je Intervall-Gruppe (z. B. 5 × 1000 m): Mittelwerte und wie viele im Zielbereich lagen."""
    groups: dict = {}
    for s in segments:
        if s.get("kind") in ("interval", None) and s.get("group") is not None:
            groups.setdefault(s["group"], []).append(s)
    out = []
    for group in groups.values():
        if len(group) < 2:
            continue
        rated = [s["in_target"] for s in group if s.get("in_target") is not None]
        out.append({**combine(group), "count": len(group), "avg_duration": round(sum(s["duration"] for s in group) / len(group)),
                    "avg_distance": round(sum(s.get("distance") or 0 for s in group) / len(group)),
                    "target": group[0].get("target"), "in_target": sum(rated), "rated": len(rated)})
    return out


def build(activity: dict, laps: list[dict], stream: dict | None, workout: dict | None, settings: dict) -> dict:
    """Abschnitte, Intervall-Zusammenfassung und Gesamtwerte einer Aktivität (siehe Moduldoku)."""
    sport = activity.get("sport")
    # Garmin nennt auch gewöhnliche Runden „aktiv“ – Intervalle sind es nur mit einem Workout-Schritt
    laps = [{**lap, "kind": None} if lap.get("kind") == "interval" and lap.get("step") is None else lap for lap in laps]
    # Pausen mit winziger Minuszeit meldet Garmin als knapp 131.072 s (2^17, Zähler läuft rückwärts über) – das sind 0 s
    laps = [{**lap, "duration": 0.0} if 131_000 < (lap.get("duration") or 0) < 131_072 else lap for lap in laps]
    total_seconds = sum(lap.get("duration") or 0 for lap in laps)
    step_seconds = sum(lap.get("duration") or 0 for lap in laps if lap.get("step") is not None)
    if total_seconds and step_seconds >= STEP_COVERAGE * total_seconds:
        source, segments = "steps", _from_steps(laps, workout)
    elif workout and stream and sport in PLAN_CUT_SPORTS and len(_leaf_steps(workout.get("steps", []))) > 1:
        source, segments = "plan", _from_plan(stream, workout)
    elif stream and len(laps) <= 1 and (splits := _splits(stream, sport)):
        source, segments = "splits", splits
    else:
        source, segments = "laps", [{**lap, "laps": 1} for lap in laps]
    for s in segments:
        planned = s.pop("planned", None)
        if workout and planned:
            s["target"] = target_range(planned, workout, settings)
            if s.get("kind") in RATED_KINDS:
                s["in_target"] = in_target(s, s["target"])
        if (check := hr_check(s, sport, settings)):
            s["hr_check"] = check
        s.pop("step", None)
    if source == "laps" and sport == "swim":
        _group_swim_sets(segments)
    _number_repeats(segments)
    total = combine(laps) if laps else {}
    m = activity.get("metrics") or {}
    total.update({k: v for k, v in (("hr", m.get("avg_hr")), ("max_hr", m.get("max_hr")), ("np", m.get("np")),
                                    ("power", m.get("avg_power")), ("elevation_gain", m.get("elevation_gain"))) if v})
    if activity.get("distance") and activity.get("duration"):
        total.update(distance=round(activity["distance"], 1), duration=activity["duration"],
                     speed=round(activity["distance"] / activity["duration"], 3))
    return {
        "source": source, "sport": sport, "segments": segments, "intervals": _interval_summaries(segments),
        "laps": laps if source != "laps" and len(laps) > 1 else [], "total": total,
        "workout": {"id": workout["id"], "name": workout.get("name")} if workout and workout.get("id") else None,
    }
