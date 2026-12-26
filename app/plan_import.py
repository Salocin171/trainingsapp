"""Trainingsplan als JSON importieren (z. B. ein 4-Wochen-Block).

Format (Beispiel: app/static/plan-example.json):

    {
      "name": "Grundlage November",
      "start": "2026-11-02",                 # optional: Montag der 1. Woche, sonst nächster Montag
      "weeks": [
        {"week": 1, "days": {
          "mon": [{"sport": "mobility", "template": "mobility", "minutes": 25}],
          "tue": [{"sport": "ride", "name": "Sweet Spot 3x12", "target": "power", "steps": [
                    {"kind": "warmup", "minutes": 15, "low": 50, "high": 75},
                    {"repeat": 3, "steps": [
                      {"kind": "interval", "minutes": 12, "low": 88, "high": 93},
                      {"kind": "recovery", "minutes": 5, "low": 50, "high": 55}]},
                    {"kind": "cooldown", "minutes": 10, "low": 50, "high": 65}]}]
        }}
      ]
    }

- Tage: mon…sun, Mo…So oder Montag…Sonntag. Pro Tag beliebig viele Workouts.
- Alternativ hat ein Workout ein festes "date": "2026-11-05".
- Ein Workout hat entweder "steps" oder "template" + "minutes" (Vorlagen aus templates.py).
- Schritte: "kind" (warmup | interval | recovery | steady | cooldown), Dauer als "minutes" oder
  "seconds", Intensität "low"/"high" in % (FTP / Schwellengeschwindigkeit – mehr % = schneller – bzw. CSS-Geschwindigkeit /
  LTHR je nach "target"; Watt nur beim Rad).
  Wiederholung: {"repeat": 4, "steps": [...]}; eine Wiederholung in einer Wiederholung wird ausgeschrieben.
  Optional je Schritt "target" (power | pace | hr), wenn er anders gesteuert wird als das Workout – z. B. Einlaufen
  nach Puls, Intervalle nach Pace. Optional "cadence": 90, "85-95" oder [85, 95] (Trittfrequenz in rpm, beim Laufen
  Schritte pro Minute).
- Kurzform (spart viel Text, z. B. für KI-Pläne): "steps": "w15@50-75, 4x(i8@97-102, r4@50-55), c10@50-65"
  w/i/r/s/c = warmup/interval/recovery/steady/cooldown, Zahl = Minuten (Suffix s = Sekunden), @von-bis in %,
  danach optional hr / pace / power für ein eigenes Ziel des Schritts ("w15@70-80hr") und eine Trittfrequenz
  ("i8@97-102 90rpm", "s20@70 85-95rpm").
- "time": "08:00" → Startzeit (steht dann vorne im Namen, daraus rechnet die Ernährung den Zeitpunkt).
- "fueling": {"before": "…", "during": "90 g/h", "after": "…", "day": "6–10 g/kg"} → KH-Block in der Beschreibung.
  Ohne "fueling" berechnet die App die Ernährung selbst (app/nutrition.py).
- Kraft/Stabi optional mit Zirkel-Timer: "circuit": {"work": 40, "rest": 20, "rounds": 3, "round_rest": 60,
  "exercises": ["Plank", "Rudern mit Band | 12 Wdh", {"name": "Wandsitz", "seconds": 45},
  {"name": "Seitstütz", "garmin": "PLANK/SIDE_PLANK"}, {"name": "Kniebeuge", "garmin": "SQUAT/GOBLET_SQUAT",
  "reps": 10, "weight": 16}]} – Sekunden, Runde = einmal alle Übungen. Übung ohne Angabe dauert "work"; mit
  Wiederholungen geht es per „Fertig“ weiter ("reps": 0 = ohne feste Zahl, z. B. bis kurz vor Versagen).
  "garmin" = Übung aus dem Garmin-Katalog (app/exercises.py, Suche per MCP find_exercises); ohne Kennung ordnet die
  App den Namen zu, unbekannte Übungen stehen auf der Uhr nur als Notiz. "weight" in kg (Hinweis auf der Uhr).
"""
import copy
import re
from datetime import date, timedelta

from . import exercises, templates
from .periodization import monday
from .workouts import FLAT_TSS_PER_HOUR, SPORTS, STEP_KINDS, TARGETS, flatten, repeat, retarget, step, with_distances

