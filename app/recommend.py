"""Trainingsempfehlungen.

Ablauf:
1. Woche einordnen (periodization.week_info): Block, Belastungs-/Entlastungswoche, Soll-Stunden,
   Hitzetraining.
2. Wochenmuster abarbeiten: Jeder Tag hat eine Liste von Einheiten (Sport + Typ). Bereits geplante
   Workouts und heute erledigte Aktivitäten füllen passende Einheiten, freie Einheiten bekommen einen
   Vorschlag. Die noch offenen Wochenstunden werden gewichtet auf die freien Einheiten verteilt.
3. Regeln passen jeden Vorschlag an (Ermüdung, Abstand harter Einheiten, Bereitschaft, Rennwoche …),
   die Belastung wird Tag für Tag mitsimuliert.
Jede Anpassung wird als Begründung mitgegeben, damit nachvollziehbar bleibt, warum.
"""
from datetime import date, timedelta
from functools import cache

from . import nutrition, periodization, races as race_rules, templates, zones
from .load import form_label, form_pct, step_load
from .workouts import estimate_tss

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKDAY_DE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
ENDURANCE = templates.ENDURANCE_SPORTS
SPORT_DE = {"swim": "Schwimmen", "ride": "Rad", "run": "Laufen", "row": "Rudern", "strength": "Kraft/Stabi",
            "mobility": "Dehnen/Yoga"}
TYPE_DE = {"recovery": "Regeneration", "easy": "locker", "hard": "hart", "long": "lang"}

# Anteil einer Einheit an den Wochenstunden: Typ × Sportart
TYPE_WEIGHT = {"recovery": 0.5, "easy": 1.0, "hard": 1.1, "long": 2.2}
SPORT_WEIGHT = {"swim": 0.7, "ride": 1.3, "run": 0.8, "row": 1.0}
# Dauer (Minuten) für Stabi/Kraft je Block und für Dehnen/Yoga – voll ab FULL_FIXED_HOURS Wochenstunden, darunter
# anteilig, aber nicht unter die Mindestdauer der Vorlage (eigene Regel: bei 3 h/Woche keine 45 min Stabi)
STRENGTH_MINUTES = {"base": 45, "build1": 40, "build2": 35, "peak": 30, "taper": 20, "transition": 30}
MOBILITY_MINUTES = 25
FULL_FIXED_HOURS = 8
# Ermüdung in % der Fitness (load.form_pct): Warnung, keine Intensität mehr, nur noch Regeneration
RISK_FORM, NO_INTENSITY_FORM, ONLY_RECOVERY_FORM = -30, -25, -35
# Wenig Stunden: Einheiten, die unter die Mindestdauer ihrer Vorlage fielen, fallen weg – zuerst Regeneration und
# lockere Einheiten (die kürzesten zuerst), harte höchstens jede dritte der übrigen, die langen zuletzt
DROP_RANK = {"recovery": 0, "easy": 1, "hard": 2, "long": 3}
SLOT_TEMPLATE = {"recovery": "recovery", "easy": "endurance", "long": "long", "hard": "tempo"}
HARD_ROTATION = {
    "base": ["sweetspot", "tempo"],
    "build1": ["threshold", "sweetspot"],
    "build2": ["threshold", "vo2max", "sweetspot"],
    "peak": ["race_pace", "threshold"],
    "taper": ["threshold", "race_pace"],  # Umfang sinkt, Intensität bleibt
    "transition": ["endurance"],
}
BRICK_MINUTES = {"build2": 20, "peak": 30, "taper": 15}
POOR_HRV = {"LOW": "niedrig", "POOR": "schlecht", "UNBALANCED": "unausgeglichen"}  # Garmin → Text

HEAT_NOTE = ("\n\nHitzetraining: Indoor ohne Ventilator bzw. mit einer Lage mehr, locker bleiben (Puls zählt, "
             "nicht Watt/Tempo). Mit Elektrolyten trinken, vorher/nachher wiegen. "
             "Alternative: 20–30 min Sauna direkt nach dem Training.")
