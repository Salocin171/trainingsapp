"""Analyse-Seite: Übersicht, Leistung, Intensität, Bestwerte und Körper zu einem gemeinsamen Filter aus Zeitraum,
Auflösung und Sportarten. Reine Funktionen ohne Datenbank – die Daten stellt services.insights_data zusammen.

- Zeitraum: „letzte 3 Monate“ endet heute und beginnt am Tag nach demselben Datum vor 3 Monaten; dazu ganze Monate oder
  einzelne Tage, höchstens 2 Jahre. Vorperiode = gleich viele Tage direkt davor, Vorjahre = dieselben Kalendertage.
- Durchschnitt je Woche/Monat/Quartal: Summe ÷ (Tage ÷ Länge der Einheit) – angebrochene Wochen zählen anteilig.
- Konstanz: aktiver Tag = mindestens eine Einheit; Serie = aufeinanderfolgende Kalenderwochen mit mindestens einer
  Einheit; Pause = Tage ohne Einheit am Stück. Vor der allerersten Einheit zählt nichts als Pause.
- Schwelle: jede gleichmäßige Einheit ergibt über das Zonenmodell (zones.signal_for_hr) die Schwelle, zu der Tempo bzw.
  Watt und Puls zusammenpassen. Je näher der Puls an der Laktatschwelle lag, desto sicherer ist dieser Wert und desto
  mehr zählt er; ältere Einheiten verlieren alle 3 Wochen die Hälfte ihres Gewichts.
- Prognose: Laufzeiten nach Daniels (zones.vdot) aus der geschätzten Schwelle.
- Intensität: locker/mittel/hart nach Puls, Watt oder Tempo mit den Grenzen aus zones.ZONE_MODEL. Polarisiert nach dem
  Polarisierungs-Index von Treff et al. 2019 (log10(locker ÷ mittel · hart · 100) > 2).
- Bestwerte: echte Teilstrecken aus dem Verlauf (zones.stream_stats), auf Wunsch erst nach einer Vorbelastung in kJ.
"""
from bisect import bisect_left
from calendar import monthrange
from datetime import date, timedelta
from math import log10, sqrt

from . import reports, zones
from .periodization import monday
from .templates import ENDURANCE_SPORTS
from .volume import intensity_from_zones
from .workouts import SPORTS

# --- Zeitraum -------------------------------------------------------------------------------------------------------

PERIODS = {"1w": "Letzte Woche", "4w": "Letzte 4 Wochen", "3m": "Letzte 3 Monate", "6m": "Letzte 6 Monate",
           "year": "Dieses Jahr", "12m": "Letzte 12 Monate"}
UNIT_DAYS = {"day": 1, "week": 7, "month": 365.25 / 12, "quarter": 365.25 / 4}
MAX_DAYS = 731     # höchstens 2 Jahre auf einmal
MAX_DAY_UNIT = 100  # Tagesbalken nur bis gut 3 Monate – darüber wären sie dünner als ein Strich
METRICS = ("seconds", "meters", "tss")


