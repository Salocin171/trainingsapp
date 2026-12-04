"""Garmin-Übungskatalog (Kraft) neu erzeugen → app/static/garmin-exercises.json

Quellen (vom Workout-Builder auf connect.garmin.com, ohne Anmeldung abrufbar):
  - https://connect.garmin.com/web-data/exercises/Exercises.json
      Kategorien → Übungen (Schlüssel wie im Workout-JSON: category + exerciseName), Muskelgruppen,
      isBodyWeight, counterpart (Variante mit Zusatzgewicht)
  - https://connect.garmin.com/web-translations/exercise_types/exercise_types.properties     (englische Namen)
  - https://connect.garmin.com/web-translations/exercise_types/exercise_types_de.properties  (deutsche Namen)
Gegenprüfung: FIT-Profil aus dem Paket fitdecode (exercise_category, *_exercise_name). Übungen, die dort fehlen,
sind neuer als dieses Profil – ältere Uhren kennen sie evtl. nicht („fit": false im Katalog).

Aufruf (im App-Ordner):  .venv/bin/python scripts/garmin_exercises.py
Danach `pytest tests/test_exercises.py` laufen lassen – die Tests prüfen, dass alles, was die App an Garmin sendet,
im Katalog steht.
"""
import json
import re
import sys
import urllib.request
from datetime import date
from pathlib import Path

BASE = "https://connect.garmin.com"
CATALOG_URL = f"{BASE}/web-data/exercises/Exercises.json"
NAMES_URL = f"{BASE}/web-translations/exercise_types/exercise_types{{}}.properties"
OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "garmin-exercises.json"

# Muskelgruppen aus Exercises.json – Garmin liefert dafür keine Übersetzung mit, deshalb hier von Hand
MUSCLES_DE = {
    "ABDUCTORS": "Abduktoren", "ABS": "Bauch", "ADDUCTORS": "Adduktoren", "BICEPS": "Bizeps", "CALVES": "Waden",
    "CHEST": "Brust", "FOREARM": "Unterarm", "GLUTES": "Gesäß", "HAMSTRINGS": "Beinbeuger", "HIPS": "Hüfte",
    "LATS": "Latissimus", "LOWER_BACK": "Unterer Rücken", "OBLIQUES": "Seitliche Bauchmuskeln",
    "QUADS": "Oberschenkel vorn", "SHOULDERS": "Schultern", "TRAPS": "Trapez", "TRICEPS": "Trizeps",
}


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Trainingsapp catalog script)"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def properties(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        if "=" in line and not line.lstrip().startswith(("#", "!")):
            key, _, value = line.partition("=")
            out[key.strip()] = re.sub(r"\s+", " ", value.strip())
    return out


def readable(key: str) -> str:
    """Fallback ohne Übersetzung: SINGLE_LEG_HIP_RAISE → Single Leg Hip Raise."""
    return " ".join(w.capitalize() for w in key.strip("_").split("_"))


def name_for(names: dict, category: str, exercise: str) -> str | None:
    # Kategorie-eigener Name zuerst (PLANK_PLANK = „Unterarmstütz“, exercise_type_PLANK = Yoga-„Bretthaltung“)
    return names.get(f"{category}_{exercise}") or names.get(f"exercise_type_{exercise}")


def fit_names() -> tuple[str, dict[str, set[str]]]:
    """FIT-Profil: Version und je Kategorie die bekannten Übungsnamen (GROSS, ohne führende Ziffern-Unterstriche)."""
    from fitdecode import profile

    head = Path(profile.__file__).read_text(encoding="utf-8")[:600]
    version = (re.search(r"SDK VERSION ([\d.]+)", head) or [None, "?"])[1]
    out = {}
    for category in profile.FIELD_TYPES["exercise_category"].enum.values():
        field = profile.FIELD_TYPES.get(f"{category}_exercise_name")
        out[category.upper()] = {n.upper() for n in field.enum.values()} if field else set()
    return version, out


def build() -> dict:
    raw = json.loads(fetch(CATALOG_URL))["categories"]
    en = properties(fetch(NAMES_URL.format("")).decode("utf-8"))
    de = properties(fetch(NAMES_URL.format("_de")).decode("utf-8"))
    version, fit = fit_names()
    categories, exercises = {}, []
    for category, body in raw.items():
        categories[category] = {"en": en.get(f"category_type_{category}") or readable(category),
                                "de": de.get(f"category_type_{category}") or en.get(f"category_type_{category}")
                                or readable(category)}
        for exercise, info in body["exercises"].items():
            item = {
                "c": category, "e": exercise,
                "en": name_for(en, category, exercise) or readable(exercise),
                "de": name_for(de, category, exercise) or name_for(en, category, exercise) or readable(exercise),
                "m": info.get("primaryMuscles") or [], "m2": info.get("secondaryMuscles") or [],
            }
            if info.get("isBodyWeight"):
                item["bw"] = True
            if info.get("counterpart"):
                item["w"] = info["counterpart"]  # Variante mit Zusatzgewicht (gleiche Kategorie)
            # Allgemeiner Eintrag der Kategorie (z. B. CORE/CORE) steht im FIT-Profil nur als Kategorie
            generic = exercise == category
            if category not in fit or not generic and exercise.lstrip("_") not in fit[category]:
                item["fit"] = False
            exercises.append(item)
    for e in exercises:
        e["m"] = [m for m in e["m"] if m]
        e["m2"] = [m for m in e["m2"] if m]
    return {
        "source": CATALOG_URL,
        "names": NAMES_URL.format("{,_de}"),
        "generated": date.today().isoformat(),
        "fit_profile": version,
        "muscles": {k: {"de": v, "en": readable(k)} for k, v in MUSCLES_DE.items()},
        "categories": categories,
        "exercises": exercises,
    }


def main() -> None:
    catalog = build()
    unknown_muscles = {m for e in catalog["exercises"] for m in e["m"] + e["m2"]} - MUSCLES_DE.keys()
    if unknown_muscles:
        sys.exit(f"Neue Muskelgruppen ohne deutschen Namen: {sorted(unknown_muscles)} – in MUSCLES_DE ergänzen")
    text = json.dumps(catalog, ensure_ascii=False, separators=(",", ":"))
    # eine Übung pro Zeile – kleine Diffs beim Neuerzeugen
    text = text.replace(',{"c":', ',\n{"c":')
    OUT.write_text(text + "\n", encoding="utf-8")
    new = sum(1 for e in catalog["exercises"] if e.get("fit") is False)
    print(f"{OUT}: {len(catalog['categories'])} Kategorien, {len(catalog['exercises'])} Übungen "
          f"({new} nicht im FIT-Profil {catalog['fit_profile']})")


if __name__ == "__main__":
    main()
