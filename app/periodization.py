"""Periodisierung: Trainingsblöcke, Belastungs-/Entlastungswochen, Wochenstunden, Hitzetraining.

Alles wird rückwärts vom Wettkampf gezählt. `weeks_out` = Anzahl Wochen (Mo–So) bis zur
Rennwoche, die Rennwoche selbst hat weeks_out = 0.

    … Grundlage | Aufbau 1 | Aufbau 2 | Wettkampfspezifisch | Tapering | Rennen | Regeneration

Der Belastungsrhythmus (z. B. 3 Wochen Belastung, 1 Woche Entlastung) ist ebenfalls am
Wettkampf ausgerichtet: Die letzte Woche vor dem Tapering ist immer die härteste Woche.
Alternativ legt die Einstellung `cycle_start` (Montag der 1. Belastungswoche) den Rhythmus fest –
dann wird ab diesem Datum vorwärts gezählt, z. B. passend zu einem eigenen Saisonplan. Fiele die Entlastung
direkt vor das Tapering, bleibt diese Woche eine Belastungswoche.
`taper_weeks` überschreibt die Taper-Länge der Wettkampfart (inkl. Rennwoche).
Anpassen: Blocklängen in RACE_PLANS, Umfang in BLOCK_VOLUME, Hitzetraining in HEAT_SESSIONS.
"""
from datetime import date, timedelta

from . import races

# Blöcke rückwärts vom Wettkampf: (Schlüssel, Länge in Wochen); None = alles davor.
# Schlüssel wie races.DISTANCES (die Wettkampfart des Saisonziels); fehlt einer, gilt "other".
_SHORT = [("taper", 1), ("peak", 4), ("build2", 4), ("build1", 4), ("base", None)]       # 5 km, 10 km, Sprint
_MIDDLE = [("taper", 2), ("peak", 4), ("build2", 5), ("build1", 5), ("base", None)]      # Halbmarathon, Olympisch …
_LONG = [("taper", 3), ("peak", 6), ("build2", 6), ("build1", 6), ("base", None)]        # Marathon, Ultra
RACE_PLANS = {
    "ironman": [("taper", 3), ("peak", 8), ("build2", 8), ("build1", 8), ("base", None)],
    "half": [("taper", 2), ("peak", 6), ("build2", 6), ("build1", 6), ("base", None)],
    "other": _MIDDLE,
    "tri_sprint": _SHORT, "tri_olympic": _MIDDLE,
    "run_5k": _SHORT, "run_10k": _SHORT, "run_half": _MIDDLE, "run_marathon": _LONG, "run_ultra": _LONG,
    "ride": _MIDDLE, "ride_granfondo": [("taper", 2), ("peak", 6), ("build2", 6), ("build1", 6), ("base", None)],
    "row_2k": _MIDDLE, "row_long": _MIDDLE,
    "swim_400": _MIDDLE, "swim_1500": _MIDDLE, "swim_5k": _MIDDLE, "swim_10k": _LONG,
}
RACE_TYPES = {k: d.label for k, d in races.DISTANCES.items()}
BLOCK_NAMES = {
    "base": "Grundlage", "build1": "Aufbau 1", "build2": "Aufbau 2", "peak": "Wettkampfspezifisch",
    "taper": "Tapering", "transition": "Regeneration",
}
BLOCK_FOCUS = {
    "base": "Aerobe Grundlage, Technik, Kraft/Stabi aufbauen",
    "build1": "Schwelle und Sweet Spot, Umfang steigt",
    "build2": "Längere Schwellenblöcke, Koppeltraining, Umfang steigt weiter",
    "peak": "Wettkampftempo, lange Koppeleinheiten, Verpflegung üben",
    "taper": "Umfang runter, Intensität halten, frisch werden",
    "transition": "Erholen nach dem Wettkampf, nur locker und nach Gefühl",
}
# Abweichender Fokus je Schwerpunkt-Sportart (Einstellung main_sport); was fehlt, kommt aus BLOCK_FOCUS
SPORT_FOCUS = {
    "run": {"build2": "Längere Schwellen- und Tempoläufe, langer Lauf wächst",
            "peak": "Wettkampftempo, lange Läufe mit Tempoanteil, Verpflegung üben"},
    "ride": {"build2": "Längere Schwellenblöcke, lange Ausfahrten wachsen",
             "peak": "Wettkampftempo, lange Ausfahrten, Verpflegung und Position üben"},
    "row": {"base": "Aerobe Grundlage (UT2), Technik, Kraft/Stabi aufbauen",
            "build2": "Längere Schwellenintervalle, Umfang steigt weiter",
            "peak": "Wettkampftempo und Renneinteilung, kurze harte Intervalle"},
    "swim": {"build2": "Längere Schwellensätze, Umfang steigt weiter",
             "peak": "Wettkampftempo, Renneinteilung und Freiwasser üben"},
    "strength": {"base": "Saubere Technik, Umfang aufbauen, Beweglichkeit", "build1": "Gewichte steigern, 8–12 Wiederholungen",
                 "build2": "Schwerer, weniger Wiederholungen", "peak": "Wettkampfübungen, schwer und mit langen Pausen"},
}
# Ohne Wettkampf (kein Datum) gibt es keinen Taper – der Grundlagen-Block bekommt einen allgemeinen Fokus
NO_RACE_FOCUS = "Allgemeine Fitness: Umfang im Belastungsrhythmus, etwas Intensität, Kraft/Stabi"
NO_RACE_STRENGTH = "Ganzer Körper, 8–12 Wiederholungen, Gewicht nach und nach steigern, dazu Dehnen"


