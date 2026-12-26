"""Workout-Struktur und Kennzahlen.

Ein Workout ist ein dict:
    {
      "date": "2026-10-25",
      "sport": "swim" | "ride" | "run" | "row" (Rudern) | "strength" (Stabi/Kraft) | "mobility" (Dehnen/Yoga) | "other",
      "name": "...", "description": "...",
      "target": "power" | "pace" | "hr",   # % von FTP (nur Rad) / % der Schwellengeschwindigkeit bzw. CSS (mehr % = schneller) / % LTHR
      "steps": [ Schritt, ... ],
      "status": "planned" | "done", "actual_tss": None,
      "sync": {"garmin": {...}, "intervals": {...}, "zwift": {...}}
    }

Ein Schritt:
    {"kind": "warmup" | "interval" | "recovery" | "steady" | "cooldown",
     "duration": Sekunden, "low": %, "high": %,
     "target": "power" | "pace" | "hr",       # optional: weicht vom Ziel des Workouts ab (z. B. Einlaufen nach Puls)
     "distance": Meter,                       # optional: endet nach dieser Strecke, "duration" ist dann geschätzt
     "cadence": [von, bis]}                   # optional: Trittfrequenz in rpm (Laufen: Schritte pro Minute)
oder eine Wiederholung:
    {"kind": "repeat", "count": 5, "steps": [Schritt, ...]}
"""
import re
from collections.abc import Iterator

from . import zones
from .zones import LTHR_KEY

STEP_KINDS = ("warmup", "interval", "recovery", "steady", "cooldown")
SPORTS = ("swim", "ride", "run", "row", "strength", "mobility", "other")
# Ohne Intensitätsziel: TSS pauschal pro Stunde
FLAT_TSS_PER_HOUR = zones.FLAT_TSS  # Kraft/Stabi, Dehnen: geplant, Datei, Garmin und von Hand gleich
TARGETS = ("power", "pace", "hr")


def step_target(workout: dict, s: dict) -> str:
    """Ziel eines Schritts: eigenes "target" des Schritts, sonst das des Workouts. Watt gibt es nur auf dem Rad – die App
    kennt keine Lauf- oder Ruder-Schwellenleistung, ältere Workouts mit Wattziel gelten dort als Tempo-%."""
    target = s.get("target") if s.get("target") in TARGETS else workout.get("target", "power")
    return "pace" if target == "power" and workout.get("sport") not in ("ride", None) else target


def lthr_for(sport: str, settings: dict) -> float | None:
    """Schwellenpuls der Sportart (Schwimmen und Sonstiges: der vom Laufen); None = unbekannt."""
    return settings.get(LTHR_KEY.get(sport, "lthr_run")) or None


def step(kind: str, minutes: float, low: float, high: float | None = None) -> dict:
    return {"kind": kind, "duration": int(round(minutes * 60)), "low": low, "high": high if high is not None else low}


def repeat(count: int, *steps: dict) -> dict:
    return {"kind": "repeat", "count": count, "steps": list(steps)}


def flatten(steps: list[dict]) -> Iterator[dict]:
    """Alle Einzelschritte in Ausführungsreihenfolge (Wiederholungen ausgerollt)."""
    for s in steps:
        if s.get("kind") == "repeat":
            for _ in range(int(s.get("count", 1))):
                yield from flatten(s.get("steps", []))
        else:
            yield s


def total_duration(steps: list[dict]) -> int:
    return sum(int(s.get("duration", 0)) for s in flatten(steps))


def with_distances(workout: dict, settings: dict) -> dict:
    """Dauer der Schritte mit Strecke aus Ziel und Schwellen schätzen (zones.step_speed)."""
    sport = workout.get("sport")

    def walk(steps: list[dict]) -> list[dict]:
        out = []
        for s in steps:
            if s.get("kind") == "repeat":
                s = {**s, "steps": walk(s.get("steps", []))}
            elif s.get("distance"):
                pct = (float(s.get("low", 0)) + float(s.get("high", s.get("low", 0)))) / 2
                speed = zones.step_speed(sport, pct, step_target(workout, s), settings, s.get("kind", ""))
                s = {**s, "duration": max(1, round(s["distance"] / speed))}
            out.append(s)
        return out
    return {**workout, "steps": walk(workout.get("steps") or [])} if sport in zones.ZONE_MODEL else workout