DAY_NAMES = {
    0: ("mon", "mo", "montag", "monday"), 1: ("tue", "di", "dienstag", "tuesday"),
    2: ("wed", "mi", "mittwoch", "wednesday"), 3: ("thu", "do", "donnerstag", "thursday"),
    4: ("fri", "fr", "freitag", "friday"), 5: ("sat", "sa", "samstag", "saturday"),
    6: ("sun", "so", "sonntag", "sunday"),
}
DAY_INDEX = {name: i for i, names in DAY_NAMES.items() for name in names}
# Andere Namen für die Sportarten – KIs und Menschen schreiben selten genau "ride"
SPORT_ALIASES = {
    "ride": ("bike", "biking", "cycling", "rad", "radfahren"), "run": ("running", "lauf", "laufen"),
    "swim": ("swimming", "schwimmen"), "row": ("rowing", "rudern"),
    "strength": ("gym", "kraft", "stabi"), "mobility": ("yoga", "dehnen", "stretching"),
}
SPORT_INDEX = {name: sport for sport in SPORTS for name in (sport, *SPORT_ALIASES.get(sport, ()))}
# Bekannte Felder – alles andere wird in der Vorschau als Warnung gemeldet statt still verworfen
PLAN_KEYS = {"name", "start", "weeks", "workouts", "description"}
WEEK_KEYS = {"week", "days", "name", "description"}
WORKOUT_KEYS = {"sport", "name", "description", "target", "steps", "template", "minutes", "circuit", "date", "time",
                "fueling"}
STEP_KEYS = {"kind", "minutes", "seconds", "duration", "meters", "km", "distance", "low", "high", "target", "cadence"}
REPEAT_KEYS = {"repeat", "count", "kind", "steps"}
FUEL_KEYS = {"before": "Vorher", "during": "Während", "after": "Danach", "day": "Tagesziel"}
KIND_LETTERS = {"w": "warmup", "i": "interval", "r": "recovery", "s": "steady", "c": "cooldown"}
COMPACT_STEP = re.compile(r"([wirsc])\s*(\d+(?:[.,]\d+)?)\s*(s|sek|m|min|km|mtr|meter)?\s*(?:@\s*(\d+(?:[.,]\d+)?)"
                          r"(?:\s*-\s*(\d+(?:[.,]\d+)?))?\s*%?\s*(hr|hf|puls|pace|power|watt)?)?"
                          r"(?:\s*(\d+(?:\s*-\s*\d+)?)\s*rpm)?", re.I)
DISTANCE_LIMITS = (10, 400_000)  # m je Schritt
CADENCE_LIMITS = (20, 250)  # rpm (Rad, Rudern) bzw. Schritte pro Minute (Laufen)
COMPACT_TARGETS = {"hr": "hr", "hf": "hr", "puls": "hr", "pace": "pace", "power": "power", "watt": "power"}


class PlanError(ValueError):
    pass


def default_start(today: date) -> date:
    """Nächster Montag (heute, falls heute Montag ist)."""
    return monday(today) if today.weekday() == 0 else monday(today) + timedelta(weeks=1)


