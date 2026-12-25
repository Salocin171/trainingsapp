"""Belastungsmodell (Banister / Performance Management Chart).

CTL = Fitness (42-Tage-Durchschnitt der täglichen TSS)
ATL = Ermüdung (7-Tage-Durchschnitt)
TSB = Form = CTL − ATL des Vortags
"""
from datetime import date, timedelta

from .workouts import estimate_tss

CTL_DAYS = 42
ATL_DAYS = 7


def daily_tss(activities: list[dict], workouts: list[dict]) -> dict[str, float]:
    """TSS pro Tag aus importierten Aktivitäten plus von Hand als erledigt markierten Workouts, für die es am selben Tag
    keine Aktivität derselben Sportart gibt (wie volume.done_items). Ohne Ist-TSS zählt der geschätzte."""
    days: dict[str, float] = {}
    imported = {(a["date"], a.get("sport")) for a in activities}
    for a in activities:
        days[a["date"]] = days.get(a["date"], 0.0) + float(a.get("tss") or 0)
    for w in workouts:
        if w.get("status") == "done" and (w["date"], w.get("sport")) not in imported:
            tss = w.get("actual_tss")
            days[w["date"]] = days.get(w["date"], 0.0) + float(tss if tss is not None else estimate_tss(w))
    return days


def step_load(ctl: float, atl: float, tss: float) -> tuple[float, float]:
    return ctl + (tss - ctl) / CTL_DAYS, atl + (tss - atl) / ATL_DAYS


def compute_series(tss_by_day: dict[str, float], start: date, end: date) -> list[dict]:
    """Tagesreihe von start bis end. Vor `start` liegende Tage werden zum Einschwingen genutzt."""
    first = min([date.fromisoformat(d) for d in tss_by_day] + [start])
    ctl = atl = 0.0
    series = []
    day = first
    while day <= end:
        tsb = ctl - atl
        tss = tss_by_day.get(day.isoformat(), 0.0)
        ctl, atl = step_load(ctl, atl, tss)
        if day >= start:
            series.append({"date": day.isoformat(), "tss": round(tss, 1), "ctl": round(ctl, 1),
                           "atl": round(atl, 1), "tsb": round(tsb, 1)})
        day += timedelta(days=1)
    return series


# Form-Bereiche nach Joe Friel (TrainingPeaks), hier in % der Fitness (TSB ÷ CTL × 100): untere Grenze, Schlüssel,
# Kurzname, Beschreibung. Friels feste TSB-Werte passen nur um CTL 100: dieselbe Belastung im Verhältnis zur eigenen
# Fitness ergibt bei CTL 40 eine kleine, bei CTL 130 eine große Zahl. intervals.icu bietet dieselbe Umrechnung an (Forum
# „Form as a percentage of fitness“: −10 bis −30 % = optimal). Eine Studie zu den Prozentgrenzen gibt es nicht.
# Unter CTL 60 gelten die Grenzen von CTL 60 – eigene Festlegung: ein Anstieg von 3 CTL/Woche ist bis CTL 45 risikoarm
# (periodization.RAMP_RISK) und führt auf Dauer zu TSB −15 (−25 %); er soll keine Warnung auslösen.
# „Frisch“ reicht bis +40 % statt Friels +25: der wirksamste Taper (2 Wochen, 41–60 % weniger Umfang; Bosquet et al.
# 2007) führt mit den Zeitkonstanten oben rechnerisch zu +27 bis +42 % – am Renntag soll nicht „Fitness geht zurück“ stehen.
FORM_MIN_CTL = 60
FORM_ZONES = [
    (40, "transition", "Übergang", "Sehr frisch – Fitness geht zurück"),
    (5, "fresh", "Frisch", "Frisch – gut für Wettkämpfe"),
    (-10, "neutral", "Neutral", "Neutral"),
    (-30, "productive", "Produktiv", "Produktives Training"),
    (None, "risk", "Risiko", "Überlastungsrisiko"),
]


def form_pct(tsb: float, ctl: float) -> float:
    """Form in % der Fitness, bei wenig Fitness bezogen auf FORM_MIN_CTL."""
    return 100 * tsb / max(ctl, FORM_MIN_CTL)


def form_label(tsb: float, ctl: float) -> str:
    return next(text for low, _, _, text in FORM_ZONES if low is None or form_pct(tsb, ctl) > low)