def amount(s: dict) -> str:
    """Umfang eines Schritts als Text: „1000 m“, „10 km“, „8 min“, „30 s“."""
    if meters := s.get("distance"):
        return f"{meters / 1000:g} km".replace(".", ",") if meters >= 2000 else f"{meters} m"
    minutes = s["duration"] / 60
    return f"{minutes:g} min" if minutes >= 1 else f"{s['duration']} s"


def estimate_tss(workout: dict) -> float:
    """TSS ≈ Σ Stunden × IF² × 100 (Schwimmen IF³), IF aus der mittleren Zielintensität des Schritts über das
    Zonenmodell (zones.intensity): Rudern nach Tempo als Leistung (~ Tempo³ – 90 % Tempo ≈ 73 % Leistung), Pulsziele
    über die Pulsspalte (70 % LTHR auf dem Rad ≈ 57 % FTP, nicht 70 %). „So hart wie möglich“ (0 % im Intervall eines
    FTP-Tests) zählt mit geschätzter Leistung (zones.all_out_pct). Erledigte Kraft zählt nach der Anstrengung."""
    sport = workout.get("sport")
    if sport in FLAT_TSS_PER_HOUR:
        rpe = workout.get("rpe") if workout.get("status") == "done" else None
        return round(total_duration(workout.get("steps", [])) / 3600 * zones.flat_tss(sport, rpe), 1)
    tss, n = 0.0, zones.tss_exponent(sport)
    for s in flatten(workout.get("steps", [])):
        tss += s.get("duration", 0) / 3600 * zones.intensity(sport, *step_pct(workout, s)) ** n * 100
    return round(tss, 1)


EASY_KINDS = ("warmup", "cooldown", "recovery")


def step_pct(workout: dict, s: dict) -> tuple[float, str]:
    """(mittleres Ziel in %, Zieltyp) eines Schritts; „so hart wie möglich“ (0 % im Intervall) als geschätzte Leistung."""
    pct = (float(s.get("low", 0)) + float(s.get("high", s.get("low", 0)))) / 2
    if not pct and s.get("kind") == "interval" and workout.get("sport") in zones.ZONE_MODEL and workout.get("sport") != "swim":
        return zones.all_out_pct(s.get("duration", 0)), "power"
    return pct, step_target(workout, s)


def intensity_seconds(workout: dict) -> tuple[dict, int]:
    """→ ({Sekunden locker/mittel/hart}, Sekunden hart ohne Ein-/Ausfahren und Pausen) – Einordnung jedes Schritts über
    zones.level, also dieselben Grenzen wie für erledigte Einheiten. Pausen (0 %) zählen nicht."""
    out, hard_work = {"easy": 0, "moderate": 0, "hard": 0}, 0
    if workout.get("sport") not in zones.ZONE_MODEL:
        return out, hard_work
    for s in flatten(workout.get("steps", [])):
        pct, target = step_pct(workout, s)
        if pct <= 0:
            continue
        lv = zones.level(workout["sport"], pct, target)
        out[lv] += s.get("duration", 0)
        if lv == "hard" and s.get("kind") not in EASY_KINDS:
            hard_work += s.get("duration", 0)
    return out, hard_work


def hard_steps(workout: dict) -> list[dict]:
    """Harte Arbeitsschritte (ohne Ein-/Ausfahren und Pausen)."""
    return [s for s in flatten(workout.get("steps", [])) if s.get("kind") not in EASY_KINDS
            and workout.get("sport") in zones.ZONE_MODEL and step_pct(workout, s)[0] > 0
            and zones.level(workout["sport"], *step_pct(workout, s)) == "hard"]


SHORT_FOR_HR = 120  # s – kürzere Wiederholungen bekommen kein Pulsziel: der Puls kommt in der Zeit nicht hinterher


def retarget(workout: dict, to: str) -> dict:
    """Workout auf einen anderen Zieltyp umstellen (z. B. Vorlage nach Watt → Puls): Prozente über das Zonenmodell
    umrechnen (Grundlage bleibt Grundlage). Kurze Wiederholungen und Schwimmen (keine Pulsspalte) behalten ihr bisheriges
    Ziel als eigenes Ziel des Schritts. Den Maximalpuls kappen Export und Anzeige (zones.absolute_target)."""
    source, sport = workout.get("target", "power"), workout.get("sport")

    def walk(steps: list[dict]) -> list[dict]:
        out = []
        for s in steps:
            s = dict(s)
            if s.get("kind") == "repeat":
                s["steps"] = walk(s.get("steps", []))
            elif s.get("target") in TARGETS:  # eigenes Ziel bleibt
                if s["target"] == to:
                    del s["target"]
            elif float(s.get("low", 0)) or float(s.get("high", 0)):
                low = zones.convert(sport, float(s.get("low", 0)), source, to)
                high = zones.convert(sport, float(s.get("high", s.get("low", 0))), source, to)
                if low is None or (to == "hr" and s.get("duration", 0) < SHORT_FOR_HR):
                    s["target"] = source
                else:
                    s.update(low=round(low), high=round(high))
            out.append(s)
        return out

    return {**workout, "target": to, "steps": walk(workout.get("steps", []))} if source != to else workout


