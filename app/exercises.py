"""Garmin-Übungskatalog für Kraft-Zirkel: Kennungen prüfen, Namen zuordnen, suchen.

Der Katalog liegt als Datei im Repo (app/static/garmin-exercises.json, die Oberfläche lädt dieselbe Datei) und kommt
aus dem Workout-Builder von Garmin Connect – neu erzeugen mit  .venv/bin/python scripts/garmin_exercises.py

Eine Übung im Zirkel: {"name": "Seitstütz", "garmin": "PLANK/SIDE_PLANK", "reps"?: 12, "seconds"?: 45, "weight"?: 10}
- "garmin" = Kennung KATEGORIE/ÜBUNG aus dem Katalog (im Workout-JSON von Garmin: category + exerciseName).
- Ohne "garmin" (auch alte Zirkel, die nur Namen speichern) sucht `resolve` die Übung über den Namen: erst ein
  eindeutiger Katalogname (deutsch/englisch), dann die Suchmuster in PATTERNS. Unbekannt → nur Notiz auf der Uhr.
An Garmin geht nur, was im Katalog steht – auch eine gespeicherte Kennung, die es (nicht mehr) gibt, wird zur Notiz.
"""
import json
import re
import unicodedata
from functools import lru_cache

from . import config

CATALOG_FILE = config.STATIC_DIR / "garmin-exercises.json"

# Name (deutsch/englisch, frei geschrieben) → Garmin-Übung; die erste passende Zeile gewinnt. Gleiche Muster nutzt die
# Oberfläche (über /api/meta), damit sie anzeigt, was an die Uhr geht. Nur JavaScript-taugliche Regex-Syntax verwenden.
PATTERNS = [
    (r"seitstütz|side ?plank", "PLANK/SIDE_PLANK"),
    (r"mountain ?climber|bergsteiger", "PLANK/MOUNTAIN_CLIMBER"),
    (r"plank|unterarmstütz", "PLANK/PLANK"),
    (r"(?=.*(bridge|beckenheben|hip raise))(?=.*(einbein|single))", "HIP_RAISE/SINGLE_LEG_HIP_RAISE"),
    (r"bridge|beckenheben|hip raise", "HIP_RAISE/HIP_RAISE"),
    (r"dead ?bug", "HIP_STABILITY/DEAD_BUG"),
    # „Bird Dog“: Vierfüßlerstand, Arm und Bein entgegengesetzt – bei Garmin unter Aufwärmen
    (r"bird ?dog|vierfüßler", "WARM_UP/OPPOSITE_ARM_AND_LEG_BALANCE"),
    (r"ausfallschritt|lunge", "LUNGE/LUNGE"),
    (r"wadenheben|calf", "CALF_RAISE/STANDING_CALF_RAISE"),
    (r"bulg|split ?squat", "LUNGE/DUMBBELL_BULGARIAN_SPLIT_SQUAT"),
    (r"wandsitz|wall ?sit", "SQUAT/BODY_WEIGHT_WALL_SQUAT"),
    (r"(?=.*(kniebeuge|squat))(?=.*(einbein|single))", "SQUAT/PARTIAL_SINGLE_LEG_SQUAT"),
    (r"goblet", "SQUAT/GOBLET_SQUAT"),
    (r"kniebeuge|squat", "SQUAT/SQUAT"),
    (r"(?=.*(rudern|row))(?=.*band)", "BANDED_EXERCISES/ROW"),
    (r"(?=.*(kreuzheben|deadlift))(?=.*(einbein|single))", "DEADLIFT/SINGLE_LEG_ROMANIAN_DEADLIFT_WITH_DUMBBELL"),
    (r"liegestütz|push ?up", "PUSH_UP/PUSH_UP"),
    (r"burpee", "TOTAL_BODY/BURPEE"),
    (r"russian twist", "CORE/RUSSIAN_TWIST"),
    (r"crunch", "CRUNCH/CRUNCH"),
    (r"superman", "HYPEREXTENSION/SUPERMAN_FROM_FLOOR"),
]
# Zusätzliche Suchbegriffe (Alltagsnamen), damit die Suche auch findet, was Garmin anders nennt
ALIASES = {
    "PLANK/PLANK": "plank unterarmstütz", "PLANK/SIDE_PLANK": "seitstütz side plank",
    "PLANK/MOUNTAIN_CLIMBER": "bergsteiger", "HIP_RAISE/HIP_RAISE": "glute bridge brücke beckenheben",
    "HIP_RAISE/SINGLE_LEG_HIP_RAISE": "glute bridge einbeinig brücke", "WARM_UP/OPPOSITE_ARM_AND_LEG_BALANCE": "bird dog vierfüßlerstand",
    "SQUAT/BODY_WEIGHT_WALL_SQUAT": "wandsitz wall sit", "LUNGE/DUMBBELL_BULGARIAN_SPLIT_SQUAT": "bulgarian split squat",
    "CALF_RAISE/STANDING_CALF_RAISE": "wadenheben", "PUSH_UP/PUSH_UP": "liegestütz", "BANDED_EXERCISES/ROW": "rudern mit band",
    "HYPEREXTENSION/SUPERMAN_FROM_FLOOR": "superman", "SQUAT/SQUAT": "kniebeuge",
}

