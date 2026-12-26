"""Workout-Vorlagen. Jede Vorlage baut Schritte für eine Gesamtdauer in Minuten.

Intensitäten in % von FTP (Rad), % der Schwellengeschwindigkeit (Lauf, Rudern) bzw. % der
CSS-Geschwindigkeit (Schwimmen). Kraft/Stabi und Dehnen/Yoga haben kein Intensitätsziel (0 %).
Eigene Vorlagen: Funktion schreiben und in TEMPLATES eintragen.
"""
from math import ceil
from typing import Callable, NamedTuple

from . import exercises, zones
from .workouts import SHORT_FOR_HR, estimate_tss, intensity_seconds, repeat, step

ENDURANCE_SPORTS = ("swim", "ride", "run", "row")

ZONES = {
    "ride": {"rec": (45, 55), "endu": (65, 75), "race": (70, 76), "tempo": (82, 88), "ss": (88, 93),
             "thr": (97, 102), "vo2": (110, 118), "open": (115, 125), "off": (50, 55)},
    "run": {"rec": (65, 72), "endu": (72, 82), "race": (82, 87), "tempo": (86, 91), "ss": (90, 94),
            "thr": (97, 101), "vo2": (104, 110), "open": (108, 115), "off": (65, 70)},
    # Schwimmen nach Coquelin (TrainingPeaks, „How to Best Calculate Swim Zones“, % der Schwellengeschwindigkeit):
    # Einschwimmen 89–90, Grundlage 92–94, Tempo 95–98, Schwelle 99–106, darüber Supra-Schwelle. Sweet Spot = CSS-Tempo
    # + 1–3 s/100 m (TrainingPeaks) ≈ 97–99 %. Regeneration bis 90 % und Aktivierung sind eigene Wahl.
    # Pause beim Schwimmen = stehen am Beckenrand → kein Ziel
    "swim": {"rec": (85, 90), "endu": (92, 94), "race": (94, 98), "tempo": (95, 98), "ss": (97, 99),
             "thr": (99, 103), "vo2": (106, 112), "open": (104, 110), "off": (0, 0)},
    # Rudern in % der Schwellengeschwindigkeit (Split /500 m). Die Leistung steigt etwa mit der dritten Potenz der
    # Geschwindigkeit – die Zonen liegen deshalb enger beieinander als beim Laufen.
    "row": {"rec": (78, 84), "endu": (84, 90), "race": (96, 100), "tempo": (90, 94), "ss": (93, 97),
            "thr": (98, 101), "vo2": (102, 106), "open": (102, 106), "off": (75, 80)},
}
# Intervalle je Sport: (Belastung min, Pause min, min. Wiederholungen, max. Wiederholungen)
INTERVALS = {
    "tempo": {"ride": (15, 5, 2, 4), "run": (12, 3, 2, 4), "swim": (6, 0.5, 3, 8), "row": (12, 3, 2, 4)},
    "sweetspot": {"ride": (12, 5, 2, 5), "run": (10, 3, 2, 5), "swim": (5, 0.5, 3, 8), "row": (10, 3, 2, 4)},
    "threshold": {"ride": (8, 4, 3, 6), "run": (6, 2, 3, 6), "swim": (4, 0.5, 4, 10), "row": (8, 3, 3, 5)},
    "vo2max": {"ride": (4, 4, 4, 7), "run": (3, 3, 4, 7), "swim": (1.5, 0.75, 6, 12), "row": (2, 2, 5, 8)},
    "openers": {"ride": (1, 3, 3, 4), "run": (1, 2, 3, 4), "swim": (0.75, 0.75, 4, 6), "row": (1, 2, 3, 4)},
    "race_pace": {"ride": (30, 5, 2, 5), "run": (15, 3, 2, 4), "swim": (8, 0.5, 2, 5), "row": (10, 3, 2, 4)},
}


def _z(sport: str, name: str) -> tuple[float, float]:
    return ZONES[sport if sport in ZONES else "ride"][name]


def _warm_cool(sport: str) -> tuple[int, int]:
    return (10, 5) if sport in ("swim", "row") else (15, 10)


MIN_WARM_COOL = {"swim": (5, 5), "row": (5, 5)}  # kürzer nicht (Rad, Laufen: 10 + 5 min)


