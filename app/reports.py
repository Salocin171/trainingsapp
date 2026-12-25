"""Langzeit-Auswertungen (Analyse): Fitness-Verlauf mit Prognose, Umfang je Zeitraum, Jahresvergleich, Bestleistungen.

Alles aus den Zusammenfassungen der Aktivitäten (Dauer, Strecke, TSS, Leistungskurve) – ohne Sekundendaten.

- Fitness-Verlauf (wie das Performance Management Chart von TrainingPeaks): CTL/ATL/TSB über die ganze Historie
  (load.compute_series), in die Zukunft fortgeschrieben mit dem geschätzten TSS der geplanten Workouts. Tage ohne
  Workout zählen als Ruhetag – die Prognose zeigt also, was der Plan bewirkt, nicht was die Vorschläge täten.
- Umfang: Zeit, Strecke, TSS und Anzahl je Sport pro Woche, Monat oder Jahr.
- Jahresvergleich: Zeit, Strecke und TSS dieses Jahr gegen das Vorjahr bis zum selben Tag.
- Bestleistungen: längste und weiteste Einheit, höchste TSS je Sport, schnellstes Ø-Tempo über Standardstrecken,
  beste Leistung je Dauer (Rad, aus der Leistungskurve), größte Woche, höchste Fitness.
"""
from calendar import monthrange
from datetime import date, timedelta

from . import periodization
from .load import FORM_MIN_CTL, FORM_ZONES, compute_series, form_label, form_pct
from .templates import ENDURANCE_SPORTS
from .workouts import estimate_tss, total_duration
from .zones import BEST_DISTANCES, POWER_DURATIONS

FORECAST_MAX_DAYS = 365   # so weit reicht die Prognose höchstens (geplante Workouts, Wettkämpfe)
RAMP_DAYS = 7             # Rampe = CTL heute − CTL vor 7 Tagen

MONTHS = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"]

# Schnellstes Ø-Tempo über Standardstrecken (zones.BEST_DISTANCES): Gezählt wird eine Einheit, deren Strecke höchstens
# DISTANCE_TOLERANCE darüber liegt (und höchstens 2 % darunter – GPS-Ungenauigkeit); die Zeit wird mit dem Ø-Tempo
# der ganzen Einheit auf die Standardstrecke umgerechnet. Echte Teilstrecken aus dem Verlauf: insights.bests.
DISTANCE_TOLERANCE = 0.10
DISTANCE_UNDER = 0.02
TOP_N = 3


def _distance(a: dict) -> float:
    return float(a.get("distance") or (a.get("metrics") or {}).get("distance") or 0)


def done_items(activities: list[dict], workouts: list[dict]) -> list[dict]:
    """Erledigte Einheiten als {date, sport, seconds, meters, tss}: importierte Aktivitäten plus von Hand als erledigt
    markierte Workouts, für die es am selben Tag keine Aktivität derselben Sportart gibt (wie volume.done_items)."""
    items = [{"date": a["date"], "sport": a.get("sport") or "other", "seconds": a.get("duration") or 0,
              "meters": _distance(a), "tss": float(a.get("tss") or 0)} for a in activities]
    imported = {(a["date"], a.get("sport")) for a in activities}
    for w in workouts:
        if w.get("status") == "done" and (w["date"], w.get("sport")) not in imported:
            tss = w.get("actual_tss")
            items.append({"date": w["date"], "sport": w.get("sport") or "other",
                          "seconds": total_duration(w.get("steps", [])), "meters": 0,
                          "tss": float(tss if tss is not None else estimate_tss(w))})
    return items


# --- Fitness-Verlauf mit Prognose ---------------------------------------------------------------------------------

def planned_tss(workouts: list[dict], today: date) -> dict[str, float]:
    """Geschätzter TSS je Tag aus noch nicht erledigten Workouts ab heute (erkannte Workouts vorher als done markieren,
    siehe compliance.mark_matched – sonst zählen sie doppelt)."""
    out: dict[str, float] = {}
    for w in workouts:
        if w.get("status") != "done" and w["date"] >= today.isoformat():
            out[w["date"]] = out.get(w["date"], 0.0) + estimate_tss(w)
    return out