def focus(block: str, settings: dict) -> str:
    if block == "base" and not settings.get("goal_date"):
        return NO_RACE_STRENGTH if settings.get("main_sport") == "strength" else NO_RACE_FOCUS
    return SPORT_FOCUS.get(settings.get("main_sport") or "", {}).get(block) or BLOCK_FOCUS[block]


# Anteil der Wochenstunden (Einstellung "week_hours" bzw. Verlauf "week_hours_history") je Block.
# Soll einer Woche = Wochenstunden × Blockanteil × Stufe im Zyklus (Belastung 0,95 → 1,0 → 1,05, Entlastung 0,6).
BLOCK_VOLUME = {"base": 1.0, "build1": 1.0, "build2": 1.0, "peak": 1.05, "transition": 0.4}
TAPER_VOLUME = [0.4, 0.6, 0.75]  # Rennwoche, 1 Woche vorher, 2 Wochen vorher
RECOVERY_VOLUME = 0.6            # Entlastungswoche relativ zur Belastung im Block
TRANSITION_WEEKS = 2             # Regenerationswochen nach dem Wettkampf
# Hitzeakklimatisierung ~6 Wochen vor dem Renntag, nur mit der Einstellung heat_training (z. B. für ein Sommerrennen):
# weeks_out → Anzahl Hitzeeinheiten in dieser Woche.
# (weeks_out 5 = Woche, die 6 Wochen vor dem Renntag beginnt; Rennwoche selbst ohne neue Reize)
HEAT_SESSIONS = {5: 3, 4: 3, 3: 4, 2: 4, 1: 3, 0: 1}


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def race_date(settings: dict) -> date | None:
    return date.fromisoformat(settings["goal_date"]) if settings.get("goal_date") else None


def _plan(settings: dict) -> list[tuple[str, int | None]]:
    plan = RACE_PLANS.get(settings.get("race_type") or "other", RACE_PLANS["other"])
    taper = int(settings.get("taper_weeks") or 0)
    return [("taper", taper), *plan[1:]] if taper else plan