# Hinweise je Schwerpunkt (main_sport) für den wettkampfspezifischen Block und die Rennwoche
PEAK_HINT = {
    "triathlon": "Wettkampfspezifisch: Freiwasser mit Neo schwimmen, Rennrad in Aeroposition, "
                 "Verpflegung und Material wie im Rennen testen.",
    "run": "Wettkampfspezifisch: Wettkampftempo üben, Schuhe und Verpflegung wie im Rennen testen.",
    "ride": "Wettkampfspezifisch: Wettkampftempo und Position üben, Verpflegung und Material wie im Rennen testen.",
    "row": "Wettkampfspezifisch: Renneinteilung (Start, Streckenschlag, Endspurt) und Wettkampftempo üben.",
    "swim": "Wettkampfspezifisch: Wettkampftempo, Start und Wenden üben, vor Freiwasserrennen draußen schwimmen.",
    "strength": "Wettkampfspezifisch: die Übungen des Wettkampfs, schwer und mit langen Pausen.",
}
RACE_WEEK_HINT = {
    "triathlon": "Rennwoche: Material checken, Rad zum Check-in vorbereiten, ab 2 Tage vorher "
                 "Kohlenhydrate laden (8–10 g pro kg Körpergewicht), viel schlafen.",
    "long": "Rennwoche: Material checken, ab 2 Tage vorher Kohlenhydrate laden (8–10 g pro kg Körpergewicht), "
            "viel schlafen.",
    "short": "Rennwoche: Material checken, kohlenhydratreich essen, viel schlafen.",
}


def _nutrition_note(workout: dict, settings: dict) -> str:
    """Verpflegung üben – nur vor langen Rennen und mit der Menge, die auch der Reiter Verpflegung nennt."""
    if workout["sport"] == "swim" or not race_rules.is_long(settings.get("race_type"), settings):
        return ""
    c = nutrition.plan(workout, settings)["phases"]["during"]["carbs"]
    amount = f"{c['low']}–{c['high']}" if c["low"] != c["high"] else f"{c['high']}"
    return (f"\n\nVerpflegung wie im Rennen üben: {amount} g Kohlenhydrate pro Stunde, Getränke und Gels aus dem "
            "Wettkampf testen.") if c["high"] else ""


def slots_for(settings: dict, day: date) -> list[dict]:
    return list(settings["week_pattern"].get(WEEKDAYS[day.weekday()], []))


def has_sport(settings: dict, sport: str) -> bool:
    """Kommt die Sportart im Wochenmuster vor?"""
    return any(slot["sport"] == sport for slots in (settings.get("week_pattern") or {}).values() for slot in slots)


def _open_slots(slots: list[dict], taken_sports: list[str]) -> list[dict]:
    """Einheiten, die noch nicht durch Geplantes oder Erledigtes belegt sind."""
    taken = list(taken_sports)
    out = []
    for slot in slots:
        if slot["sport"] in taken:
            taken.remove(slot["sport"])
        else:
            out.append(slot)
    return out


def _fixed_share(slots: list[dict], block: str, hours: float) -> float:
    """Anteil der vollen Dauer für Kraft und Dehnen. Ohne Ausdauer im Wochenmuster sind sie das Training selbst und
    füllen die Wochenstunden (die Vorlagen begrenzen nach oben)."""
    full = sum(_fixed_minutes(s, block) or 0 for s in slots)
    if full and hours and not any(s["sport"] in ENDURANCE for s in slots):
        return hours * 60 / full
    return min(1.0, hours / FULL_FIXED_HOURS) if hours else 1.0