def fitness_chart(tss: dict[str, float], planned: dict[str, float], races: list[dict], today: date,
                  season: dict[str, float] | None = None) -> dict:
    """CTL/ATL/TSB von der ersten Einheit bis zum letzten geplanten Workout bzw. Wettkampf (höchstens 1 Jahr voraus).

    tss: tatsächlicher TSS je Tag (load.daily_tss), planned: geschätzter TSS geplanter Workouts ab heute,
    races: [{name, date, priority}] (A/B/C), season: angenommener TSS je Tag nach dem letzten geplanten Workout (sonst
    Ruhetage). Punkte nach heute haben forecast=True."""
    today_iso = today.isoformat()
    limit = (today + timedelta(days=FORECAST_MAX_DAYS)).isoformat()
    days = dict(tss)
    planned = {d: v for d, v in planned.items() if today_iso <= d <= limit and v > 0}
    for d, v in planned.items():
        days[d] = days.get(d, 0.0) + v
    days.update({d: v for d, v in (season or {}).items() if d > max(planned, default=today_iso)})
    future_races = [r["date"] for r in races if today_iso < r["date"] <= limit]
    end = max([today_iso, *planned, *future_races])
    first = min([today_iso, *(d for d in tss if tss[d])]) if tss else today_iso
    series = compute_series(days, date.fromisoformat(first), date.fromisoformat(end))
    for p in series:
        p["forecast"] = p["date"] > today_iso
        p["planned"] = round(planned.get(p["date"], 0.0), 1)
    by_date = {p["date"]: p for p in series}

    current = by_date[today_iso]
    if planned.get(today_iso):  # Kacheln zeigen den echten Stand von heute (wie die Seitenleiste), ohne noch Geplantes
        current = {**compute_series(tss, today, today)[-1], "forecast": False, "planned": 0.0}
    week_ago = by_date.get((today - timedelta(days=RAMP_DAYS)).isoformat())
    ramp = round(current["ctl"] - week_ago["ctl"], 1) if week_ago else None
    past = [p for p in series if not p["forecast"]]
    peak = max(past, key=lambda p: p["ctl"]) if any(p["ctl"] for p in past) else None

    race_points = []
    for r in sorted(races, key=lambda r: r["date"]):
        p = by_date.get(r["date"])
        if p:
            race_points.append({"name": r.get("name") or "Wettkampf", "date": r["date"], "priority": r.get("priority", "A"),
                                "ctl": p["ctl"], "atl": p["atl"], "tsb": p["tsb"], "form": form_label(p["tsb"], p["ctl"]),
                                "forecast": p["forecast"]})
    return {
        "series": series, "today": today_iso, "first": first,
        "current": {**current, "form": form_label(current["tsb"], current["ctl"]),
                    "form_pct": round(form_pct(current["tsb"], current["ctl"]))},
        "ramp": ramp, "ramp_risk": periodization.ramp_risk(current["ctl"], ramp) if ramp is not None else None,
        "peak": {"date": peak["date"], "ctl": peak["ctl"]} if peak else None,
        "planned_until": max(planned) if planned else None,
        "planned_tss": round(sum(planned.values()), 1),
        "races": race_points,
        "zones": [{"min": low, "key": key, "short": short, "label": text} for low, key, short, text in FORM_ZONES],
        "zones_min_ctl": FORM_MIN_CTL,  # zones: Grenzen in % der CTL, mindestens dieser
    }


# --- Umfang je Woche, Monat, Jahr ------------------------------------------------------------------------------