# Häufige Übungen für Stabi/Kraft zu Hause – stehen im KI-Auftrag (plan_prompt), damit eine KI ohne Katalog
# gültige Kennungen nutzt. Jede Kennung prüft tests/test_exercises.py gegen den Katalog.
COMMON = [
    "PLANK/PLANK", "PLANK/SIDE_PLANK", "PLANK/SIDE_PLANK_WITH_LEG_LIFT", "PLANK/MOUNTAIN_CLIMBER",
    "HIP_STABILITY/DEAD_BUG", "WARM_UP/OPPOSITE_ARM_AND_LEG_BALANCE", "HIP_RAISE/HIP_RAISE",
    "HIP_RAISE/SINGLE_LEG_HIP_RAISE", "HIP_RAISE/KETTLEBELL_SWING", "SQUAT/SQUAT", "SQUAT/GOBLET_SQUAT",
    "SQUAT/BODY_WEIGHT_WALL_SQUAT", "SQUAT/STEP_UP", "SQUAT/PARTIAL_SINGLE_LEG_SQUAT", "LUNGE/LUNGE",
    "LUNGE/DUMBBELL_BULGARIAN_SPLIT_SQUAT", "DEADLIFT/ROMANIAN_DEADLIFT",
    "DEADLIFT/SINGLE_LEG_ROMANIAN_DEADLIFT_WITH_DUMBBELL", "CALF_RAISE/STANDING_CALF_RAISE", "PUSH_UP/PUSH_UP",
    "PULL_UP/PULL_UP", "ROW/ONE_ARM_BENT_OVER_ROW", "BANDED_EXERCISES/ROW", "BANDED_EXERCISES/PULL_APART",
    "BANDED_EXERCISES/EXTERNAL_ROTATION", "BANDED_EXERCISES/CLAM_SHELLS", "CORE/RUSSIAN_TWIST", "CRUNCH/CRUNCH",
    "HYPEREXTENSION/SUPERMAN_FROM_FLOOR", "PLYO/JUMP_SQUAT", "PLYO/BOX_JUMP", "TOTAL_BODY/BURPEE",
]


@lru_cache
def catalog() -> dict:
    return json.loads(CATALOG_FILE.read_text(encoding="utf-8"))


@lru_cache
def _index() -> dict[str, dict]:
    return {f"{e['c']}/{e['e']}": e for e in catalog()["exercises"]}


def fold(text: str) -> str:
    """Für Vergleiche: klein, ohne Akzente, ß → ss, Satzzeichen als Leerzeichen (Umlaute bleiben)."""
    text = unicodedata.normalize("NFKC", str(text)).casefold().replace("ß", "ss")
    return re.sub(r"[^\wäöü]+", " ", text).strip()