def _number(value, where: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        raise PlanError(f"{where}: Zahl erwartet, bekommen: {value!r}") from None


def _split_top(text: str) -> list[str]:
    """Kommagetrennte Teile, Kommas in Klammern bleiben drin."""
    parts, depth, cur = [], 0, ""
    for ch in text:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch in ",;" and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    parts.append(cur)
    return [p.strip() for p in parts if p.strip()]


def compact_steps(text: str, where: str) -> list[dict]:
    """Kurzform "w15@50-75, 4x(i8@97-102, r4@50-55), c10" → Schritte im Plan-Format."""
    out = []
    for part in _split_top(text):
        m = re.fullmatch(r"(\d+)\s*[x×]\s*[(\[](.*)[)\]]", part, re.S)
        if m:
            out.append({"repeat": int(m[1]), "steps": compact_steps(m[2], where)})
            continue
        m = COMPACT_STEP.fullmatch(part)
        if not m:
            raise PlanError(f"{where}: Schritt {part!r} nicht verstanden – Form z. B. 'i8@97-102' oder '4x(i4@110, r4@50)'")
        amount = float(m[2].replace(",", "."))
        low = float(m[4].replace(",", ".")) if m[4] else 0
        high = float(m[5].replace(",", ".")) if m[5] else low
        unit = {"s": "seconds", "sek": "seconds", "km": "km", "mtr": "meters", "meter": "meters"}.get((m[3] or "").lower(), "minutes")
        out.append({"kind": KIND_LETTERS[m[1].lower()], unit: amount, "low": low, "high": high,
                    **({"target": COMPACT_TARGETS[m[6].lower()]} if m[6] else {}),
                    **({"cadence": m[7]} if m[7] else {})})
    if not out:
        raise PlanError(f"{where}: 'steps' ist leer")
    return out


def parse_cadence(raw, where: str) -> list[int]:
    """Trittfrequenz: 90, "85-95", "90 rpm" oder [85, 95] → [von, bis]."""
    if isinstance(raw, str):
        m = re.fullmatch(r"\s*(\d+)\s*(?:[-–]\s*(\d+))?\s*(?:rpm)?\s*", raw, re.I)
        if not m:
            raise PlanError(f"{where}: Trittfrequenz wie 90 oder \"85-95\" erwartet, bekommen: {raw!r}")
        raw = [m[1], m[2] or m[1]]
    values = raw if isinstance(raw, list) else [raw, raw]
    if len(values) != 2:
        raise PlanError(f"{where}: Trittfrequenz als [von, bis] erwartet")
    low, high = sorted(int(_number(v, where)) for v in values)
    if low < CADENCE_LIMITS[0] or high > CADENCE_LIMITS[1]:
        raise PlanError(f"{where}: Trittfrequenz muss zwischen {CADENCE_LIMITS[0]} und {CADENCE_LIMITS[1]} liegen")
    return [low, high]


def parse_steps(raw: list | str, where: str, strict: bool = True, nested: bool = False) -> list[dict]:
    """Schritte prüfen und ins gespeicherte Format bringen. strict=False (gespeicherte Workouts aus Editor und API):
    unbekannte Felder werden verworfen statt gemeldet. Eine Wiederholung in einer Wiederholung wird ausgeschrieben –
    Editor, Detailansicht und intervals.icu kennen nur eine Ebene."""
    if isinstance(raw, str):
        raw = compact_steps(raw, where)
    if not isinstance(raw, list) or not raw:
        raise PlanError(f"{where}: 'steps' muss eine nicht-leere Liste sein")
    out = []
    for i, s in enumerate(raw, 1):
        here = f"{where}, Schritt {i}"
        if not isinstance(s, dict):
            raise PlanError(f"{here}: Objekt erwartet")
        is_repeat = "repeat" in s or s.get("kind") == "repeat"
        # Unbekannte Felder nicht still verwerfen – sonst landet z. B. ein falsch benanntes Ziel als Puls auf der Uhr
        unknown = sorted(k for k in s if k not in (REPEAT_KEYS if is_repeat else STEP_KEYS))
        if unknown and strict:
            hint = " – eigenes Ziel des Schritts heißt 'target' (power | pace | hr)" if not is_repeat else ""
            raise PlanError(f"{here}: unbekannte Felder {', '.join(map(repr, unknown))}{hint}")
        if is_repeat:
            count = int(_number(s.get("repeat", s.get("count")), here))
            if count < 1:
                raise PlanError(f"{here}: Wiederholungen müssen ≥ 1 sein")
            inner = parse_steps(s.get("steps"), f"{here} (Wiederholung)", strict, nested=True)
            if nested:
                out += [copy.deepcopy(x) for _ in range(count) for x in inner]
            else:
                out.append(repeat(count, *inner))
            continue
        kind = s.get("kind", "steady")
        if kind not in STEP_KINDS:
            raise PlanError(f"{here}: unbekannter Schritt {kind!r} (erlaubt: {', '.join(STEP_KINDS)})")
        meters = _number(s["km"], here) * 1000 if "km" in s else _number(s.get("meters", s.get("distance")) or 0, here)
        if meters and not DISTANCE_LIMITS[0] <= meters <= DISTANCE_LIMITS[1]:
            raise PlanError(f"{here}: Strecke muss zwischen {DISTANCE_LIMITS[0]} m und {DISTANCE_LIMITS[1] // 1000} km liegen")
        if meters:  # endet nach Strecke; die Dauer rechnet workouts.with_distances aus Ziel und Schwelle
            minutes = _number(s.get("duration") or meters / 3, here) / 60
        elif "minutes" in s:
            minutes = _number(s["minutes"], here)
        elif "seconds" in s or "duration" in s:
            minutes = _number(s.get("seconds", s.get("duration")), here) / 60
        else:
            raise PlanError(f"{here}: Dauer fehlt ('minutes', 'seconds', 'meters' oder 'km')")
        if minutes <= 0:
            raise PlanError(f"{here}: Dauer muss > 0 sein")
        low = _number(s.get("low", 0), here)
        high = _number(s.get("high", low), here)
        target = s.get("target")
        if target not in (None, "", *TARGETS):
            raise PlanError(f"{here}: unbekanntes Ziel {target!r} (erlaubt: {', '.join(TARGETS)})")
        cadence = s.get("cadence")
        out.append(step(kind, minutes, low, high) | ({"distance": round(meters)} if meters else {}) | ({"target": target} if target else {})
                   | ({"cadence": parse_cadence(cadence, f"{here}, cadence")} if cadence not in (None, "", []) else {}))
    return out


# Zirkel-Timer: Feld → (min, max)
CIRCUIT_LIMITS = {"work": (5, 600), "rest": (0, 600), "rounds": (1, 60), "round_rest": (0, 900)}
EXERCISE_LIMITS = {"reps": (0, 200), "seconds": (5, 600), "weight": (0, 500)}  # weight in kg
# Kurzform hinter dem letzten „|“: „12 Wdh“ / „Wdh“ (ohne Zahl) bzw. „45 s“ – gleiche Regeln in static/js/timer.js
REPS_TEXT = re.compile(r"(\d*)\s*(wdh\.?|wiederholungen|reps?|x)", re.I)
SECONDS_TEXT = re.compile(r"(\d+)\s*(s|sek\.?|sekunden)", re.I)


def parse_exercise(raw, where: str, warnings: list | None = None) -> dict | None:
    """Eine Zirkel-Übung → {"name", "garmin"?, "reps"?, "seconds"?, "weight"?}; leerer Name → None.
    "garmin" = Kennung aus dem Garmin-Katalog ("PLANK/SIDE_PLANK"); eine unbekannte Kennung ist ein Fehler – mit
    `warnings` (Plan-Vorschau) nur eine Warnung, die Übung geht dann ohne Kennung (Zuordnung über den Namen)."""
    if not isinstance(raw, dict):
        name, bar, tail = str(raw).rpartition("|")
        reps, secs = REPS_TEXT.fullmatch(tail.strip()), SECONDS_TEXT.fullmatch(tail.strip())
        if not bar or not (reps or secs):
            name = str(raw)
        raw = {"name": name, **({"reps": reps[1] or 0} if bar and reps else {}),
               **({"seconds": secs[1]} if bar and secs else {})}
    out = {"name": str(raw.get("name", "")).strip()[:80]}
    if raw.get("garmin"):
        key = exercises.normalize_key(raw["garmin"])
        if key and exercises.is_valid(key):
            out["garmin"] = key
            out["name"] = out["name"] or exercises.label(key)
        else:
            hits = ", ".join(h["garmin"] for h in exercises.search(out["name"], limit=3))
            message = (f"{where}.garmin: {raw['garmin']!r} gibt es im Garmin-Katalog nicht"
                       + (f" – passend wären z. B. {hits}" if hits else ""))
            if warnings is None:
                raise PlanError(message)
            warnings.append(f"{message}. Die Übung geht nur über ihren Namen an Garmin.")
    for key, (lo, hi) in EXERCISE_LIMITS.items():
        if raw.get(key) is None or (key == "seconds" and "reps" in out):
            continue
        value = _number(raw[key], f"{where}.{key}")
        value = round(value, 1) if key == "weight" else int(value)
        if not lo <= value <= hi:
            raise PlanError(f"{where}.{key}: {value:g} liegt nicht zwischen {lo} und {hi}")
        if key != "weight" or value:
            out[key] = value
    return out if out["name"] else None


def parse_circuit(raw, where: str, warnings: list | None = None) -> dict:
    where = f"{where}, circuit"
    if not isinstance(raw, dict):
        raise PlanError(f"{where}: Objekt erwartet")
    out = {}
    for key, (lo, hi) in CIRCUIT_LIMITS.items():
        value = int(_number(raw.get(key, templates.STABI_CIRCUIT.get(key, 1)), f"{where}.{key}"))
        if not lo <= value <= hi:
            raise PlanError(f"{where}.{key}: {value} liegt nicht zwischen {lo} und {hi}")
        out[key] = value
    exercise_list = raw.get("exercises", [])
    if not isinstance(exercise_list, list):
        raise PlanError(f"{where}.exercises: Liste von Übungen erwartet")
    parsed = (parse_exercise(e, f"{where}.exercises[{i}]", warnings) for i, e in enumerate(exercise_list, 1))
    out["exercises"] = [e for e in parsed if e][:30]
    return out


def _unknown(raw: dict, known: set, where: str, warnings: list | None) -> None:
    if warnings is not None:
        warnings += [f"{where}: Feld {k!r} unbekannt – ignoriert" for k in raw if k not in known]


def fueling_block(raw, where: str, warnings: list | None = None) -> str:
    """"fueling" → KH-Block im Format, das app/nutrition.py in der Beschreibung liest."""
    if isinstance(raw, str):
        raw = {"during": raw}
    if not isinstance(raw, dict):
        raise PlanError(f"{where}: 'fueling' muss ein Objekt sein, z. B. {{\"during\": \"90 g/h\"}}")
    _unknown(raw, set(FUEL_KEYS), f"{where}, fueling", warnings)
    text = {k: str(raw[k]).strip().rstrip(".") for k in FUEL_KEYS if str(raw.get(k) or "").strip()}
    if "day" in text:  # das Tagesziel steht in der Danach-Zeile
        day = text.pop("day")
        day = day if day.lower().startswith("tagesziel") else f"Tagesziel {day}"
        text["after"] = f"{text['after']}; {day}" if "after" in text else day
    lines = [f"- {FUEL_KEYS[k]}: {v}." for k, v in text.items()]
    return "KH:\n" + "\n".join(lines) if lines else ""


def _workout(raw: dict, day: date, where: str, warnings: list | None = None, settings: dict | None = None) -> dict:
    if not isinstance(raw, dict):
        raise PlanError(f"{where}: Workout-Objekt erwartet")
    _unknown(raw, WORKOUT_KEYS, where, warnings)
    sport = SPORT_INDEX.get(str(raw.get("sport", "ride")).strip().lower())
    if not sport:
        raise PlanError(f"{where}: unbekannter Sport {raw['sport']!r} "
                        f"(erlaubt: {', '.join(SPORTS).replace('ride', 'bike')})")
    circuit = parse_circuit(raw["circuit"], where, warnings) if "circuit" in raw else None
    if "steps" in raw or circuit and "template" not in raw:
        workout = {"sport": sport, "name": "Workout", "description": "", "template": "",
                   "target": templates.default_target(sport), "steps": parse_steps(raw["steps"], where) if "steps" in raw else []}
    elif "template" in raw:
        kind = raw["template"]
        if kind not in templates.TEMPLATES:
            raise PlanError(f"{where}: unbekannte Vorlage {kind!r} (erlaubt: {', '.join(templates.TEMPLATES)})")
        workout = templates.build(kind, sport, int(_number(raw.get("minutes", 60), where)), settings)
    else:
        raise PlanError(f"{where}: 'steps' oder 'template' fehlt")
    target = raw.get("target", workout["target"])
    if target not in TARGETS:
        raise PlanError(f"{where}: unbekanntes Ziel {target!r} (erlaubt: {', '.join(TARGETS)})")
    if sport != "ride" and (target == "power" or any(s.get("target") == "power" for s in flatten(workout["steps"]))):
        raise PlanError(f"{where}: Watt gibt es nur beim Rad – für {sport} pace oder hr angeben")
    if "template" in raw and target != workout["target"]:  # Vorlage nach Watt/Tempo → Prozente in das neue Ziel umrechnen
        workout = retarget(workout, target)
    if circuit:
        workout["circuit"] = circuit
        # Dauer aus dem Zirkel, wenn keine eigene geplant ist; Aufwärmen und Ausklang ergänzt die App nicht
        if circuit["exercises"] and sport in FLAT_TSS_PER_HOUR and ("steps" not in raw or all(s.get("kind") in ("warmup", "cooldown") for s in workout["steps"])):
            workout["steps"] = templates.circuit_block(circuit, workout["steps"] if "steps" in raw else [])
    if any(s.get("distance") for s in flatten(workout["steps"])):
        if sport not in templates.ENDURANCE_SPORTS:
            raise PlanError(f"{where}: Strecken gibt es nur für {', '.join(templates.ENDURANCE_SPORTS).replace('ride', 'bike')}")
        workout = with_distances({**workout, "target": target}, settings or {})
    name = str(raw.get("name") or workout["name"]).strip()
    if raw.get("time"):
        m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", str(raw["time"]).strip())
        if not m or int(m[1]) > 23 or int(m[2]) > 59:
            raise PlanError(f"{where}: 'time' muss eine Uhrzeit wie \"07:30\" sein")
        if not re.match(r"\s*\d{1,2}[:.]\d{2}\b", name):  # Startzeit steht vorne im Namen (so liest sie die App)
            name = f"{int(m[1]):02d}:{m[2]} · {name}"
    description = str(raw.get("description", workout["description"])).strip()
    if raw.get("fueling"):
        block = fueling_block(raw["fueling"], where, warnings)
        description = f"{description}\n\n{block}".strip() if block else description
    return {
        **workout, "date": day.isoformat(), "target": target, "status": "planned",
        "name": name[:120], "description": description,
    }


def build_workout(raw: dict, day: date, settings: dict | None = None) -> dict:
    """Ein einzelnes Workout im Plan-Format (steps in Minuten oder template + minutes) → Workout-Dict. settings: für das
    Wettkampftempo der Vorlagen (Wettkampfart, Schwellen)."""
    return _workout(raw, day, "Workout", settings=settings)


def parse(plan: dict, today: date, start: str | None = None,
          warnings: list | None = None, settings: dict | None = None) -> tuple[list[dict], date, date]:
    """Plan → Liste von Workouts mit Datum. Wirft PlanError mit verständlicher Meldung.
    warnings (Liste) sammelt Hinweise, z. B. auf unbekannte Felder."""
    if not isinstance(plan, dict):
        raise PlanError("Der Plan muss ein JSON-Objekt sein ({ ... })")
    _unknown(plan, PLAN_KEYS, "Plan", warnings)
    try:
        first = monday(date.fromisoformat(start or plan.get("start") or default_start(today).isoformat()))
    except ValueError:
        raise PlanError("'start' muss ein Datum im Format JJJJ-MM-TT sein") from None
    source = str(plan.get("name") or "Plan-Import")

    workouts = []
    for wi, week in enumerate(plan.get("weeks") or [], 1):
        number = int(_number(week.get("week", wi), f"Woche {wi}"))
        _unknown(week, WEEK_KEYS, f"Woche {number}", warnings)
        if number < 1:
            raise PlanError(f"Woche {wi}: 'week' muss ≥ 1 sein")
        for day_name, items in (week.get("days") or {}).items():
            index = DAY_INDEX.get(str(day_name).strip().lower())
            if index is None:
                raise PlanError(f"Woche {number}: unbekannter Tag {day_name!r} (z. B. mon, Di, Mittwoch)")
            day = first + timedelta(weeks=number - 1, days=index)
            for ii, raw in enumerate(items if isinstance(items, list) else [items], 1):
                workouts.append(_workout(raw, day, f"Woche {number} {DAY_NAMES[index][1].title()}, Workout {ii}",
                                         warnings, settings))
    for ii, raw in enumerate(plan.get("workouts") or [], 1):  # Workouts mit festem Datum
        try:
            day = date.fromisoformat(raw["date"])
        except (KeyError, TypeError, ValueError):
            raise PlanError(f"workouts[{ii}]: 'date' fehlt oder ist kein Datum (JJJJ-MM-TT)") from None
        workouts.append(_workout(raw, day, f"workouts[{ii}] ({raw['date']})", warnings, settings))

    if not workouts:
        raise PlanError("Keine Workouts gefunden – erwartet wird 'weeks' (mit 'days') oder 'workouts'")
    workouts.sort(key=lambda w: w["date"])
    for w in workouts:
        w["source"] = source
    return workouts, date.fromisoformat(workouts[0]["date"]), date.fromisoformat(workouts[-1]["date"])