def period_start(day: date, unit: str) -> date:
    if unit == "day":
        return day
    if unit == "week":
        return periodization.monday(day)
    if unit == "month":
        return day.replace(day=1)
    if unit == "quarter":
        return day.replace(month=day.month - (day.month - 1) % 3, day=1)
    return day.replace(month=1, day=1)


def next_start(start: date, unit: str) -> date:
    if unit in ("day", "week"):
        return start + timedelta(days=7 if unit == "week" else 1)
    if unit == "year":
        return start.replace(year=start.year + 1)
    for _ in range(3 if unit == "quarter" else 1):
        start += timedelta(days=monthrange(start.year, start.month)[1])
    return start


def period_label(start: date, unit: str) -> str:
    if unit == "day":
        return f"{start.day}.{start.month}."
    if unit == "week":
        return f"KW {start.isocalendar()[1]}"
    if unit == "month":
        return f"{MONTHS[start.month - 1]} {start:%y}"
    if unit == "quarter":
        return f"Q{(start.month + 2) // 3} {start:%y}"
    return str(start.year)


def _empty() -> dict:
    return {"seconds": 0, "meters": 0.0, "tss": 0.0, "count": 0}


def _add(entry: dict, it: dict) -> None:
    entry["seconds"] += it["seconds"]
    entry["meters"] += it["meters"]
    entry["tss"] += it["tss"]
    entry["count"] += 1


def _rounded(entry: dict) -> dict:
    return {"seconds": int(entry["seconds"]), "meters": round(entry["meters"]), "tss": round(entry["tss"]),
            "count": entry["count"]}


def sums(items: list[dict]) -> dict:
    """→ {"sports": {Sportart: {seconds, meters, tss, count}}, "total": {…}}"""
    sports: dict[str, dict] = {}
    total = _empty()
    for it in items:
        _add(sports.setdefault(it["sport"], _empty()), it)
        _add(total, it)
    return {"sports": {k: _rounded(v) for k, v in sports.items()}, "total": _rounded(total)}


def periods(items: list[dict], today: date, unit: str, count: int) -> list[dict]:
    """Die letzten `count` Wochen/Monate/Jahre bis einschließlich der laufenden, älteste zuerst.

    → [{start, end, label, current, sports: {sport: {seconds, meters, tss, count}}, total: {…}}]"""
    if unit not in ("week", "month", "year"):
        raise ValueError(f"Unbekannter Zeitraum: {unit}")
    starts = [period_start(today, unit)]
    while len(starts) < count:
        starts.insert(0, period_start(starts[0] - timedelta(days=1), unit))
    out = []
    for start in starts:
        end = next_start(start, unit) - timedelta(days=1)
        out.append({"start": start.isoformat(), "end": end.isoformat(), "label": period_label(start, unit),
                    "current": start <= today <= end,
                    **sums([it for it in items if start.isoformat() <= it["date"] <= end.isoformat()])})
    return out


# --- Jahresvergleich -----------------------------------------------------------------------------------------------

def same_day(year: int, day: date) -> date:
    """Derselbe Kalendertag in einem anderen Jahr (29.2. → 28.2.)."""
    return day.replace(year=year, day=min(day.day, monthrange(year, day.month)[1]))


def year_compare(items: list[dict], today: date) -> dict:
    """Dieses Jahr bis heute gegen das Vorjahr bis zum selben Kalendertag, gesamt ("all") und je Sport.

    → {years: [Vorjahr, Jahr], to_date: {key: {seconds|meters|tss: [Vorjahr, Jahr]}}}"""
    spans = [(f"{day.year}-01-01", day.isoformat()) for day in (same_day(today.year - 1, today), today)]
    totals = [sums([it for it in items if first <= it["date"] <= last]) for first, last in spans]
    keys = sorted({k for t in totals for k in t["sports"]})
    return {"years": [today.year - 1, today.year], "to_date": {
        key: {m: [(t["total"] if key == "all" else t["sports"].get(key, _empty()))[m] for t in totals]
              for m in ("seconds", "meters", "tss")} for key in ["all", *keys]}}