def _months_back(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


def window(period: str, first: str, last: str, today: date) -> tuple[date, date]:
    """Zeitraum → (erster, letzter Tag). period: Schlüssel aus PERIODS oder leer; dann first/last als Tag (JJJJ-MM-TT) oder
    ganzer Monat (JJJJ-MM). Endet nie nach heute."""
    if period:
        if period not in PERIODS:
            raise ValueError(f"Unbekannter Zeitraum: {period}")
        if period == "year":
            return today.replace(month=1, day=1), today
        count = int(period[:-1])
        before = today - timedelta(weeks=count) if period.endswith("w") else _months_back(today, count)
        return before + timedelta(days=1), today
    start = date.fromisoformat(first if len(first) == 10 else f"{first}-01")
    end = date.fromisoformat(last if len(last) == 10 else f"{last}-01")
    if len(last) != 10:
        end = end.replace(day=monthrange(end.year, end.month)[1])
    end = min(end, today)
    if start > end:
        raise ValueError("Der Zeitraum endet, bevor er beginnt.")
    if (end - start).days >= MAX_DAYS:
        raise ValueError("Höchstens 2 Jahre auf einmal.")
    return start, end


def units(start: date, end: date) -> list[str]:
    """Auflösungen, die zu dieser Länge passen."""
    return [u for u in UNIT_DAYS if u != "day" or (end - start).days < MAX_DAY_UNIT]


def previous(start: date, end: date) -> tuple[date, date]:
    """Gleich viele Tage direkt davor."""
    return start - timedelta(days=(end - start).days + 1), start - timedelta(days=1)


def buckets(start: date, end: date, unit: str) -> list[tuple[date, date, str]]:
    """Abschnitte des Zeitraums → [(erster, letzter Tag, Beschriftung)], am Rand auf den Zeitraum gekürzt."""
    out, first = [], reports.period_start(start, unit)
    while first <= end:
        following = reports.next_start(first, unit)
        out.append((max(first, start), min(following - timedelta(days=1), end), reports.period_label(first, unit)))
        first = following
    return out


def _by_day(items: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for it in items:
        out.setdefault(it["date"], []).append(it)
    return out


def _between(by_day: dict, first: date, last: date) -> list[dict]:
    return [it for i in range((last - first).days + 1) for it in by_day.get((first + timedelta(days=i)).isoformat(), ())]


# --- Dauer ----------------------------------------------------------------------------------------------------------

def _running(by_day: dict, days: list[date]) -> dict[str, list[int]]:
    """Ab days[0] aufsummiert, ein Wert je Tag in days."""
    out, total, day = {m: [] for m in METRICS}, dict.fromkeys(METRICS, 0.0), days[0]
    for target in days:
        for it in _between(by_day, day, target):
            for m in METRICS:
                total[m] += it[m]
        day = target + timedelta(days=1)
        for m in METRICS:
            out[m].append(round(total[m]))
    return out


def duration(items: list[dict], start: date, end: date, unit: str) -> dict:
    """Umfang je Abschnitt und Sportart, Summen, Vorperiode und aufsummierte Verläufe (auch der beiden Vorjahre).

    → {"buckets": [{start, end, label, sports, total, previous}], "sports", "total", "previous", "units" (so viele
    Wochen/Monate … umfasst der Zeitraum), "running": [{key: current|previous|1|2, start, end, seconds, meters, tss}]}"""
    by_day = _by_day(items)
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    shift = timedelta(days=len(days))
    rows = [{"start": a.isoformat(), "end": b.isoformat(), "label": label, **reports.sums(_between(by_day, a, b)),
             "previous": reports.sums(_between(by_day, a - shift, b - shift))["total"]}
            for a, b, label in buckets(start, end, unit)]
    lines = {"current": days, "previous": [d - shift for d in days],
             **{str(n): [reports.same_day(d.year - n, d) for d in days] for n in (1, 2)}}
    return {
        "buckets": rows, **reports.sums(_between(by_day, start, end)), "units": round(len(days) / UNIT_DAYS[unit], 3),
        "previous": reports.sums(_between(by_day, start - shift, end - shift))["total"],
        "running": [{"key": key, "start": line[0].isoformat(), "end": line[-1].isoformat(), **_running(by_day, line)}
                    for key, line in lines.items() if key == "current" or _between(by_day, line[0], line[-1])],
    }


# --- Konstanz -------------------------------------------------------------------------------------------------------

def regularity(active: list[date], first: date, last: date) -> dict:
    """Wie regelmäßig zwischen first und last trainiert wurde. active: alle Tage mit Einheit, aufsteigend."""
    first = max(first, active[0]) if active and active[0] <= last else first
    days = (last - first).days + 1
    inside = [d for d in active if first <= d <= last]
    edges = [first - timedelta(days=1), *inside, last + timedelta(days=1)]
    streak = best = 0
    before = None
    for week in sorted({monday(d) for d in inside}):
        streak = streak + 1 if before and week - before == timedelta(weeks=1) else 1
        best, before = max(best, streak), week
    return {"from": first.isoformat(), "days": days, "active": len(inside), "per_week": round(len(inside) / days * 7, 1),
            "longest_pause": max((b - a).days - 1 for a, b in zip(edges, edges[1:])) if active else 0,
            "longest_streak": best}


def consistency(items: list[dict], start: date, end: date, year: int, today: date) -> dict:
    """Trainingstage eines Jahres (Heatmap) mit Kennzahlen für das Jahr und den Zeitraum."""
    active = sorted({date.fromisoformat(it["date"]) for it in items})
    days: dict[str, dict] = {}
    chosen = [it for it in items if it["date"][:4] == str(year)]
    for it in chosen:
        entry = days.setdefault(it["date"], {})
        entry[it["sport"]] = entry.get(it["sport"], 0) + int(it["seconds"])
    last = min(date(year, 12, 31), today)
    return {"year": year, "years": sorted({d.year for d in active} | {today.year}, reverse=True), "days": days,
            "sessions": len(chosen), "seconds": int(sum(it["seconds"] for it in chosen)),
            "of_year": regularity(active, date(year, 1, 1), last), "of_period": regularity(active, start, end)}


# --- Intensität -----------------------------------------------------------------------------------------------------

LEVELS = ("easy", "moderate", "hard")
DISTRIBUTIONS = {
    "polarized": ("Polarisiert", "Viel locker, wenig im mittleren Bereich und dazu klar harte Belastungen."),
    "pyramidal": ("Pyramidal", "Der größte Teil ist locker, mittel und hart teilen sich den Rest."),
    "base": ("Grundlagenbetont", "Fast alles locker – typisch für Grundlagen- und Entlastungsphasen."),
    "threshold": ("Schwellenlastig", "Viel Zeit im mittleren Bereich: anstrengend, aber selten richtig hart."),
    "high": ("Hochintensiv", "Der größte Teil war hart. Das kostet auf Dauer viel Erholung."),
}
BASE_SHARE = 0.9        # eigene Grenzen: ab 90 % locker „grundlagenbetont“, ab 35 % mittel „schwellenlastig“
THRESHOLD_SHARE = 0.35


def distribution(easy: float, moderate: float, hard: float) -> str | None:
    """Art der Verteilung (Schlüssel aus DISTRIBUTIONS)."""
    total = easy + moderate + hard
    if not total:
        return None
    e, m, h = easy / total, moderate / total, hard / total
    if h > e and h > m:
        return "high"
    if m > e or m >= THRESHOLD_SHARE:
        return "threshold"
    if e >= BASE_SHARE:
        return "base"
    return "polarized" if h > m and log10(e / max(m, 0.01) * h * 100) > 2 else "pyramidal"


def _split(a: dict) -> dict[str, tuple[dict, list]]:
    """Einheit → {"hr"|"power"|"pace": (Sekunden locker/mittel/hart, Sekunden je Zone 1–5)}. Schwimmen zählt nach Tempo."""
    m, out = a.get("metrics") or {}, {}
    by_signal = "power" if a["sport"] == "ride" else "pace"
    if m.get("hr_zones") and sum(m["hr_zones"]):
        key = "pace" if m.get("zones_source") == "pace" else "hr"
        out[key] = intensity_from_zones(m["hr_zones"]), zones.five(m["hr_zones"])
    if m.get("signal_levels") and sum(m["signal_levels"].values()):
        out[by_signal] = m["signal_levels"], m.get("signal_zones") or [0] * 5
    return out


def intensity(activities: list[dict], start: date, end: date, unit: str, hard_ids: set[str] = frozenset()) -> dict:
    """Verteilung der Trainingszeit auf locker/mittel/hart (nur Ausdauersportarten) je Messgröße.

    → {"hr"|"power"|"pace": {"buckets": [{start, end, label, easy, moderate, hard}], "total", "type", "zones", "sports":
       {Sportart: {easy, moderate, hard, type}}, "sessions"}, "sessions", "hard", "checked", "mismatch"}"""
    first, last = start.isoformat(), end.isoformat()
    chosen = [a for a in activities if a["sport"] in ENDURANCE_SPORTS and first <= a["date"] <= last]
    spans = buckets(start, end, unit)
    ends = [b.isoformat() for _, b, _ in spans]
    out: dict = {}
    for a in chosen:
        for basis, (levels, zone_seconds) in _split(a).items():
            entry = out.setdefault(basis, {"buckets": [dict.fromkeys(LEVELS, 0) for _ in spans], "total": dict.fromkeys(LEVELS, 0),
                                           "zones": [0] * 5, "sports": {}, "sessions": 0})
            i = bisect_left(ends, a["date"])
            entry["sessions"] += 1
            entry["zones"] = [x + y for x, y in zip(entry["zones"], zone_seconds)]
            for target in (entry["buckets"][i], entry["total"], entry["sports"].setdefault(a["sport"], dict.fromkeys(LEVELS, 0))):
                for level in LEVELS:
                    target[level] += levels[level]
    for entry in out.values():
        entry["buckets"] = [{"start": a.isoformat(), "end": b.isoformat(), "label": label, **row}
                            for (a, b, label), row in zip(spans, entry["buckets"])]
        entry["type"] = distribution(**entry["total"])
        entry["sports"] = {s: {**entry["sports"][s], "type": distribution(**entry["sports"][s])}
                           for s in SPORTS if s in entry["sports"]}
    checks = [c for a in chosen if (c := (a.get("metrics") or {}).get("zone_check"))]
    return {**out, "sessions": len(chosen), "hard": sum(a["id"] in hard_ids for a in chosen),
            "checked": len(checks), "mismatch": sum(not c["fits"] for c in checks)}


# --- Leistung: Schwelle, Prognose, Puls je Tempo ----------------------------------------------------------------------

# Eigene Festlegungen, an echten Trainingsdaten geprüft: Die Unsicherheit einer Einheit wächst mit dem Abstand ihres
# Pulses zur LTHR (Grundwert 2 %, je Prozentpunkt Abstand 0,45 % mehr); 3 Einheiten in 9 Wochen sind das Minimum.
SESSION_SIGMA, SIGMA_PER_PCT = 2.0, 0.45
HALF_LIFE, LOOKBACK, MIN_SESSIONS = 21, 63, 3
MIN_MINUTES = 5            # gleichmäßige Minuten je Einheit
MAX_MINUTE = 75            # danach steigt der Puls auch bei gleichem Tempo (Drift)
CONFOUNDED_WEIGHT = 0.25   # Hitze, Rolle ohne Fahrtwind, Koppellauf: Puls höher als sonst
BAND = 1.28                # ± Standardfehler ≈ 80 % Wahrscheinlichkeit
PACE_METERS = {"run": 1000, "row": 500}  # Ausgabe als Sekunden je Strecke; Rad in Watt


def _sigma(hr_pct: float) -> float:
    return SESSION_SIGMA + SIGMA_PER_PCT * abs(100 - hr_pct)


def _shown(sport: str, value: float) -> float:
    """m/s → Sekunden je km bzw. 500 m; Watt bleiben Watt."""
    return round(PACE_METERS[sport] / value) if sport in PACE_METERS else round(value)


def threshold_sessions(activities: list[dict], stats: dict, sport: str, s: dict) -> list[dict]:
    """Je Einheit die Schwelle, zu der ihr Tempo (Watt) und ihr Puls passen → [{day, value, sigma, hr_pct, weight}]."""
    lthr = zones.resolve(s).get(zones.LTHR_KEY[sport])
    if not lthr:
        return []
    out = []
    for a in activities:
        minutes = (stats.get(f"stream:{a['id']}") or {}).get("minutes")
        if a["sport"] != sport or not minutes:
            continue
        rows = [(v, 100 * hr / lthr) for v, hr in zones.steady_minutes(minutes[:MAX_MINUTE])]
        rows = [(v, pct) for v, pct in rows if pct >= zones.ZONE_MODEL[sport]["hr"][0]]  # unter Zone 2 trägt das Modell nicht
        if len(rows) < MIN_MINUTES:
            continue
        total = value = 0.0
        for v, pct in rows:
            share = zones.signal_for_hr(sport, pct) / 100
            weight = 1 / _sigma(pct) ** 2
            total += weight
            value += weight * v / (share ** (1 / 3) if sport == "row" else share)  # Rudern: Modell rechnet in Leistung ~ v³
        hr_pct = sum(pct for _, pct in rows) / len(rows)
        confounded = ((a.get("metrics") or {}).get("zone_check") or {}).get("confounded")
        out.append({"day": date.fromisoformat(a["date"]), "value": value / total, "sigma": _sigma(hr_pct), "hr_pct": hr_pct,
                    "weight": CONFOUNDED_WEIGHT if confounded else 1.0})
    return sorted(out, key=lambda p: p["day"])


def threshold_on(sessions: list[dict], day: date) -> tuple[float, float] | None:
    """Geschätzte Schwelle an einem Tag → (Wert, Unsicherheit in %) | None, wenn zu wenig vergleichbare Einheiten da sind."""
    near = [(p["value"], p["weight"] * 0.5 ** (age / HALF_LIFE) / p["sigma"] ** 2) for p in sessions
            if 0 <= (age := (day - p["day"]).days) <= LOOKBACK]
    if len(near) < MIN_SESSIONS:
        return None
    total = sum(w for _, w in near)
    mean = sum(v * w for v, w in near) / total
    spread = sum(w * (100 * (v / mean - 1)) ** 2 for v, w in near) / (len(near) - 1)  # > 1: streut mehr als angenommen
    return mean, BAND * sqrt(max(1.0, spread) / total)


def _tips(sport: str, sessions: list[dict], now: tuple | None, s: dict, end: date) -> list[dict]:
    """Was die Schätzung genauer macht und ob die eingestellte Schwelle noch passt."""
    key, tips = zones.THRESHOLD_OF[sport], []
    setting, lthr_key = s.get(key), zones.LTHR_KEY[sport]
    if now and setting:
        value, band = now
        low, high = sorted(_shown(sport, value * (1 + k * band / 100)) for k in (-1, 1))
        if not low <= setting <= high:
            tips.append({"title": "Eingestellte Schwelle prüfen",
                         "text": f"Eingestellt ist {zones.fmt_threshold(key, setting)}, dein Training der letzten Wochen spricht für "
                                 f"{zones.fmt_threshold(key, low)} bis {zones.fmt_threshold(key, high)}. Ein Test klärt, was stimmt."})
    recent = [p for p in sessions if 0 <= (end - p["day"]).days <= 42]
    if not any(p["hr_pct"] >= 92 for p in recent):
        example = {"ride": "2 × 20 min an der Schwelle", "run": "20 bis 30 min zügig am Stück",
                   "row": "2 × 15 min an der Schwelle"}[sport]
        tips.append({"title": "Eine Einheit nahe der Schwelle",
                     "text": f"In den letzten 6 Wochen lag keine gleichmäßige Belastung nahe am Schwellenpuls. {example} würden "
                             "die Bandbreite deutlich enger machen."})
    if (s.get("threshold_meta", {}).get(lthr_key) or {}).get("source", "standard") in zones.UNCONFIRMED:
        tips.append({"title": "Schwellenpuls messen",
                     "text": f"{zones.THRESHOLD_LABELS[lthr_key]} ist nicht gemessen. Die ganze Schätzung hängt daran: 30 min so schnell "
                             "wie möglich, der Schnitt der letzten 20 min ist dein Schwellenpuls."})
    return tips


def predictions(pace: float) -> list[dict]:
    """Wettkampfzeiten aus dem Schwellentempo (Sekunden je km) nach Daniels."""
    level = zones.vdot(zones.THRESHOLD_MINUTES * 60 / pace * 1000, zones.THRESHOLD_MINUTES * 60)
    out = []
    for key, meters in zones.RACES.items():
        seconds = zones.predict_seconds(level, meters)
        out.append({"key": key, "label": zones.RACE_LABEL[key], "seconds": round(seconds), "pace": round(seconds / meters * 1000)})
    return out


def threshold(activities: list[dict], stats: dict, sport: str, s: dict, start: date, end: date) -> dict | None:
    """Verlauf der geschätzten Schwelle mit Bandbreite, dazu die eingestellte, Tipps und beim Laufen die Prognose."""
    sessions = threshold_sessions(activities, stats, sport, s)
    step = max(1, (end - start).days // 90)
    points = []
    for i in range((end - start).days, -1, -step):  # rückwärts, damit der letzte Tag immer dabei ist
        day = start + timedelta(days=i)
        if estimate := threshold_on(sessions, day):
            value, band = estimate
            slow, fast = value * (1 - band / 100), value * (1 + band / 100)
            points.append({"date": day.isoformat(), "value": _shown(sport, value), "slow": _shown(sport, slow),
                           "fast": _shown(sport, fast)})
    if not points:
        return None
    points.reverse()
    key = zones.THRESHOLD_OF[sport]
    now = threshold_on(sessions, end)
    return {"points": points, "setting": s.get(key), "key": key, "tips": _tips(sport, sessions, now, s, end),
            "sessions": sum(start <= p["day"] <= end for p in sessions),
            **({"predictions": predictions(points[-1]["value"])} if sport == "run" else {})}


PULSE_STEP = {"run": 10, "row": 3, "ride": 20}  # Breite einer Klasse: s/km, s/500 m, Watt
PULSE_MIN_MINUTES = 5


def _pulse_curve(activities: list[dict], stats: dict, sport: str, start: date, end: date) -> list[dict]:
    """Ø Puls je Tempo- bzw. Wattklasse aus gleichmäßigen Minuten → [{x, hr, minutes}], leicht geglättet."""
    step, classes = PULSE_STEP[sport], {}
    first, last = start.isoformat(), end.isoformat()
    for a in activities:
        if a["sport"] != sport or not first <= a["date"] <= last:
            continue
        for value, hr in zones.steady_minutes((stats.get(f"stream:{a['id']}") or {}).get("minutes") or []):
            x = round((PACE_METERS[sport] / value if sport in PACE_METERS else value) / step) * step
            entry = classes.setdefault(x, [0, 0])
            entry[0] += hr
            entry[1] += 1
    kept = [(x, total / n, n) for x, (total, n) in sorted(classes.items()) if n >= PULSE_MIN_MINUTES]
    out = []
    for i, (x, _, n) in enumerate(kept):  # Nachbarklassen mitteln, damit einzelne Tage keine Zacken machen
        near = [p for p in kept[max(0, i - 1):i + 2] if abs(p[0] - x) <= step]
        out.append({"x": x, "hr": round(sum(h * m for _, h, m in near) / sum(m for *_, m in near), 1), "minutes": n})
    return out


def pulse_by_pace(activities: list[dict], stats: dict, sport: str, start: date, end: date) -> dict | None:
    """Puls je Tempo (Watt) im Zeitraum und in der Vorperiode. "delta": Ø Unterschied in bpm bei gleichem Tempo."""
    before = previous(start, end)
    now, then = (_pulse_curve(activities, stats, sport, *span) for span in ((start, end), before))
    if len(now) < 3:
        return None
    old = {p["x"]: p for p in then}
    shared = [(p["hr"] - old[p["x"]]["hr"], min(p["minutes"], old[p["x"]]["minutes"])) for p in now if p["x"] in old]
    weight = sum(n for _, n in shared)
    return {"current": now, "previous": then if len(then) >= 3 else [], "previous_start": before[0].isoformat(),
            "previous_end": before[1].isoformat(),
            "delta": round(sum(d * n for d, n in shared) / weight, 1) if weight >= 30 else None}


def performance(activities: list[dict], stats: dict, s: dict, start: date, end: date) -> dict:
    """{Sportart: {"threshold": …|None, "pulse": …|None}} für Sportarten mit Verlaufsdaten."""
    out = {}
    for sport in ("run", "ride", "row"):
        entry = {"threshold": threshold(activities, stats, sport, s, start, end),
                 "pulse": pulse_by_pace(activities, stats, sport, start, end)}
        if any(entry.values()):
            out[sport] = entry
    return out


# --- Bestwerte ------------------------------------------------------------------------------------------------------

def _entry(a: dict, **values) -> dict:
    return {"date": a["date"], "name": a.get("name") or "", "id": a["id"], **values}


def bests(activities: list[dict], stats: dict, first: str, last: str, preload: int = 0) -> dict:
    """Schnellste Zeiten über Standardstrecken und beste Leistung je Dauer zwischen first und last.

    Aus dem Verlauf bzw. den Schwimmrunden (echte Teilstrecke, "segment": True). Fehlen sie oder ist die Strecke etwas zu
    kurz gemessen, nur ohne Vorbelastung: ganze Einheiten mit ungefähr dieser Strecke (reports.whole_distance), dazu die
    Leistungskurve von Garmin."""
    k = zones.PRELOADS.index(preload)
    out = {}

    def whole(a: dict, meters: int, known: dict) -> int | None:
        # shortcut: Schwimmrunden zu kurz gemessener Freiwasser-Wettkämpfe zählen nicht, erst nötig, wenn jemand sie vermisst
        short = a["sport"] != "swim" and (a.get("distance") or 0) < meters
        return reports.whole_distance(a, meters) if short or not known else None

    for sport in ENDURANCE_SPORTS:
        mine = [a for a in activities if a["sport"] == sport and first <= a["date"] <= last]
        if not mine:
            continue
        streams = {a["id"]: (stats.get(f"stream:{a['id']}") or {}).get("bests") or {} for a in mine}
        distances = []
        for meters, label in zones.BEST_DISTANCES[sport]:
            found = [_entry(a, seconds=t[k], segment=True) for a in mine
                     if (t := (streams[a["id"]].get("d") or {}).get(str(meters))) and t[k]]
            if not preload:
                found += [_entry(a, seconds=seconds, segment=False) for a in mine
                          if (seconds := whole(a, meters, streams[a["id"]].get("d") or {}))]
            distances.append({"label": label, "meters": meters,
                              "best": min(found, key=lambda e: (e["seconds"], e["date"]), default=None)})
        out[sport] = {"distances": distances}
        if sport == "ride":
            power = []
            for seconds, label in zones.POWER_DURATIONS:
                found = [_entry(a, watts=w[k], segment=True) for a in mine
                         if (w := (streams[a["id"]].get("p") or {}).get(str(seconds))) and w[k]]
                if not preload:
                    found += [_entry(a, watts=round(w), segment=True) for a in mine
                              if (w := ((a.get("metrics") or {}).get("mmp") or {}).get(str(seconds)))]
                power.append({"label": label, "seconds": seconds,
                              "best": min(found, key=lambda e: (-e["watts"], e["date"]), default=None)})
            out[sport]["power"] = power
    return out


# --- Körper ---------------------------------------------------------------------------------------------------------

BODY = ("weight", "resting_hr", "hrv", "sleep", "readiness")  # kg, bpm, ms, Sekunden, Punkte (0–100)


def body(wellness: dict[str, dict], start: date, end: date, unit: str) -> dict:
    """Durchschnitt je Abschnitt → {Wert: {"average", "previous", "days", "points": [{start, end, label, value, days}]}}.
    Werte, die es nie gab, fehlen."""
    def mean(key: str, first: date, last: date) -> tuple[float | None, int]:
        values = [v for i in range((last - first).days + 1)
                  if (v := wellness.get((first + timedelta(days=i)).isoformat(), {}).get(key))]
        return (round(sum(values) / len(values), 1), len(values)) if values else (None, 0)

    out = {}
    for key in BODY:
        average, days = mean(key, start, end)
        if not days:
            continue
        points = []
        for a, b, label in buckets(start, end, unit):
            value, count = mean(key, a, b)
            points.append({"start": a.isoformat(), "end": b.isoformat(), "label": label, "value": value, "days": count})
        out[key] = {"average": average, "previous": mean(key, *previous(start, end))[0], "days": days, "points": points}
    return out
