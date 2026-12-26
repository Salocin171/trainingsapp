"""Kraft: Gewichte aus erledigten Einheiten merken und das nächste vorschlagen. Reine Funktionen.

Ein Eintrag je Übung und Einheit; dieselbe Übung erkennt exercises.resolve (Garmin-Kennung, sonst der Name).
shortcut: ein Gewicht je Übung und Einheit, nicht je Satz – nötig, wenn jemand Pyramiden oder Drop-Sätze protokollieren will.
"""
from datetime import date

from . import exercises
from .templates import circuit_exercises

# Steigern nach ACSM 2009 („Progression Models in Resistance Training“): um 2–10 %, wenn die Last in zwei Einheiten
# hintereinander 1–2 Wiederholungen mehr zulässt. Die App kennt nur die Anstrengung der ganzen Einheit; dass bis RPE 7 noch
# Wiederholungen übrig waren, ist eine eigene Zuordnung.
EASY_RPE = 7
STEPS = ((10, 0.5), (25, 1), (100, 2.5))  # unter so viel kg → Schritt, darüber LAST_STEP; ab 5 kg immer 2–10 %
LAST_STEP = 5


def _key(ex: dict) -> str:
    return exercises.resolve(ex) or exercises.fold(ex.get("name", ""))


def next_weight(entries: list[dict]) -> float:
    """Gewicht für das nächste Mal: das letzte, nach zwei leicht genug empfundenen Einheiten damit eine Stufe mehr."""
    last, *before = reversed(entries)
    weight = last["weight"]
    easy = [e["rpe"] is not None and e["rpe"] <= EASY_RPE for e in (last, *before[:1])]
    if len(easy) < 2 or not all(easy) or before[0]["weight"] != weight or before[0]["reps"] != last["reps"]:
        return weight
    return round(weight + next((step for limit, step in STEPS if weight < limit), LAST_STEP), 1)


def lifts(workouts: list[dict]) -> list[dict]:
    """Verlauf aus erledigten Kraft-Einheiten (älteste zuerst) → je Übung {"name", "names", "garmin", "entries": [{"date",
    "weight", "reps", "rpe"}], "next"}, die zuletzt gemachte zuerst. Übungen ohne Gewicht zählen nicht."""
    out: dict[str, dict] = {}
    for w in sorted(workouts, key=lambda w: w["date"]):
        session: dict[str, dict] = {}
        for ex in circuit_exercises(w.get("circuit") or {}):
            if not ex.get("weight") or not _key(ex):
                continue
            item = out.setdefault(_key(ex), {"names": [], "entries": []})
            item.update(name=ex["name"], garmin=exercises.resolve(ex))
            if (name := exercises.fold(ex["name"])) not in item["names"]:
                item["names"].append(name)
            if ex["weight"] > session.get(_key(ex), {}).get("weight", 0):  # kommt sie zweimal vor, zählt das schwerere
                session[_key(ex)] = {"date": w["date"], "weight": float(ex["weight"]), "reps": ex.get("reps") or None,
                                     "rpe": w.get("rpe")}
        for key, entry in session.items():
            out[key]["entries"].append(entry)
    for item in out.values():
        item["next"] = next_weight(item["entries"])
    return sorted(out.values(), key=lambda x: x["entries"][-1]["date"], reverse=True)


def fill(circuit: dict, history: list[dict], raise_weight: bool = True) -> tuple[dict, list[str]]:
    """Übungen ohne Gewicht bekommen das nächste aus dem Verlauf → (Zirkel, Texte zu gesteigerten Gewichten).
    raise_weight=False (Entlastungswoche): nur das letzte Gewicht."""
    known = {item["garmin"] or item["names"][0]: item for item in history}
    items, notes = [], []
    for ex in circuit_exercises(circuit):
        item = known.get(_key(ex))
        if item and not ex.get("weight"):
            last, weight = item["entries"][-1]["weight"], item["next"] if raise_weight else item["entries"][-1]["weight"]
            ex = {**ex, "weight": weight}
            if weight > last:
                notes.append(f"{ex['name']} {exercises.weight_text(last)} → {exercises.weight_text(weight)}")
        items.append(ex)
    return {**circuit, "exercises": items}, notes


def brief(history: list[dict], today: date, days: int = 60) -> str:
    """Letzte Gewichte für den KI-Auftrag, z. B. „Goblet-Kniebeuge 20 kg × 10 (RPE 6)“."""
    recent = [x for x in history if (today - date.fromisoformat(x["entries"][-1]["date"])).days <= days]
    return ", ".join(f"{x['name']} {exercises.weight_text(e['weight'])}" + (f" × {e['reps']}" if e["reps"] else "")
                     + (f" (RPE {e['rpe']:g})" if e["rpe"] is not None else "") for x in recent for e in x["entries"][-1:])