def is_easy_workout(workout: dict) -> bool:
    """Locker = nichts Hartes und weniger als 10 min im mittleren Bereich."""
    levels, hard_work = intensity_seconds(workout)
    return workout.get("sport") in zones.ZONE_MODEL and not hard_work and levels["moderate"] < zones.HARD_MIN_SECONDS


def intensity_factor(workout: dict) -> float:
    hours = total_duration(workout.get("steps", [])) / 3600
    n = zones.tss_exponent(workout.get("sport"))
    return round((estimate_tss(workout) / (hours * 100)) ** (1 / n), 2) if hours else 0.0


# „8 km“, „8–10 km“, „9,5 km“, „3200 m“ im Namen – nicht „5×400 m“ (Teilstrecke einer Wiederholung)
DISTANCE_IN_NAME = re.compile(r"(?<![\dx×.,])\s?(\d+(?:[.,]\d+)?)(?:\s*[–-]\s*(\d+(?:[.,]\d+)?))?\s*(km|m)\b", re.I)
# Schwelle in s pro km (Laufen), 100 m (Schwimmen) bzw. 500 m (Rudern)
PACE_BASE = {"run": ("threshold_pace", 1000), "swim": ("css", 100), "row": ("row_pace", 500)}


def distance_from_name(name: str | None) -> float | None:
    """Meter aus dem Namen, bei Spannen die Mitte („8–10 km“ → 9000)."""
    m = DISTANCE_IN_NAME.search(name or "")
    if not m:
        return None
    low = float(m[1].replace(",", "."))
    high = float(m[2].replace(",", ".")) if m[2] else low
    return (low + high) / 2 * (1000 if m[3].lower() == "km" else 1)


def estimate_distance(workout: dict, settings: dict) -> float:
    """Geplante Strecke in Metern (0 = unbekannt). Aus Schritten mit Strecke, sonst aus dem Namen, sonst aus der Dauer:
    Tempo = Schwelle / Intensität. Puls- und Wattziele werden dabei wie Tempo-Prozente behandelt (grobe Schätzung)."""
    flat = list(flatten(workout.get("steps", [])))
    if any(s.get("distance") for s in flat) and workout.get("sport") in zones.ZONE_MODEL:
        pct = lambda s: (float(s.get("low", 0)) + float(s.get("high", s.get("low", 0)))) / 2  # noqa: E731
        return round(sum(s.get("distance") or s.get("duration", 0) * zones.step_speed(workout["sport"], pct(s), step_target(workout, s), settings)
                         for s in flat if s.get("distance") or pct(s)))  # 0 % = Pause am Beckenrand
    from_name = distance_from_name(workout.get("name"))
    if from_name:
        return from_name
    key, unit = PACE_BASE.get(workout.get("sport"), (None, 0))
    threshold = float(settings.get(key) or 0) if key else 0
    if not threshold:
        return 0.0
    meters = 0.0
    for s in flatten(workout.get("steps", [])):
        pct = (float(s.get("low", 0)) + float(s.get("high", s.get("low", 0)))) / 2
        if pct > 0:  # 0 % = Pause am Beckenrand
            meters += s.get("duration", 0) / (threshold / (pct / 100)) * unit
    return round(meters)


def summarize(workout: dict) -> dict:
    """Workout um berechnete Felder ergänzen (für API-Antworten)."""
    return {
        **workout,
        "duration": total_duration(workout.get("steps", [])),
        "tss": estimate_tss(workout),
        "if": intensity_factor(workout),
    }


def fmt_duration(seconds: int) -> str:
    """Dauer im Stil von intervals.icu: 1h20m, 4m30s, 45s."""
    h, rest = divmod(int(seconds), 3600)
    m, s = divmod(rest, 60)
    out = ""
    if h:
        out += f"{h}h"
    if m:
        out += f"{m}m"
    if s or not out:
        out += f"{s}s"
    return out