def _cycle(settings: dict, week_start: date, weeks_out: int | None, taper_len: int, n: int) -> tuple[int, bool] | None:
    """(Woche im Zyklus 1…n, Entlastung?) oder None (kein Rhythmus, z. B. vor dem Zyklusstart)."""
    if not n:
        return None
    if settings.get("cycle_start"):  # fester Start: vorwärts zählen, Woche n ist Entlastung
        k = (week_start - monday(date.fromisoformat(settings["cycle_start"]))).days // 7
        # die letzte Woche vor dem Tapering bleibt Belastung: frisch wird man im Taper, nicht schon davor
        return (k % n + 1, k % n == n - 1 and weeks_out != taper_len) if k >= 0 else None
    if weeks_out is not None:  # rückwärts vom Rennen: letzte Woche vor dem Tapering = letzte Belastungswoche
        pos = (weeks_out - taper_len + 1) % n
        return (n if pos == 0 else n - pos, pos == 0)
    # Wochen durchzählen statt Kalenderwoche: Nach einem Jahr mit 53 Wochen käme sonst Woche 1 zweimal
    pos = ((week_start - date(2025, 12, 29)).days // 7 + 1) % n
    return (n if pos == 0 else pos, pos == 0)


CYCLE_COLORS = 4  # Farben im Kalender, reihum je Zyklus (nebeneinanderliegende Zyklen nie gleich)


def _cycle_number(settings: dict, week_start: date, cycle_week: int | None, n: int) -> dict:
    """cycle_no: laufende Nummer ab `cycle_start` (1 = erster Zyklus), sonst None; cycle_color: 0…CYCLE_COLORS-1."""
    if not cycle_week:
        return {"cycle_no": None, "cycle_color": None}
    first = week_start - timedelta(weeks=cycle_week - 1)
    if settings.get("cycle_start"):
        no = (first - monday(date.fromisoformat(settings["cycle_start"]))).days // (7 * n) + 1
        return {"cycle_no": no, "cycle_color": (no - 1) % CYCLE_COLORS}
    # ohne festen Start (rückwärts vom Rennen): nur eine stabile Farbe, keine Nummer
    return {"cycle_no": None, "cycle_color": (first - date(2000, 1, 3)).days // (7 * n) % CYCLE_COLORS}


def _block_at(plan: list, weeks_out: int) -> tuple[str, int, int | None]:
    """(Block, erste weeks_out des Blocks, Länge) für eine Woche vor dem Rennen."""
    start = 0
    for key, length in plan:
        if length is None or weeks_out < start + length:
            return key, start, length
        start += length
    raise AssertionError("Plan muss mit einem offenen Block enden")


def _load_step(cycle_week: int, cycle_len: int) -> float:
    """Belastungswochen steigern sich innerhalb des Zyklus, z. B. 0.95 → 1.0 → 1.05 (±5 %)."""
    load_weeks = max(1, cycle_len - 1)
    return 0.95 + 0.1 * (cycle_week - 1) / max(1, load_weeks - 1)


# --- Verlauf der Wochenstunden --------------------------------------------------
# `week_hours_history` = [{"start": Montag oder "" (= von Anfang an), "hours": h}, …]. Jede Woche rechnet mit dem
# Wert, der damals eingestellt war – ein neues Ziel ändert also nicht nachträglich das Soll vergangener Wochen.

def week_hours_on(settings: dict, week_start: date) -> int | float:
    """Wochenstunden (Belastungswoche), die für die Woche ab `week_start` galten."""
    history = sorted(settings.get("week_hours_history") or [], key=lambda e: e["start"])
    if not history:
        return settings.get("week_hours") or 0
    valid = [e["hours"] for e in history if e["start"] <= week_start.isoformat()]
    return valid[-1] if valid else history[0]["hours"]


def normalize_hours_history(history: list[dict]) -> list[dict]:
    """Starttage auf Montag, je Woche ein Eintrag (der letzte gewinnt), sortiert, Einträge ohne Änderung weg."""
    by_start: dict[str, float] = {}
    for e in history:
        start = monday(date.fromisoformat(e["start"])).isoformat() if e.get("start") else ""
        by_start[start] = int(e["hours"]) if float(e["hours"]).is_integer() else e["hours"]
    out: list[dict] = []
    for start in sorted(by_start):
        if not out or out[-1]["hours"] != by_start[start]:
            out.append({"start": start, "hours": by_start[start]})
    return out


def set_week_hours(history: list[dict], old_hours: float, new_hours: float, week_start: date) -> list[dict]:
    """Neuer Wert gilt ab der Woche `week_start` (und danach); frühere Wochen behalten ihr Soll."""
    start = monday(week_start).isoformat()
    history = history or [{"start": "", "hours": old_hours}]  # erster Eintrag: bisheriger Wert von Anfang an
    return normalize_hours_history([e for e in history if e["start"] < start] + [{"start": start, "hours": new_hours}])


def week_info(settings: dict, day: date) -> dict:
    """Alles über die Trainingswoche, in der `day` liegt."""
    start = monday(day)
    n = int(settings.get("recovery_every") or 0)
    hours = week_hours_on(settings, start)
    race = race_date(settings)
    info = {
        "week_start": start.isoformat(), "block": "base", "block_week": None, "block_weeks": None,
        "cycle_week": None, "cycle_len": n or None, "recovery": False, "weeks_to_race": None,
        "heat": False, "heat_sessions": 0, "race_week": False,
    }
    volume = BLOCK_VOLUME["base"]

    weeks_out = (monday(race) - start).days // 7 if race else None
    if weeks_out is not None and weeks_out >= 0:
        plan = _plan(settings)
        block, first, length = _block_at(plan, weeks_out)
        taper_len = plan[0][1]
        info.update(block=block, weeks_to_race=weeks_out, race_week=weeks_out == 0)
        if length:
            info.update(block_week=first + length - weeks_out, block_weeks=length)
        if block == "taper":
            volume = TAPER_VOLUME[min(weeks_out, len(TAPER_VOLUME) - 1)]
        else:
            volume = BLOCK_VOLUME[block]
            cycle = _cycle(settings, start, weeks_out, taper_len, n)
            if cycle:
                info.update(cycle_week=cycle[0], recovery=cycle[1])
        if weeks_out in HEAT_SESSIONS and settings.get("heat_training"):
            info.update(heat=True, heat_sessions=HEAT_SESSIONS[weeks_out])
    elif weeks_out is not None and -weeks_out <= TRANSITION_WEEKS:
        info["block"] = "transition"
        volume = BLOCK_VOLUME["transition"]
    elif cycle := _cycle(settings, start, None, 0, n):
        info.update(cycle_week=cycle[0], recovery=cycle[1])
    if settings.get("cycle_start") and start < monday(date.fromisoformat(settings["cycle_start"])):
        info["cycle_starts"] = settings["cycle_start"]  # Vorlauf vor dem 1. Zyklus (z. B. Reset-Block)

    if info["cycle_week"]:
        volume *= RECOVERY_VOLUME if info["recovery"] else _load_step(info["cycle_week"], n)
    info.update(_cycle_number(settings, start, info["cycle_week"], n))
    info["block_name"] = BLOCK_NAMES[info["block"]]
    info["focus"] = focus(info["block"], settings)
    info["week_hours"] = hours
    info["target_hours"] = round(hours * volume, 1)
    return info


def next_recovery_week(settings: dict, day: date) -> str | None:
    """Montag der nächsten Entlastungswoche (oder None, z. B. im Tapering)."""
    for i in range(1, 13):
        info = week_info(settings, monday(day) + timedelta(weeks=i))
        if info["block"] == "taper":
            return None
        if info["recovery"]:
            return info["week_start"]
    return None


def cycle_window(settings: dict, today: date, cycles: int = 2) -> tuple[int, int]:
    """(Wochen zurück, Wochen voraus) für die Wochenübersicht: immer `cycles` ganze Zyklen.

    Gezeigt werden der vorige und der laufende Zyklus; gibt es keinen vorigen (z. B. Vorlauf),
    der laufende und der nächste. Rutscht also am Montag nach jeder Entlastungswoche um einen Zyklus weiter.
    Ohne Belastungsrhythmus (Tapering, Regeneration, kein Zyklus eingestellt): 8 Wochen rund um heute.
    """
    info = week_info(settings, today)
    n = info["cycle_len"]
    if not (n and info["cycle_week"]):
        return 4, 3
    current = info["cycle_week"] - 1  # Wochen seit Beginn des laufenden Zyklus
    previous = week_info(settings, monday(today) - timedelta(weeks=current + n))
    before = current + n * (cycles - 1) if previous["cycle_week"] == 1 and "cycle_starts" not in previous else current
    return before, n * cycles - 1 - before


def calendar_weeks(settings: dict, start: date, end: date) -> list[dict]:
    """Block und Zykluswoche je Kalenderwoche zwischen start und end (zum Einfärben des Kalenders).

    `starts` = hier beginnt ein neuer Zyklus oder Block (Trennlinie im Kalender).
    """
    keys = ("week_start", "block", "block_name", "cycle_week", "cycle_len", "cycle_no", "cycle_color", "recovery",
            "race_week")
    prev = week_info(settings, monday(start) - timedelta(weeks=1))
    weeks, day = [], monday(start)
    while day <= end:
        info = week_info(settings, day)
        weeks.append({k: info[k] for k in keys} | {
            "prelude": "cycle_starts" in info,
            "starts": info["cycle_week"] == 1 or info["block"] != prev["block"],
        })
        prev, day = info, day + timedelta(weeks=1)
    return weeks


def timeline(settings: dict, today: date) -> list[dict]:
    """Blöcke von heute bis zum Rennen mit Start/Ende (für die Übersicht)."""
    race = race_date(settings)
    if not race or race < today:
        return []
    race_monday = monday(race)
    blocks, offset = [], 0
    for key, length in _plan(settings):
        last = race_monday - timedelta(weeks=offset)          # Montag der letzten Blockwoche
        first = race_monday - timedelta(weeks=offset + length - 1) if length else monday(today)
        end = race if offset == 0 else last + timedelta(days=6)
        if end >= today:
            blocks.append({"key": key, "name": BLOCK_NAMES[key], "start": max(first, monday(today)).isoformat(),
                           "end": end.isoformat()})
        if length is None:
            break
        offset += length
    return list(reversed(blocks))


# --- Ziel-CTL und Rampenrisiko ----------------------------------------------
# Anteil, um den sich die CTL pro Woche auf den Tagesdurchschnitt der TSS zubewegt (42-Tage-Konstante)
CTL_WEEK_FACTOR = 1 - (1 - 1 / 42) ** 7
TSS_PER_HOUR = 56  # ≈ IF 0,75 – typischer Wochenschnitt im Ausdauertraining
# CTL-Anstieg pro Woche: (CTL bis, niedriges Risiko bis, mittleres Risiko bis) – darüber hohes Risiko
# Quelle: TrainingPeaks-Blog „Track triathlon training“
RAMP_RISK = [(45, 3, 6), (70, 4, 7), (float("inf"), 5, 8)]


def ramp_risk(ctl: float, ramp: float) -> str:
    """'low' | 'medium' | 'high' für einen CTL-Anstieg pro Woche bei aktueller CTL."""
    for ctl_max, low, medium in RAMP_RISK:
        if ctl <= ctl_max:
            return "low" if ramp <= low else "medium" if ramp <= medium else "high"
    return "high"


def ctl_plan(settings: dict, today: date, ctl: float) -> dict | None:
    """Was braucht es, um die Ziel-CTL bis zum Beginn des Taperings zu erreichen?"""
    target, race = float(settings.get("target_ctl") or 0), race_date(settings)
    if not target or not race or race < today:
        return None
    taper_weeks = _plan(settings)[0][1]
    taper_start = monday(race) - timedelta(weeks=taper_weeks - 1)
    weeks = (taper_start - today).days / 7
    if weeks < 1:
        return {"target": target, "ctl": round(ctl, 1), "taper_start": taper_start.isoformat(), "weeks": 0}
    ramp = (target - ctl) / weeks
    weekly_tss = 7 * (ctl + ramp / CTL_WEEK_FACTOR)  # nötiger Ø-Tages-TSS, damit CTL um `ramp` je Woche steigt
    return {
        "target": target, "ctl": round(ctl, 1), "taper_start": taper_start.isoformat(), "weeks": round(weeks, 1),
        "ramp": round(ramp, 1), "risk": ramp_risk(ctl, ramp),
        "weekly_tss": round(weekly_tss), "weekly_hours": round(weekly_tss / TSS_PER_HOUR, 1),
    }