# Wettkampftempo in Blöcken von höchstens einem Fünftel der Renndauer, zusammen höchstens 80 % davon (4 × 1000 m für
# 5 km, 4 × 2 km für 10 km) – eigene Ableitung: 3 × 15 min im 5-km-Tempo sind länger als das Rennen und nicht zu schaffen.
RACE_BLOCK_SHARE, RACE_TOTAL_SHARE = 0.2, 0.8


def _with_intervals(kind: str, zone: str, race_seconds: float | None = None):
    """Einwärmen, n × (Belastung/Pause), Rest locker auffüllen, Ausfahren. Reicht die Zeit nicht für die üblichen
    Wiederholungen, werden erst Ein- und Ausfahren kürzer, dann die Wiederholungen weniger – die Einheit bleibt so lang
    wie geplant (wichtig bei wenigen Wochenstunden). race_seconds: erwartete Dauer dieser Disziplin im Rennen, begrenzt
    die Blöcke im Wettkampftempo."""
    def build(sport: str, minutes: int) -> list[dict]:
        on, off, n_min, n_max = INTERVALS[kind][sport if sport in ENDURANCE_SPORTS else "ride"]
        if race_seconds:
            race = race_seconds / 60
            on = min(on, max(1, round(race * RACE_BLOCK_SHARE * 2) / 2))  # auf halbe Minuten
            n_max = min(n_max, max(1, round(race * RACE_TOTAL_SHARE / on)))
            n_min = min(n_min, n_max)
        warm, cool = _warm_cool(sport)
        need = warm + cool + n_min * (on + off)
        if minutes < need:
            low_warm, low_cool = MIN_WARM_COOL.get(sport, (10, 5))
            warm, cool = max(low_warm, round(warm * minutes / need)), max(low_cool, round(cool * minutes / need))
        budget = minutes - warm - cool
        n = max(1, min(n_max, int(budget // (on + off))))
        fill = max(0, budget - n * (on + off))
        steps = [step("warmup", warm, _z(sport, "rec")[0], _z(sport, "endu")[1]),
                 repeat(n, step("interval", on, *_z(sport, zone)), step("recovery", off, *_z(sport, "off")))]
        if fill >= 5:
            steps.append(step("steady", fill, *_z(sport, "endu")))
        steps.append(step("cooldown", cool, _z(sport, "rec")[0], _z(sport, "endu")[0]))
        return steps
    return build


def recovery(sport, minutes):
    return [step("steady", minutes, *_z(sport, "rec"))]


def endurance(sport, minutes):
    warm, cool = _warm_cool(sport)
    return [step("warmup", warm, _z(sport, "rec")[0], _z(sport, "endu")[0]),
            step("steady", max(5, minutes - warm - cool), *_z(sport, "endu")),
            step("cooldown", cool, _z(sport, "rec")[0], _z(sport, "endu")[0])]


def brick(sport, minutes):
    """Koppellauf direkt nach dem Rad: kurz einlaufen, dann Wettkampftempo."""
    return [step("warmup", 5, *_z("run", "endu")), step("steady", max(5, minutes - 5), *_z("run", "race"))]


# Zirkel-Timer (Kraft/Stabi): Belastung/Pause je Übung, Pause nach jeder Runde (Sekunden)
STABI_EXERCISES = ["Plank", "Seitstütz", "Glute Bridge einbeinig", "Dead Bug", "Bird Dog", "Ausfallschritte",
                   "Wadenheben", "Kniebeugen einbeinig", "Rudern mit Band"]
STABI_CIRCUIT = {"work": 40, "rest": 20, "round_rest": 120}


def stabi_circuit(rounds: int) -> dict:
    """Standard-Zirkel der Vorlage „Stabi / Kraft“."""
    # mit fester Garmin-Übung, damit die Uhr jede Übung beim Namen kennt
    items = [{"name": n, **({"garmin": key} if (key := exercises.by_name(n)) else {})} for n in STABI_EXERCISES]
    return {**STABI_CIRCUIT, "rounds": rounds, "exercises": items}


# Krafttraining für den ganzen Körper in zwei Varianten, mit Gewichten oder ohne; Runden = Sätze. 8–12 Wiederholungen und
# Übungen über mehrere Gelenke nach ACSM 2009 (Progression Models in Resistance Training), Auswahl eigene.
KRAFT_CIRCUIT = {"work": 45, "rest": 45, "round_rest": 120}
KRAFT_EXERCISES = {
    "kraft_a": [("Goblet-Kniebeuge", "SQUAT/GOBLET_SQUAT", 10), ("Liegestütze", "PUSH_UP/PUSH_UP", 10),
                ("Rumänisches Kreuzheben", "DEADLIFT/ROMANIAN_DEADLIFT", 10),
                ("Rudern einarmig, je Seite", "ROW/ONE_ARM_BENT_OVER_ROW", 10), ("Ausfallschritte, je Seite", "LUNGE/LUNGE", 10),
                ("Wadenheben", "CALF_RAISE/STANDING_CALF_RAISE", 12), ("Plank", "PLANK/PLANK", None)],
    "kraft_b": [("Bulgarische Kniebeuge, je Seite", "LUNGE/DUMBBELL_BULGARIAN_SPLIT_SQUAT", 8),
                ("Überkopfdrücken", "SHOULDER_PRESS/STRICT_PRESS", 10), ("Glute Bridge", "HIP_RAISE/HIP_RAISE", 12),
                ("Rudern mit Band", "BANDED_EXERCISES/ROW", 12), ("Step-ups, je Seite", "SQUAT/STEP_UP", 10),
                ("Dead Bug", "HIP_STABILITY/DEAD_BUG", 10), ("Seitstütz", "PLANK/SIDE_PLANK", None)],
}
MOBILITY_EXERCISES = ["Katze-Kuh", "Hüftbeuger rechts", "Hüftbeuger links", "Oberschenkelrückseite rechts",
                      "Oberschenkelrückseite links", "Waden rechts", "Waden links", "Brustwirbelsäule drehen rechts",
                      "Brustwirbelsäule drehen links", "Herabschauender Hund", "Brust und Schultern", "Kindhaltung"]
MOBILITY_ROUND = 20  # Minuten je Runde: so bleiben 40–90 s je Dehnung


def kraft_circuit(kind: str, minutes: int) -> dict:
    items = [{"name": n, "garmin": key, **({"reps": reps} if reps else {})} for n, key, reps in KRAFT_EXERCISES[kind]]
    return _with_rounds({**KRAFT_CIRCUIT, "exercises": items}, minutes)


def mobility_circuit(minutes: int) -> dict:
    """Ein Durchgang je angefangene 20 min; die Haltezeit füllt die Dauer aus."""
    n, rounds = len(MOBILITY_EXERCISES), ceil(minutes / MOBILITY_ROUND)
    work = (minutes * 60 - 10 * (n * rounds - 1)) / (n * rounds)
    return {"work": 5 * round(work / 5), "rest": 10, "rounds": rounds, "round_rest": 10,
            "exercises": [{"name": x} for x in MOBILITY_EXERCISES]}


def circuit_exercises(circuit: dict) -> list[dict]:
    """Übungen als {"name", "garmin"?, "reps"?, "seconds"?, "weight"?} – ältere Zirkel speichern nur Namen
    (= Zeit wie "work", Garmin-Übung über den Namen, siehe exercises.resolve)."""
    return [{"name": e} if isinstance(e, str) else e for e in circuit.get("exercises") or []]


def circuit_for(workout: dict) -> dict | None:
    """Gespeicherter Zirkel oder – bei Stabi-Workouts von der Vorlage – der Standard-Zirkel."""
    if workout.get("circuit"):
        return workout["circuit"]
    if workout.get("template") != "stabi":
        return None
    # ältere Workouts ohne gespeicherten Zirkel: eine Runde je Wiederholung
    return stabi_circuit(next((s["count"] for s in workout.get("steps", []) if s.get("kind") == "repeat"), 1))


def circuit_seconds(circuit: dict) -> int:
    """Dauer eines Zirkels mit allen Pausen, ohne die nach der letzten Runde; Übungen mit Wiederholungen zählen wie „work“."""
    items = circuit_exercises(circuit)
    if not items:
        return 0
    one = sum(e.get("seconds") or circuit["work"] for e in items) + circuit["rest"] * (len(items) - 1)
    return circuit["rounds"] * one + (circuit["rounds"] - 1) * (circuit["round_rest"] or circuit["rest"])


def circuit_block(circuit: dict, around: list[dict] = ()) -> list[dict]:
    """Schritte eines Workouts mit Zirkel: seine echte Dauer. Aufwärmen und Ausklang nur, wenn sie ausdrücklich in `around`
    stehen – oft sind sie schon Übungen im Zirkel."""
    return ([s for s in around if s.get("kind") == "warmup"] + [step("steady", circuit_seconds(circuit) / 60, 0)]
            + [s for s in around if s.get("kind") == "cooldown"])


def _with_rounds(circuit: dict, minutes: int) -> dict:
    """So viele Runden, dass der Zirkel am besten in die Minuten passt."""
    one, pause = circuit_seconds({**circuit, "rounds": 1}), circuit["round_rest"]
    return {**circuit, "rounds": max(1, round((minutes * 60 + pause) / (one + pause)))}


# Zirkel der Vorlagen für Kraft, Stabi und Dehnen: Minuten → Zirkel
CIRCUITS = {"stabi": lambda minutes: _with_rounds(stabi_circuit(1), minutes), "mobility": mobility_circuit,
            "kraft_a": lambda minutes: kraft_circuit("kraft_a", minutes),
            "kraft_b": lambda minutes: kraft_circuit("kraft_b", minutes)}


def _circuit(kind: str):
    return lambda sport, minutes: circuit_block(CIRCUITS[kind](minutes))


# FTP-Tests (nur Rad, feste Dauer). Abschnitte „so hart wie möglich“ ohne Ziel: eine Vorgabe auf der Uhr würde bremsen.
def _test_start() -> list[dict]:
    return [step("warmup", 15, 50, 65), repeat(3, step("interval", 1, 100, 110), step("recovery", 1, 50, 60))]


def ftp_20(sport, minutes):
    return _test_start() + [step("interval", 5, 0), step("recovery", 10, 45, 55), step("interval", 20, 0),
                            step("cooldown", 10, 40, 55)]


def ftp_ramp(sport, minutes):
    return ([step("warmup", 10, 45, 55)] + [step("interval", 1, p) for p in range(50, 151, 6)]
            + [step("cooldown", 10, 40, 50)])


def ftp_cp(sport, minutes):
    return _test_start() + [step("recovery", 5, 50, 55), step("interval", 3, 0), step("recovery", 30, 40, 55),
                            step("interval", 12, 0), step("cooldown", 10, 40, 55)]


def ftp_12(sport, minutes):
    return [step("warmup", 10, 50, 65), step("interval", 1, 0), step("recovery", 20, 35, 45), step("interval", 12, 0),
            step("cooldown", 10, 40, 55)]


class Template(NamedTuple):
    name: str
    build: Callable[[str, int], list[dict]]
    min: int
    max: int
    hard: bool
    sports: tuple[str, ...]


TEMPLATES = {
    "recovery": Template("Regeneration", recovery, 20, 60, False, ENDURANCE_SPORTS),
    "endurance": Template("Grundlage", endurance, 30, 180, False, ENDURANCE_SPORTS),
    "long": Template("Lange Grundlage", endurance, 60, 360, False, ENDURANCE_SPORTS),
    "race_pace": Template("Wettkampftempo", _with_intervals("race_pace", "race"), 45, 300, False, ENDURANCE_SPORTS),
    "tempo": Template("Tempo", _with_intervals("tempo", "tempo"), 40, 100, True, ENDURANCE_SPORTS),
    "sweetspot": Template("Sweet Spot", _with_intervals("sweetspot", "ss"), 40, 110, True, ENDURANCE_SPORTS),
    "threshold": Template("Schwelle", _with_intervals("threshold", "thr"), 40, 100, True, ENDURANCE_SPORTS),
    "vo2max": Template("VO2max", _with_intervals("vo2max", "vo2"), 40, 90, True, ENDURANCE_SPORTS),
    "openers": Template("Aktivierung", _with_intervals("openers", "open"), 20, 50, False, ENDURANCE_SPORTS),
    "brick": Template("Koppellauf", brick, 10, 60, False, ("run",)),
    "stabi": Template("Stabi / Kraft", _circuit("stabi"), 20, 70, False, ("strength",)),
    "kraft_a": Template("Kraft A", _circuit("kraft_a"), 20, 70, False, ("strength",)),
    "kraft_b": Template("Kraft B", _circuit("kraft_b"), 20, 70, False, ("strength",)),
    "mobility": Template("Dehnen / Yoga", _circuit("mobility"), 10, 75, False, ("mobility",)),
    "ftp_20": Template("FTP-Test 20 min", ftp_20, 66, 66, True, ("ride",)),
    "ftp_ramp": Template("FTP-Rampentest", ftp_ramp, 37, 37, True, ("ride",)),
    "ftp_cp": Template("FTP-Test 3 + 12 min", ftp_cp, 81, 81, True, ("ride",)),
    "ftp_12": Template("FTP-Test 1 + 12 min", ftp_12, 53, 53, True, ("ride",)),
}

# Sinnvolle Dauer je Sport (überschreibt min/max der Vorlage)
SPORT_LIMITS = {
    ("endurance", "swim"): (30, 75), ("endurance", "run"): (30, 100),
    ("long", "swim"): (45, 90), ("long", "run"): (60, 150), ("long", "ride"): (90, 360),
    ("race_pace", "swim"): (40, 75), ("race_pace", "run"): (45, 120), ("race_pace", "ride"): (90, 300),
    ("endurance", "row"): (30, 90), ("long", "row"): (60, 120), ("race_pace", "row"): (40, 90),
}

DESCRIPTIONS = {
    "recovery": "Ganz locker, Beine durchbewegen. Puls niedrig halten.",
    "endurance": "Ruhige Grundlage, Gesprächstempo.",
    "long": "Lange, gleichmäßige Grundlage. Verpflegung nicht vergessen.",
    "race_pace": "Blöcke im geplanten Wettkampftempo. Verpflegung und Material wie im Rennen.",
    "tempo": "Zügig, aber kontrolliert. Gleichmäßige Intervalle.",
    "sweetspot": "Knapp unter der Schwelle – viel Trainingsreiz bei moderater Ermüdung.",
    "threshold": "An der Schwelle. Letztes Intervall soll hart, aber machbar sein.",
    "vo2max": "Kurze, harte Intervalle zur Steigerung der maximalen Sauerstoffaufnahme.",
    "openers": "Kurze Spitzen zum Aktivieren vor einem Wettkampf.",
    "brick": "Direkt nach dem Rad loslaufen. Ziel: schnell ins Wettkampftempo finden.",
    "stabi": f"Zirkel, {STABI_CIRCUIT['work']} s Belastung / {STABI_CIRCUIT['rest']} s Pause je Übung: "
             f"{', '.join(STABI_EXERCISES)}.",
    **dict.fromkeys(("kraft_a", "kraft_b"), "Ganzer Körper, jede Runde ist ein Satz. Gewicht so wählen, dass am Ende noch etwa "
                    "2 Wiederholungen gingen. Ohne Gewichte: langsamer oder einbeinig."),
    "mobility": "Dehnen / Yoga: Hüftbeuger, Hamstrings, Waden, Brustwirbelsäule, Schultern. "
                "Ruhig atmen, nichts erzwingen.",
    "ftp_20": "Einfahren mit 3 × 1 min hoher Trittfrequenz, 5 min so hart wie möglich, 10 min locker, dann 20 min so "
              "hart wie möglich – gleichmäßig einteilen. FTP = 95 % der 20 min.",
    "ftp_ramp": "Jede Minute etwas mehr Watt, bis es nicht mehr geht – dann ausfahren. FTP = 75 % der besten Minute.",
    "ftp_cp": "Einfahren, 3 min so hart wie möglich, 30 min ganz locker, dann 12 min so hart wie möglich. FTP aus "
              "Critical Power (beide Ausbelastungen).",
    "ftp_12": "10 min locker einfahren, 1 min Vollgas, 20 min sehr locker (unter Grundlage, etwa 35–45 % deiner FTP – "
              "nur Laktat abbauen), dann 12 min so hart wie möglich. FTP = Ø 12 min − 5 % der Sprint-Minute.",
}
SWIM_HINT = " Pausen am Beckenrand. Ziel in % der CSS-Geschwindigkeit."
ROW_HINT = " Ziel in % der Schwellengeschwindigkeit (Split pro 500 m)."
SPORT_HINT = {"swim": SWIM_HINT, "row": ROW_HINT}


def limits(kind: str, sport: str) -> tuple[int, int]:
    t = TEMPLATES[kind]
    return SPORT_LIMITS.get((kind, sport), (t.min, t.max))


def default_target(sport: str) -> str:
    return {"ride": "power", "run": "pace", "swim": "pace", "row": "pace"}.get(sport, "hr")


def build(kind: str, sport: str, minutes: int, settings: dict | None = None) -> dict:
    """Vorlage bauen. Mit `settings` richtet sich das Wettkampftempo (race_pace, brick) nach der Wettkampfart und den
    Schwellen (zones.race_range), sonst gilt der Bereich aus ZONES."""
    t = TEMPLATES[kind]
    if sport not in t.sports:
        sport = t.sports[0]
    lo, hi = limits(kind, sport)
    minutes = max(lo, min(hi, int(minutes)))
    description = DESCRIPTIONS[kind] + SPORT_HINT.get(sport, "")
    steps = t.build(sport, minutes)
    race = zones.race_range(sport, settings.get("race_type"), settings) if settings and kind in ("race_pace", "brick") else None
    if race and kind == "race_pace":
        seconds = (zones.race_seconds(settings.get("race_type"), settings) or {}).get(sport)
        steps = _with_intervals("race_pace", "race", seconds)(sport, minutes)
    if race:  # Schritte im Standard-Wettkampftempo auf das der Wettkampfart setzen
        default = _z(sport, "race")
        steps = [*map(lambda s: _with_range(s, default, race), steps)]
    slow = sport == "run" and settings and _slow_steps_to_hr(steps, settings)
    if slow:
        description += SLOW_RUN_HINT
    workout = {
        "sport": sport,
        "name": t.name,
        "description": description,
        "target": default_target(sport),
        "template": kind,
        "steps": steps,
    }
    if kind in CIRCUITS:
        workout["circuit"] = CIRCUITS[kind](minutes)
    return workout


# Langsamer als Gehen: Ziele unter ≈ 2 m/s (7,2 km/h; bevorzugter Übergang Gehen/Laufen, Hreljac 1995/Studie 2005,
# zusammengefasst bei Wikipedia „Transition from walking to running“) gehen nach Puls statt nach Tempo – bei einer
# Schwelle von 7:30/km lägen Regeneration und Pausen sonst bei 10–11 min/km.
WALK_RUN_SPEED = 2.0
SLOW_RUN_HINT = " Langsame Abschnitte nach Puls: so locker, dass Gehpausen erlaubt sind."


def _slow_steps_to_hr(steps: list[dict], settings: dict) -> bool:
    """Lauf-Schritte, deren Tempo-Ziel unter Gehtempo läge, auf Puls umstellen (in place). → True, wenn umgestellt."""
    r = zones.resolve(settings)
    speed, lthr = (1000 / r["threshold_pace"] if r.get("threshold_pace") else None), r.get("lthr_run")
    if not speed or not lthr:
        return False
    changed = False
    for s in steps:
        if s.get("kind") == "repeat":
            changed |= _slow_steps_to_hr(s["steps"], settings)
        elif s.get("low") and speed * s["high"] / 100 < WALK_RUN_SPEED:
            if s.get("duration", 0) < SHORT_FOR_HR:  # kurze Pause: der Puls kommt nicht hinterher → ohne Ziel, gehen
                s.update(low=0, high=0)
            else:
                s.update(target="hr", low=round(zones.convert("run", s["low"], "pace", "hr")),
                         high=round(zones.convert("run", s["high"], "pace", "hr")))
            changed = True
    return changed


def _with_range(s: dict, old: tuple, new: tuple) -> dict:
    if s.get("kind") == "repeat":
        return {**s, "steps": [_with_range(x, old, new) for x in s["steps"]]}
    return {**s, "low": new[0], "high": new[1]} if (s.get("low"), s.get("high")) == tuple(old) else s


def build_for_tss(kind: str, sport: str, target_tss: float) -> dict:
    """Dauer so wählen, dass der geschätzte TSS dem Ziel am nächsten kommt."""
    lo, hi = limits(kind, sport)
    best = min(range(lo, hi + 1, 5), key=lambda m: abs(estimate_tss(build(kind, sport, m)) - target_tss))
    return build(kind, sport, best)


def is_hard(kind: str, sport: str = "", settings: dict | None = None) -> bool:
    """Harte Vorlage? Wettkampftempo hängt vom Rennen ab: 5 km oder Sprint sind hart, Langdistanz nicht."""
    if kind == "race_pace" and sport and settings:
        return is_hard_workout(build(kind, sport, 0, settings))
    t = TEMPLATES.get(kind)
    return bool(t and t.hard)


def is_hard_workout(w: dict) -> bool:
    """Hart = harte Vorlage oder mindestens 10 min harte Arbeitsschritte (Einordnung über das Zonenmodell)."""
    return is_hard(w.get("template", "")) or intensity_seconds(w)[1] >= zones.HARD_MIN_SECONDS