@lru_cache
def _unique_names() -> dict[str, str]:
    """Katalognamen (deutsch und englisch), die nur zu genau einer Übung gehören → Kennung. Ohne die allgemeinen
    Einträge je Kategorie (CALF_RAISE/CALF_RAISE „Wadenheben“) – dafür gibt es genauere Suchmuster."""
    seen: dict[str, set] = {}
    for key, e in _index().items():
        if e["c"] == e["e"]:
            continue
        for name in (e["de"], e["en"]):
            seen.setdefault(fold(name), set()).add(key)
    return {name: next(iter(keys)) for name, keys in seen.items() if len(keys) == 1}


def normalize_key(value) -> str | None:
    """"plank/side_plank", {"category": …, "exercise"|"exerciseName": …} → "PLANK/SIDE_PLANK" (ohne Prüfung)."""
    if isinstance(value, dict):
        value = f"{value.get('category', '')}/{value.get('exercise') or value.get('exerciseName') or ''}"
    if not isinstance(value, str) or "/" not in value:
        return None
    category, _, exercise = value.strip().upper().partition("/")
    category, exercise = category.strip().replace(" ", "_"), exercise.strip().replace(" ", "_")
    return f"{category}/{exercise}" if category and exercise else None


def get(key) -> dict | None:
    """Katalogeintrag zu einer Kennung, None wenn es die Kombination nicht gibt."""
    key = normalize_key(key)
    return _index().get(key) if key else None


def is_valid(key) -> bool:
    return get(key) is not None


def label(key) -> str:
    e = get(key)
    return e["de"] if e else ""


def weight_text(kg) -> str:
    """12.5 → "12,5 kg"."""
    try:
        return f"{float(kg):g} kg".replace(".", ",")
    except (TypeError, ValueError):
        return ""


def by_name(name: str) -> str | None:
    """Kennung zu einem frei geschriebenen Namen: eindeutiger Katalogname, sonst Suchmuster, sonst None."""
    folded = fold(name)
    if not folded:
        return None
    if folded in _unique_names():
        return _unique_names()[folded]
    lower = str(name).lower()
    return next((key for pattern, key in PATTERNS if re.search(pattern, lower)), None)


def resolve(exercise) -> str | None:
    """Garmin-Kennung einer Zirkel-Übung (Text oder Objekt) – nur Kennungen, die im Katalog stehen."""
    if isinstance(exercise, str):
        exercise = {"name": exercise}
    explicit = normalize_key(exercise.get("garmin"))
    if explicit and explicit in _index():
        return explicit
    key = by_name(exercise.get("name", ""))
    return key if key in _index() else None


def search(query: str = "", category: str = "", muscle: str = "", limit: int = 20) -> list[dict]:
    """Übungen suchen (deutsch/englisch, Kategorie, Muskelgruppe) → [{garmin, name, name_en, category, muscles, new?}]."""
    words = fold(query).split()
    category, muscle = category.strip().upper(), muscle.strip().upper()
    cats = catalog()["categories"]
    hits = []
    for key, e in _index().items():
        if category and e["c"] != category or muscle and muscle not in e["m"] + e["m2"]:
            continue
        text = fold(" ".join((e["de"], e["en"], cats[e["c"]]["de"], cats[e["c"]]["en"], key, ALIASES.get(key, ""))))
        if all(w in text for w in words):
            names, wanted = (fold(e["de"]), fold(e["en"])), " ".join(words)
            rank = (0 if wanted in names else 1 if words and any(n.startswith(wanted) for n in names) else 2,
                    e.get("fit") is False, len(e["de"]))
            hits.append((rank, key, e))
    hits.sort(key=lambda h: h[0])
    return [{"garmin": key, "name": e["de"], "name_en": e["en"], "category": cats[e["c"]]["de"],
             "muscles": e["m"], **({"new": True} if e.get("fit") is False else {})}
            for _, key, e in hits[:limit]]