def _strength_kind(settings: dict, day: date) -> str:
    """Schwere Krafttage im Wochenmuster: Kraft A und B im Wechsel, auch über die Woche hinaus; sonst Stabi."""
    heavy = [i for i, key in enumerate(WEEKDAYS) if {"type": "hard", "sport": "strength"} in
             [{"type": s["type"], "sport": s["sport"]} for s in settings["week_pattern"].get(key, [])]]
    if day.weekday() not in heavy:
        return "stabi"
    return ("kraft_a", "kraft_b")[((day.toordinal() - 1) // 7 * len(heavy) + heavy.index(day.weekday())) % 2]


def _fixed_minutes(slot: dict, block: str, share: float = 1.0) -> int | None:
    if slot["sport"] == "strength":
        return max(templates.limits("stabi", "strength")[0], round(STRENGTH_MINUTES[block] * share))
    if slot["sport"] == "mobility":
        return max(templates.limits("mobility", "mobility")[0], round(MOBILITY_MINUTES * share))
    return None


def _min_minutes(slot: dict) -> int:
    """Kürzeste sinnvolle Dauer der Vorlage, die diese Einheit bekäme."""
    return templates.limits(SLOT_TEMPLATE.get(slot["type"], "endurance"), slot["sport"])[0]


def _fit_pattern(slots: list[dict], minutes: float) -> set[int]:
    """Indizes der Ausdauereinheiten, die bei diesem Budget wegfallen, damit jede übrige ihre Mindestdauer bekommt –
    das Wochenmuster wird bei wenig Stunden kleiner, statt die Woche über das Soll zu füllen."""
    active = [i for i, s in enumerate(slots) if s["sport"] in ENDURANCE]
    dropped: set[int] = set()
    while len(active) > 1:
        per = minutes / sum(_weight(slots[i]) for i in active)
        if all(per * _weight(slots[i]) >= _min_minutes(slots[i]) for i in active):
            break
        hard = [i for i in active if slots[i]["type"] == "hard"]
        pool = hard if len(hard) > max(1, (len(active) - 1) // 3) else \
            [i for i in active if slots[i]["type"] in ("recovery", "easy")] or active
        victim = min(pool, key=lambda i: (DROP_RANK.get(slots[i]["type"], 1), _weight(slots[i]), -i))
        active.remove(victim)
        dropped.add(victim)
    return dropped


def _weight(slot: dict) -> float:
    return TYPE_WEIGHT.get(slot["type"], 1.0) * SPORT_WEIGHT.get(slot["sport"], 1.0)


def _downgrade(kind: str) -> str:
    return "recovery" if kind in ("endurance", "recovery", "openers") else "endurance"


def analyze(series: list[dict], activities: list[dict], wellness: dict, settings: dict, today: date,
            fb: dict | None = None, races: list[dict] | None = None, hard_ids: set[str] = frozenset()) -> dict:
    """Zustand, aktueller Block, Warnhinweise. `fb` = Ergebnis von feedback.evaluate(), `hard_ids` = harte Einheiten
    (volume.hard_ids)."""
    current = series[-1] if series else {"ctl": 0, "atl": 0, "tsb": 0}
    week_ago = series[-8] if len(series) >= 8 else (series[0] if series else current)
    ramp = round(current["ctl"] - week_ago["ctl"], 1)
    week = periodization.week_info(settings, today)
    race = periodization.race_date(settings)
    days_left = (race - today).days if race and race >= today else None
    warnings, hints = [], []

    if form_pct(current["tsb"], current["ctl"]) < RISK_FORM:
        warnings.append(f"Form sehr negativ (TSB {current['tsb']:.0f} bei Fitness {current['ctl']:.0f}). Erholung einplanen, "
                        "sonst droht Übertraining.")
    risk = periodization.ramp_risk(current["ctl"], ramp)
    if risk == "high":
        warnings.append(f"Fitness steigt sehr schnell (+{ramp} CTL/Woche bei CTL {current['ctl']:.0f}) – "
                        "hohes Risiko für Verletzung, Krankheit oder Überlastung.")
    elif risk == "medium":
        hints.append(f"Rampe +{ramp} CTL/Woche: mittleres Risiko bei CTL {current['ctl']:.0f}.")
    plan = periodization.ctl_plan(settings, today, current["ctl"])
    if plan and plan.get("risk") == "high":
        warnings.append(f"Ziel-CTL {plan['target']:.0f} braucht +{plan['ramp']} CTL/Woche – das ist zu steil. "
                        "Ziel senken oder mehr Zeit einplanen.")
    for r in races or []:
        days = (date.fromisoformat(r["date"]) - today).days
        if 0 <= days <= 14:
            hints.append(f"{r.get('priority', 'C')}-Wettkampf {r['name']} in {days} Tagen"
                         + (" – Mini-Taper 3 Tage vorher, danach Erholung." if r.get("priority") == "B" else
                            " – wird durchtrainiert, nur der Vortag ist locker."))
    last7 = series[-7:]
    if last7 and all(s["tss"] >= 20 for s in last7):
        warnings.append("Kein Ruhetag in den letzten 7 Tagen.")
    if wellness.get("readiness") is not None and wellness["readiness"] < 35:
        warnings.append(f"Garmin-Trainingsbereitschaft niedrig ({wellness['readiness']}). Heute eher locker.")
    if wellness.get("hrv_status") in POOR_HRV:
        warnings.append(f"HRV-Status {POOR_HRV[wellness['hrv_status']]}: Hinweis auf unvollständige Erholung.")

    recent = [a for a in activities if a["date"] >= (today - timedelta(days=28)).isoformat()
              and a["sport"] in ENDURANCE]
    # 80/20 nach Einheiten (Session-Goal), dazu die Zeit in Z4–5 (hart, wie überall) und Z3 (Zonen, sonst grob über die
    # Intensität) zur Info
    zone_lists = [zones.five(z) for a in recent if (z := (a.get("metrics") or {}).get("hr_zones"))]
    zone_time = [sum(z) for z in zone_lists]
    if sum(zone_time) > 3600 * 4:
        total_time = sum(zone_time)
        hard_time, mid_time = sum(z[3] + z[4] for z in zone_lists), sum(z[2] for z in zone_lists)
        basis = "Zonen"
    else:
        total_time = sum(a["duration"] or 0 for a in recent)
        hard_time, mid_time = sum(a["duration"] or 0 for a in recent if zones.activity_hard(a)), None
        basis = "geschätzt"
    if total_time > 3600 * 4:
        hard_count = sum(a.get("id") in hard_ids for a in recent)
        share = round(hard_count / len(recent) * 100)
        mid = f", {round(mid_time / total_time * 100)} % in Z3" if mid_time is not None else ""
        text = (f"{hard_count} von {len(recent)} Ausdauereinheiten hart ({share} %), nach Zeit "
                f"{round(hard_time / total_time * 100)} % in Z4–5{mid} (28 Tage, {basis})")
        if share > 35:  # 3 Intervalltage je Belastungswoche (mit Entlastung ~30 %) sind noch kein Alarm
            warnings.append(f"Viele harte Einheiten: {text}. Richtwert etwa 20 % der Einheiten.")
        else:
            hints.append(f"Intensität: {text}.")
    if not activities:
        hints.append("Noch keine Aktivitäten importiert – Empfehlungen basieren nur auf Planung.")
    if week["heat"]:
        hints.append(f"Hitzeakklimatisierung: {week['heat_sessions']} Hitzeeinheiten diese Woche "
                     "(locker, Indoor ohne Ventilator oder Sauna nach dem Training).")
    main = settings.get("main_sport") or "triathlon"
    if week["block"] == "peak":
        hints.append(PEAK_HINT.get(main, PEAK_HINT["triathlon"]))
    if week["race_week"]:
        hints.append(RACE_WEEK_HINT["triathlon" if main == "triathlon" else
                                    "long" if race_rules.is_long(settings.get("race_type"), settings) else "short"])

    return {
        "ctl": current["ctl"], "atl": current["atl"], "tsb": current["tsb"],
        "form": form_label(current["tsb"], current["ctl"]), "ramp": ramp,
        "week_tss": round(sum(s["tss"] for s in last7)),
        "week": week, "next_recovery": periodization.next_recovery_week(settings, today), "ctl_plan": plan,
        "timeline": periodization.timeline(settings, today),
        "days_to_goal": days_left, "goal_name": settings.get("goal_name", ""),
        "wellness": wellness, "warnings": warnings + (fb or {}).get("warnings", []),
        "hints": hints + (fb or {}).get("hints", []),
    }


OPENER_DAYS = 3        # so kurz vor dem Saisonziel nur noch Aktivierung oder Ruhe
NO_STRENGTH_DAYS = 10  # keine neuen Muskelreize so kurz vor dem Rennen


def _opener_minutes(sport: str) -> int:
    return 30 if sport == "ride" else 20


def _opener_time(settings: dict, week: date, race: date | None) -> int:
    """Minuten der Aktivierungen in dieser Woche: am Tag vor dem Saisonziel und OPENER_DAYS davor, je die erste Ausdauereinheit."""
    days = [race - timedelta(days=n) for n in (1, OPENER_DAYS)] if race else []
    first = (next((s["sport"] for s in slots_for(settings, d) if s["sport"] in ENDURANCE), "") for d in days if periodization.monday(d) == week)
    return sum(_opener_minutes(sport) for sport in first if sport)


def _takes_time(slot: dict, day: date, race: date | None) -> bool:
    """Bekommt diese Einheit des Wochenmusters Zeit aus dem Wochensoll? Nicht rund um das Saisonziel: Dort gibt es feste
    kurze Einheiten oder Ruhe. Sonst ginge das Soll der Rennwoche an die lange Einheit am Renntag und alle anderen fielen weg."""
    left = (race - day).days if race else None
    if left is None:
        return True
    race_week = periodization.monday(race) == periodization.monday(day)
    return not (0 <= left <= OPENER_DAYS or race_week and (left < 0 or slot["sport"] == "strength"))


def _week_budgets(settings: dict, today: date, last_day: date) -> dict:
    """Minuten pro Gewichtseinheit für jede Woche im Planungszeitraum.

    Die Soll-Stunden umfassen alles: erst gehen die festen Minuten für Stabi und Dehnen aus dem Wochenmuster ab,
    der Rest wird nach Gewicht auf alle Ausdauereinheiten des Wochenmusters verteilt. Jede Einheit bekommt so ihren fairen Anteil – verpasste Einheiten vom Wochenanfang
    werden bewusst nicht auf die restlichen Tage gepackt.
    """
    budgets = {}
    race = periodization.race_date(settings)
    week = periodization.monday(today)
    while week <= last_day:
        info = periodization.week_info(settings, week)
        slots = [(i, n, slot) for i in range(7) for n, slot in enumerate(slots_for(settings, week + timedelta(days=i)))]
        hours = info["target_hours"]
        share = _fixed_share([s for _, _, s in slots], info["block"], hours)
        usual = sum(_weight(s) for _, _, s in slots if s["sport"] in ENDURANCE)
        slots = [x for x in slots if _takes_time(x[2], week + timedelta(days=x[0]), race)]
        fixed = sum(_fixed_minutes(s, info["block"], share) or 0 for _, _, s in slots if s["sport"] not in ENDURANCE)
        endurance_minutes = max(hours * 60 - fixed - _opener_time(settings, week, race), 0)
        dropped = _fit_pattern([s for _, _, s in slots], endurance_minutes)
        weight = sum(_weight(s) for k, (_, _, s) in enumerate(slots) if s["sport"] in ENDURANCE and k not in dropped)
        per_weight = endurance_minutes / weight if weight else 0.0
        if info["race_week"] and usual:  # weniger Einheiten, aber keine länger als in einer normalen Woche
            per_weight = min(per_weight, info["week_hours"] * 60 / usual)
        budgets[week.isoformat()] = {"info": info, "fixed_share": share, "per_weight": per_weight,
                                     "dropped": {(slots[k][0], slots[k][1]) for k in dropped}}
        week += timedelta(weeks=1)
    return budgets


def plan_days(settings: dict, today: date, state: dict, workouts: list[dict], activities: list[dict],
              wellness: dict, horizon: int = 7, fb: dict | None = None,
              races: list[dict] | None = None) -> list[dict]:
    """Vorschläge für freie Einheiten ab heute (mehrere pro Tag möglich).

    `state` = {"ctl", "atl"} am Ende von gestern, optional "today_tss" (heute bereits trainiert).
    `workouts` = Workouts im Planungszeitraum (geplant und erledigt), weitere werden ignoriert.
    """
    ctl, atl = state["ctl"], state["atl"]
    last_day = today + timedelta(days=horizon - 1)
    race = periodization.race_date(settings)
    planned = [w for w in workouts if w.get("status") != "done" and w["date"] >= today.isoformat()]
    triathlon = (settings.get("main_sport") or "triathlon") == "triathlon"
    endurance = any(has_sport(settings, x) for x in ENDURANCE)  # sonst ist Dehnen selbst Training, kein Ruhetag
    rides = has_sport(settings, "ride")  # Laufpause: lockeres Rad nur für Leute, die auch Rad fahren

    taken_by_day: dict[str, list[str]] = {}
    for w in workouts:
        if w["date"] >= today.isoformat():
            taken_by_day.setdefault(w["date"], []).append(w.get("sport"))
    for a in activities:
        if a["date"] == today.isoformat():
            taken_by_day.setdefault(a["date"], []).append(a["sport"])
    budgets = _week_budgets(settings, today, last_day)

    # Harte Einheiten je Sport (erledigt oder geplant) – Abstand gilt in beide Richtungen
    hard_dates: dict[str, set[date]] = {}
    for a in activities:
        if zones.activity_hard(a):
            hard_dates.setdefault(a["sport"], set()).add(date.fromisoformat(a["date"]))
    hard_planned = {(w["date"], w.get("sport")) for w in planned if templates.is_hard_workout(w)}
    for d, sport in hard_planned:
        hard_dates.setdefault(sport, set()).add(date.fromisoformat(d))
    rotation: dict[str, int] = {}
    heat_used: dict[str, int] = {}
    is_hard = cache(lambda kind, sport: templates.is_hard(kind, sport, settings))

    suggestions = []
    for offset in range(horizon):
        day = today + timedelta(days=offset)
        iso = day.isoformat()
        tsb = ctl - atl
        form = form_pct(tsb, ctl)
        week = budgets[periodization.monday(day).isoformat()]
        info, block = week["info"], week["info"]["block"]
        days_left = (race - day).days if race else None
        day_tss = sum(estimate_tss(w) for w in planned if w["date"] == iso)
        if offset == 0:
            day_tss += state.get("today_tss", 0.0)
        base = {"date": iso, "weekday": WEEKDAY_DE[day.weekday()], "tsb": round(tsb, 1)}

        if days_left == 0:
            suggestions.append({**base, "kind": "race",
                                "reasons": [f"Wettkampf: {settings.get('goal_name') or 'Ziel'} – viel Erfolg!"]})
            ctl, atl = step_load(ctl, atl, day_tss)
            continue

        effect = race_rules.effect(day, races or [])  # B/C-Wettkampf: Renntag, Mini-Taper oder Erholung
        if effect and effect["type"] == "race":
            r = effect["race"]
            suggestions.append({**base, "kind": "race", "reasons": [f"{r.get('priority', 'C')}-Wettkampf: {r['name']}"]})
            ctl, atl = step_load(ctl, atl, day_tss)
            continue
        race_name = effect["race"]["name"] if effect else ""

        slots = slots_for(settings, day)
        after_race = days_left is not None and days_left < 0 and info["race_week"]
        if after_race:
            slots = [s for s in slots if s["sport"] == "mobility"]
        open_slots = _open_slots(slots, taken_by_day.get(iso, []))
        if after_race:
            suggestions.append({**base, "kind": "rest", "reasons": ["Nach dem Wettkampf: ausruhen"]})
        elif days_left == 2:
            suggestions.append({**base, "kind": "rest", "reasons": ["2 Tage vor dem Wettkampf: Ruhetag"]})
        elif not any(s["sport"] != "mobility" for s in slots) and not taken_by_day.get(iso) and (endurance or not slots):
            suggestions.append({**base, "kind": "rest", "reasons": ["Ruhetag laut Wochenmuster"]})

        hard_today = {sport for (d, sport) in hard_planned if d == iso}
        race_week_opener_done = False
        skip = [slots[n] for i, n in week["dropped"] if i == day.weekday()]  # wenig Stunden: kleineres Wochenmuster
        for slot in [s for s in open_slots if not any(s is x for x in skip)]:
            sport, slot_type = slot["sport"], slot["type"]
            reasons = []
            if effect and effect["type"] == "after" and sport == "run" and effect["days"] <= effect["no_run"]:
                if any(s["sport"] == "ride" for s in slots) or not rides:
                    continue  # Laufpause: Rad ist an dem Tag ohnehin geplant bzw. wird nie gefahren
                sport, slot_type = "ride", "recovery"
                reasons.append(f"Laufpause nach {race_name} (Tag {effect['days']}/{effect['no_run']}) – Rad statt Laufen")
            minutes = _fixed_minutes(slot, block, week["fixed_share"]) if sport == slot["sport"] else None

            if sport == "mobility":
                kind = "mobility"
            elif sport == "strength":
                if days_left is not None and 0 < days_left <= NO_STRENGTH_DAYS:
                    continue  # keine neuen Muskelreize kurz vor dem Rennen
                if effect and (effect["type"] == "before" or effect["days"] <= effect["rest"]):
                    continue  # rund um Wettkämpfe kein Stabi
                kind = _strength_kind(settings, day) if slot_type == "hard" else "stabi"
            else:
                minutes = week["per_weight"] * _weight(slot)
                if slot_type == "hard":
                    options = HARD_ROTATION[block]
                    counter = rotation.get(sport, day.isocalendar().week)
                    kind = options[counter % len(options)]
                    rotation[sport] = counter + 1
                elif slot_type == "long":
                    kind = "race_pace" if block == "peak" and day.isocalendar().week % 2 == 0 else "long"
                else:
                    kind = "recovery" if slot_type == "recovery" else "endurance"
                easy = "long" if slot_type == "long" else "endurance"  # Ersatz, wenn die Intensität raus muss

                # --- Regeln -----------------------------------------------------------
                if days_left is not None and 0 < days_left <= OPENER_DAYS:
                    if days_left == 2 or race_week_opener_done:
                        continue
                    kind, minutes = "openers", _opener_minutes(sport)
                    race_week_opener_done = True
                    reasons.append("Kurz vor dem Wettkampf: aktivieren statt ermüden")
                if block == "transition":
                    kind = "recovery" if kind == "recovery" else "endurance"
                    reasons.append("Regeneration nach dem Wettkampf: nur locker")
                if is_hard(kind, sport) and info["recovery"]:
                    kind = easy
                    reasons.append("Entlastungswoche: Intensität raus")
                if not settings.get("own_spacing_rules"):  # sonst regelt der Nutzer die Abstände selbst
                    gap = min((abs((day - d).days) for d in hard_dates.get(sport, ())), default=99)
                    if is_hard(kind, sport) and gap < 2:
                        reasons.append(f"Harte {SPORT_DE[sport]}-Einheit am Vortag oder Folgetag")
                        kind = easy
                    if is_hard(kind, sport) and sport != "swim" and hard_today - {"swim"}:
                        reasons.append("Heute schon eine harte Einheit")
                        kind = easy
                if is_hard(kind, sport) and form < NO_INTENSITY_FORM:
                    reasons.append(f"Hohe Ermüdung (TSB {tsb:.0f}) – Intensität raus")
                    kind = easy
                if form < ONLY_RECOVERY_FORM:
                    reasons.append(f"Sehr hohe Ermüdung (TSB {tsb:.0f}) – nur Regeneration")
                    kind, minutes = "recovery", min(minutes, 40)
                if offset == 0 and ((wellness.get("readiness") is not None and wellness["readiness"] < 35)
                                    or wellness.get("hrv_status") in POOR_HRV):
                    reasons.append("Garmin meldet niedrige Bereitschaft / HRV")
                    kind, minutes = _downgrade(kind), minutes * 0.7
                if fb and fb["easy_until"] and iso <= fb["easy_until"] and is_hard(kind, sport):
                    reasons.append(fb["reason"])
                    kind = easy
                if fb and fb["reduce_until"] and iso <= fb["reduce_until"]:
                    minutes *= 0.8
                if effect and effect["type"] == "before":
                    prio, days, taper = effect["race"].get("priority", "C"), effect["days"], effect["taper"]
                    if prio == "B" and days == 1:  # Vortag: nur kurz aktivieren
                        if race_week_opener_done:
                            continue
                        kind, minutes = "openers", _opener_minutes(sport)
                        race_week_opener_done = True
                    else:
                        if is_hard(kind, sport) and (prio == "C" or days <= 3):
                            kind = _downgrade(kind)  # bei langem Taper bleibt früh noch etwas Intensität
                        if prio == "B":  # Umfang sinkt Richtung Renntag: 90 % → 60 %
                            minutes *= 0.6 + 0.3 * (days - 1) / max(1, taper - 1)
                    reasons.append(f"{prio}-Wettkampf {race_name} in {days} Tag(en)"
                                   + (": Mini-Taper" if prio == "B" else ": locker bleiben"))
                if effect and effect["type"] == "after" and effect["days"] <= effect["recovery"]:
                    days, rest, recovery = effect["days"], effect["rest"], effect["recovery"]
                    if days <= rest:
                        kind, minutes = "recovery", min(minutes, 40)
                    else:  # keine Intensität, Umfang steigt von 70 % auf 90 %
                        kind = "endurance" if is_hard(kind, sport) or kind == "race_pace" else kind
                        minutes *= 0.7 + 0.2 * (days - rest) / max(1, recovery - rest)
                    reasons.append(f"Erholung nach {race_name} (Tag {days}/{recovery})")

            workout = templates.build(kind, sport, round(minutes or 0), settings)
            heat = False
            if (info["heat"] and sport in ("ride", "run") and kind in ("endurance", "recovery")
                    and heat_used.get(info["week_start"], 0) < info["heat_sessions"]):
                heat_used[info["week_start"]] = heat_used.get(info["week_start"], 0) + 1
                heat = True
                workout["name"] += " (Hitze)"
                workout["description"] += HEAT_NOTE
                reasons.append(f"Hitzetraining {heat_used[info['week_start']]}/{info['heat_sessions']} "
                               f"({info['weeks_to_race']} Wochen vor dem Rennen)")
            if kind in ("long", "race_pace") and block in ("build2", "peak"):
                workout["description"] += _nutrition_note({**workout, "date": iso}, settings)
            if not reasons:
                week_label = "Entlastungswoche" if info["recovery"] else (
                    f"Belastungswoche {info['cycle_week']}/{info['cycle_len'] - 1}" if info["cycle_week"] else "")
                reasons.append(" · ".join(x for x in (info["block_name"], week_label,
                                                      f"{SPORT_DE[sport]} {TYPE_DE.get(slot_type, '')}") if x))
            if is_hard(kind, sport):
                hard_today.add(sport)
                hard_dates.setdefault(sport, set()).add(day)
            tss = estimate_tss(workout)
            day_tss += tss
            suggestions.append({**base, "kind": kind, "sport": sport, "heat": heat,
                                "workout": {**workout, "date": iso}, "tss": tss, "reasons": reasons})

            # Koppellauf nach langer Radeinheit, wenn an dem Tag kein Lauf vorgesehen ist
            if (triathlon and sport == "ride" and kind in ("long", "race_pace") and block in BRICK_MINUTES
                    and not any(s["sport"] == "run" for s in slots) and "run" not in taken_by_day.get(iso, [])):
                brick = {**templates.build("brick", "run", BRICK_MINUTES[block], settings), "date": iso}
                brick_tss = estimate_tss(brick)
                day_tss += brick_tss
                suggestions.append({**base, "kind": "brick", "sport": "run", "heat": False, "workout": brick,
                                    "tss": brick_tss, "reasons": ["Koppeltraining: direkt nach dem Rad laufen"]})

        ctl, atl = step_load(ctl, atl, day_tss)
    return suggestions