# --- Bestleistungen --------------------------------------------------------------------------------------------

def _ref(a: dict) -> dict:
    return {"date": a["date"], "name": a.get("name") or "", "id": a.get("id")}


def _top(candidates: list[dict], key: str) -> list[dict]:
    """Die TOP_N größten Werte, bei Gleichstand der frühere zuerst."""
    return sorted(candidates, key=lambda c: (-c[key], c["date"]))[:TOP_N]


def whole_distance(a: dict, meters: float) -> int | None:
    """Zeit über die Standardstrecke mit dem Ø-Tempo der ganzen Einheit – nur, wenn sie ungefähr so lang war."""
    dist, seconds = _distance(a), a.get("duration") or 0
    if seconds and meters * (1 - DISTANCE_UNDER) <= dist <= meters * (1 + DISTANCE_TOLERANCE):
        return round(seconds * meters / dist)
    return None


def records(activities: list[dict], items: list[dict], fitness: list[dict], since: str = "") -> dict:
    """Bestleistungen ab `since` (ISO-Datum, leer = alle Zeit).

    activities: importierte Aktivitäten, items: done_items (für Wochen), fitness: Tagesreihe mit ctl.
    → {sports: {sport: {longest, farthest, max_tss, best_distances: [{label, meters, entries}], power: [...]}},
       best_week: {...}, peak_ctl: {...}}. Jede Liste hat höchstens TOP_N Einträge, bester zuerst."""
    acts = [a for a in activities if a["date"] >= since]
    out: dict = {"sports": {}}
    for sport in ENDURANCE_SPORTS:
        mine = [a for a in acts if a.get("sport") == sport]
        if not mine:
            continue
        entry: dict = {
            "longest": _top([{**_ref(a), "seconds": a["duration"]} for a in mine if a.get("duration")], "seconds"),
            "farthest": _top([{**_ref(a), "meters": round(_distance(a))} for a in mine if _distance(a)], "meters"),
            "max_tss": _top([{**_ref(a), "tss": round(a["tss"])} for a in mine if a.get("tss")], "tss"),
            "best_distances": [],
        }
        for meters, label in BEST_DISTANCES.get(sport, []):
            fits = [{**_ref(a), "seconds": seconds, "meters_done": round(_distance(a)),
                     "race": str((a.get("metrics") or {}).get("event_type") or "").lower() == "race"}
                    for a in mine if (seconds := whole_distance(a, meters))]
            if fits:
                entry["best_distances"].append({"label": label, "meters": meters,
                                                "entries": sorted(fits, key=lambda f: (f["seconds"], f["date"]))[:TOP_N]})
        if sport == "ride":
            power = []
            for secs, label in POWER_DURATIONS:
                best = [{**_ref(a), "watts": round(w)} for a in mine
                        if (w := ((a.get("metrics") or {}).get("mmp") or {}).get(str(secs))
                            or ((a.get("metrics") or {}).get("mmp") or {}).get(secs))]
                if best:
                    power.append({"seconds": secs, "label": label, "entries": _top(best, "watts")})
            entry["power"] = power
        out["sports"][sport] = entry

    weeks: dict[str, dict] = {}
    for it in items:
        if it["date"] >= since:
            start = periodization.monday(date.fromisoformat(it["date"])).isoformat()
            _add(weeks.setdefault(start, _empty()), it)
    out["best_week"] = {
        "hours": _top([{"date": k, "name": "", "seconds": v["seconds"]} for k, v in weeks.items()], "seconds"),
        "tss": _top([{"date": k, "name": "", "tss": round(v["tss"])} for k, v in weeks.items()], "tss"),
    }
    peak = [p for p in fitness if p["date"] >= since and not p.get("forecast")]
    best = max(peak, key=lambda p: (p["ctl"], p["date"]), default=None)
    out["peak_ctl"] = {"date": best["date"], "ctl": best["ctl"]} if best and best["ctl"] else None
    return out
