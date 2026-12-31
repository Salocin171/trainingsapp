"""Analysen aus den importierten Aktivitäten (ohne Sekundendaten – Garmin-Zusammenfassungen reichen).

- Efficiency Factor (EF): Rad NP / Ø-Puls, Laufen steigungsbereinigtes Tempo (m/min) / Ø-Puls.
  Der rohe EF steigt mit der Intensität (Puls = Sockel + Steigung × Leistung), deshalb wird jede
  vergleichbare Einheit zusätzlich auf einen festen Referenzpuls umgerechnet:
      Leistung bei Referenzpuls = NP + (Referenzpuls − Ø-Puls) / Steigung
  Die Steigung (bpm pro W bzw. pro m/min) wird aus den eigenen Einheiten geschätzt. Der Trend
  nutzt diesen Wert („W bei 140 bpm“, „Tempo bei 145 bpm“), nicht den rohen EF.
- Nur gleichmäßige Grundlageneinheiten zählen. Regeln: siehe EF_* unten und _not_comparable().
- Lange Einheiten und Koppelläufe fallen nicht pauschal heraus, sondern werden geprüft (siehe ef_series):
  lang → Puls-Drift aus dem Verlauf (decoupling), höchstens 5 %; Koppellauf → nicht schlechter als die
  normalen Läufe der Wochen davor und danach (der Puls vom Radfahren hätte ihn nach unten gezogen).
- Zeit in Pulszonen pro Woche (Schwimmen/Rad/Laufen), Anteil locker (Z1–2) vs. intensiv (Z3–5).
- Leistungskurve: beste Durchschnittsleistung je Dauer, letzte 90 Tage vs. 365 Tage, plus FTP-Schätzungen.

Optionale Felder (werden genutzt, wenn der Import sie liefert, sonst wird die Regel übersprungen):
  m["start_time"] (ISO-Datum mit Uhrzeit), m["indoor"], m["event_type"], m["anaerobic_te"], m["temp"],
  m["elevation_gain"] (m), a["distance"] (m). Garmin liefert alle (siehe sync/garmin.activity_metrics).
"""
from bisect import bisect_right
from datetime import date, datetime, timedelta
from functools import lru_cache
from statistics import median

from .db import DEFAULT_SETTINGS
from .periodization import monday
from .templates import ENDURANCE_SPORTS
from .zones import five

# --- Regeln für den EF-Verlauf -------------------------------------------------------------------
EF_DURATION = {"ride": (45 * 60, 3 * 3600), "run": (30 * 60, 90 * 60)}  # min/max – länger: Puls-Drift prüfen
EF_MAX_DRIFT = 5.0              # % Entkopplung Leistung:Puls (Friel) – darunter kein nennenswerter Drift
EF_DRIFT_SKIP = 10 * 60         # s Aufwärmen nicht mitrechnen: der Puls hängt am Anfang hinterher
EF_NEIGHBOUR_DAYS = 21          # Koppelläufe (und lange Einheiten ohne Verlauf) mit Einheiten ±3 Wochen vergleichen
EF_NEIGHBOUR_MIN = 3
EF_NEIGHBOUR_TOL = (0.02, 0.05)  # so weit darf der Wert unter dem Median der Nachbarn liegen – aus der eigenen
EF_NEIGHBOUR_TOL_DEFAULT = 0.03  # Streuung (unteres Quartil), begrenzt; bei wenig Daten 3 %
EF_IF_RANGE = (0.45, 0.80)      # Rad: NP in % der FTP. Untergrenze tiefer als vorher, weil jetzt normiert wird
EF_MAX_VI = {"indoor": 1.05, "outdoor": 1.12}  # NP / Ø-Leistung. Rolle ist von Natur aus gleichmäßig
EF_MAX_HARD_SHARE = 0.10        # höchstens 10 % der Zeit in Pulszone 4–5
EF_MIN_STEADY_SHARE = 0.75      # mind. 75 % der Zeit in zwei benachbarten Pulszonen
EF_MAX_ANAEROBIC_TE = 1.5       # Garmin anaerober Trainingseffekt – ab hier waren Intervalle/Antritte drin
EF_MAX_TEMP = 28                # °C, nur draußen. Uhrsensor (Minimum) liegt über der Lufttemperatur – bei 25 °C fielen fast alle Sommerläufe raus, ohne sichtbar schlechtere Werte
EF_BRICK_GAP = 60 * 60          # Lauf startet bis 60 min nach Radende → Koppellauf
EF_RUN_MAX_CLIMB = 10           # Hm/km – darüber ohne GAP nicht vergleichbar
EF_MAX_HR_OFFSET = 15           # bpm: so weit darf der Ø-Puls vom Referenzpuls weg sein
# Puls-Steigung relativ zur eigenen Schwelle (bpm pro 100 % FTP bzw. pro Schwellentempo), damit die Werte
# für jedes Leistungsniveau passen: 110 bpm pro FTP = 0,29 bpm/W bei FTP 385, aber 0,55 bpm/W bei FTP 200.
EF_SLOPE_DEFAULT = {"ride": 110, "run": 150}   # falls zu wenig eigene Daten
EF_SLOPE_RANGE = {"ride": (40, 230), "run": (50, 300)}
# wenn FTP/Schwellentempo fehlen: die Standardwerte der App (W bzw. m/min)
EF_SCALE_FALLBACK = {"ride": DEFAULT_SETTINGS["ftp"], "run": 60000 / DEFAULT_SETTINGS["threshold_pace"]}
RUN_MOVING_SHARE = 0.5  # Laufen zählt als Bewegung ab der Hälfte der Schwellengeschwindigkeit (sonst 1,5 m/s)
EF_SLOPE_PAIR_DAYS = 42         # Steigung nur aus Paaren innerhalb von 6 Wochen (gleiche Form)
EF_SLOPE_MIN_PAIRS = 15
EF_TREND_DAYS = 28
EF_TREND_MIN_POINTS = 3

INDOOR_WORDS = ("zwift", "indoor", "rolle", "trainer", "virtual", "laufband", "treadmill", "mywhoosh", "rouvy")


def efficiency(a: dict) -> float | None:
    m = a.get("metrics") or {}
    if not m.get("avg_hr"):
        return None
    if a["sport"] == "ride" and m.get("np"):
        return m["np"] / m["avg_hr"]
    speed = m.get("gap") or m.get("speed")
    if a["sport"] == "run" and speed:
        return speed * 60 / m["avg_hr"]
    return None


def _output(a: dict) -> float | None:
    """Rad: NP in W, Laufen: (steigungsbereinigtes) Tempo in m/min."""
    m = a.get("metrics") or {}
    if a["sport"] == "ride":
        return m.get("np")
    speed = m.get("gap") or m.get("speed")
    return speed * 60 if speed else None


def _is_indoor(a: dict) -> bool:
    m = a.get("metrics") or {}
    for flag in (a.get("indoor"), m.get("indoor")):
        if flag is not None:
            return bool(flag)
    text = f'{a.get("sub_sport") or ""} {a.get("name") or ""}'.lower()
    return any(w in text for w in INDOOR_WORDS)


def _is_race(a: dict) -> bool:
    m = a.get("metrics") or {}
    return bool(a.get("race")) or str(m.get("event_type") or "").lower() == "race"


def start_of(a: dict) -> datetime | None:
    raw = a.get("start_time") or (a.get("metrics") or {}).get("start_time")
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def ftp_on(day: str, ftp) -> float:
    """FTP am Tag der Einheit. ftp: Zahl oder Liste [{"date": "2026-03-01", "watts": 360}, ...]."""
    if not isinstance(ftp, (list, tuple)):
        return ftp or 0
    history = sorted(ftp, key=lambda e: e["date"])
    valid = [e["watts"] for e in history if e["date"] <= day]
    return valid[-1] if valid else (history[0]["watts"] if history else 0)


@lru_cache(maxsize=4096)  # jede Einheit wird mit jeder verglichen
def _day_number(day: str) -> int:
    return date.fromisoformat(day[:10]).toordinal()


def _days_between(d1: str, d2: str) -> int:
    return abs(_day_number(d1) - _day_number(d2))


def decoupling(stream: dict | None, sport: str, threshold_speed: float | None = None) -> float | None:
    """Puls-Drift in %: um wie viel die Effizienz (Leistung bzw. steigungsbereinigtes Tempo pro Puls) in der zweiten
    Hälfte unter der ersten liegt (Pa:HR-Entkopplung). Positiv = Puls ist bei gleicher Leistung gestiegen.

    stream: Verlauf aus sync/garmin.parse_stream (t, hr, power bzw. gap/speed). Ohne die ersten 10 min und ohne
    Stehen/Gehen (Laufen unter der Hälfte der Schwellengeschwindigkeit, ohne Schwelle 1,5 m/s) bzw. Stopps (Rad unter
    0,5 m/s). None, wenn Kanäle fehlen oder zu wenig übrig ist.
    """
    if not stream:
        return None
    t, hr, speed = stream.get("t"), stream.get("hr"), stream.get("speed")
    out = stream.get("power") if sport == "ride" else stream.get("gap") or speed
    if not t or not hr or not out:
        return None
    samples = []
    for i in range(1, len(t)):
        dt = (t[i] or 0) - (t[i - 1] or 0)
        if not 0 < dt <= 30 or t[i] < EF_DRIFT_SKIP or not hr[i] or out[i] is None:
            continue
        if sport == "run":
            moving = out[i] >= (RUN_MOVING_SHARE * threshold_speed if threshold_speed else 1.5)
        else:
            moving = not speed or speed[i] is None or speed[i] >= 0.5
        if moving:
            samples.append((dt, out[i], hr[i]))
    total = sum(dt for dt, _, _ in samples)
    if total < 20 * 60:
        return None
    halves, elapsed = [[0.0, 0.0], [0.0, 0.0]], 0.0
    for dt, o, h in samples:
        half = halves[elapsed >= total / 2]
        half[0] += o * dt
        half[1] += h * dt
        elapsed += dt
    if halves[0][0] <= 0 or halves[1][1] <= 0:
        return None
    ef1, ef2 = halves[0][0] / halves[0][1], halves[1][0] / halves[1][1]
    return round((ef1 - ef2) / ef1 * 100, 1)


def _brick_check(activities: list[dict]):
    """Funktion: startet der Lauf bis 60 min nach dem Ende einer Radeinheit? (braucht start_time)"""
    ride_ends = sorted(start + timedelta(seconds=a.get("duration") or 0) for a in activities
                       if a["sport"] == "ride" and (start := start_of(a)))

    def after_ride(a: dict) -> bool:
        start = start_of(a)
        before = bisect_right(ride_ends, start) if start else 0
        return before > 0 and start - ride_ends[before - 1] <= timedelta(seconds=EF_BRICK_GAP)
    return after_ride


def drift_candidates(activities: list[dict]) -> list[dict]:
    """Einheiten, für die der Puls-Drift gebraucht wird: lange Rad-/Laufeinheiten und Koppelläufe, neueste zuerst."""
    after_ride = _brick_check(activities)
    out = []
    for a in activities:
        sport, duration = a["sport"], a.get("duration") or 0
        if sport in EF_DURATION and duration >= EF_DURATION[sport][0] and (
                duration > EF_DURATION[sport][1] or sport == "run" and after_ride(a)):
            out.append(a)
    return sorted(out, key=lambda a: a["date"], reverse=True)


def _not_comparable(a: dict, ftp: float) -> str | None:
    """Grund, warum die Einheit für den EF-Verlauf nicht vergleichbar ist (None = zählt).
    Länge und Koppellauf prüft ef_series danach (Drift bzw. Vergleich mit den Nachbarn).

    Beispiel: 1 h Intervalle + 1 h locker – die NP bleibt hoch, der Ø-Puls sinkt durch den lockeren Teil,
    der EF wirkt dadurch viel besser als die Form. Solche Einheiten fallen über VI, Pulszonen-Verteilung
    und anaeroben Trainingseffekt heraus.
    """
    m = a.get("metrics") or {}
    sport = a["sport"]
    indoor = _is_indoor(a)

    if _is_race(a):
        return "Wettkampf"
    if not indoor and m.get("temp") is not None and m["temp"] > EF_MAX_TEMP:
        return f"warm ({m['temp']:.0f} °C)"

    te = m.get("anaerobic_te")
    if te is not None and te >= EF_MAX_ANAEROBIC_TE:
        return f"Intervalle/Antritte (anaerober Trainingseffekt {te:.1f})"

    if sport == "ride":
        if ftp:
            intensity = m["np"] / ftp
            if intensity < EF_IF_RANGE[0]:
                return f"zu locker ({intensity * 100:.0f} % FTP)"
            if intensity >= EF_IF_RANGE[1]:
                return f"zu intensiv ({intensity * 100:.0f} % FTP)"
        if m.get("avg_power"):
            vi = m["np"] / m["avg_power"]
            if vi > EF_MAX_VI["indoor" if indoor else "outdoor"]:
                return f"ungleichmäßig (NP {vi * 100 - 100:.0f} % über Ø-Leistung)"
    else:
        if indoor:
            return "Laufband (Tempo unzuverlässig)"
        distance = m.get("distance") or a.get("distance")
        if not m.get("gap") and m.get("elevation_gain") is not None and distance:
            climb = m["elevation_gain"] / (distance / 1000)
            if climb > EF_RUN_MAX_CLIMB:
                return f"hügelig ohne GAP ({climb:.0f} Hm/km)"

    zones = five(m.get("hr_zones")) if m.get("hr_zones") else None
    total = sum(zones) if zones else 0
    if not total:
        return "keine Pulszonen" if sport == "run" else None
    hard = (zones[3] + zones[4]) / total
    if hard > EF_MAX_HARD_SHARE:
        return f"{hard * 100:.0f} % in Zone 4–5"
    steady = max(zones[i] + zones[i + 1] for i in range(4)) / total
    if steady < EF_MIN_STEADY_SHARE:
        return f"Puls ungleichmäßig (nur {steady * 100:.0f} % in zwei Nachbarzonen)"
    return None


def _hr_slope(points: list[dict], sport: str, scale: float) -> float:
    """Wie viele bpm der Puls pro W (bzw. m/min) steigt – Median aller Paarsteigungen (Theil-Sen),
    nur aus Einheiten, die höchstens 6 Wochen auseinanderliegen, damit Formänderungen nicht hineinrechnen.

    Geschätzt in beide Richtungen (Puls über Leistung und Leistung über Puls), Ergebnis = geometrisches Mittel.
    Grund: Läufe und Ausfahrten draußen sind oft nach Gefühl/Puls gelaufen – dann streut die Leistung und
    die Steigung „Puls über Leistung“ allein fällt zu flach aus (in echten Daten etwa um ein Drittel),
    die Umrechnung auf den Referenzpuls würde überkorrigieren."""
    hr_on_x, x_on_hr = [], []
    for i, p in enumerate(points):
        for q in points[i + 1:]:
            if _days_between(p["date"], q["date"]) > EF_SLOPE_PAIR_DAYS:
                continue
            dx, dhr = q["x"] - p["x"], q["hr"] - p["hr"]
            if abs(dx) >= 0.08 * max(p["x"], q["x"]):
                hr_on_x.append(dhr / dx)
            if abs(dhr) >= 4:
                x_on_hr.append(dx / dhr)
    scale = scale or EF_SCALE_FALLBACK[sport]
    default = EF_SLOPE_DEFAULT[sport] / scale
    if len(hr_on_x) < EF_SLOPE_MIN_PAIRS or len(x_on_hr) < EF_SLOPE_MIN_PAIRS:
        return default
    a, b = median(hr_on_x), median(x_on_hr)
    if a <= 0 or b <= 0:
        return default
    lo, hi = (v / scale for v in EF_SLOPE_RANGE[sport])
    return min(max((a / b) ** 0.5, lo), hi)


def _trend(points: list[dict], today: date, key: str) -> dict:
    """Median der letzten 28 Tage vs. 28 Tage davor in %. Unter 3 Punkten je Fenster kein Trend."""
    cut1 = (today - timedelta(days=EF_TREND_DAYS)).isoformat()
    cut2 = (today - timedelta(days=2 * EF_TREND_DAYS)).isoformat()
    recent = [p[key] for p in points if p["date"] > cut1]
    before = [p[key] for p in points if cut2 < p["date"] <= cut1]
    pct = None
    if len(recent) >= EF_TREND_MIN_POINTS and len(before) >= EF_TREND_MIN_POINTS:
        pct = round(median(recent) / median(before) * 100 - 100, 1)
    return {"trend": pct, "n_recent": len(recent), "n_before": len(before)}


def _neighbour_tolerance(points: list[dict]) -> float:
    """Wie weit eine normale Einheit typischerweise unter dem Median ihrer Nachbarn liegt (unteres Quartil)."""
    residuals = []
    for p in points:
        near = [q["at_ref"] for q in points if q is not p and _days_between(p["date"], q["date"]) <= EF_NEIGHBOUR_DAYS]
        if len(near) >= EF_NEIGHBOUR_MIN:
            residuals.append(p["at_ref"] / median(near) - 1)
    if len(residuals) < 8:
        return EF_NEIGHBOUR_TOL_DEFAULT
    residuals.sort()
    lo, hi = EF_NEIGHBOUR_TOL
    return min(max(-residuals[len(residuals) // 4], lo), hi)


def _length_or_brick(a: dict, sport: str, brick: bool, drift: float | None) -> tuple[str, str | None]:
    """Lange Einheit / Koppellauf: ("ok", Hinweis) | ("check", None) = mit Nachbarn vergleichen | ("out", Grund)."""
    duration = a.get("duration") or 0
    long = duration > EF_DURATION[sport][1]
    if not long and not brick:
        return "ok", None
    what = "Koppellauf" if brick else f"lang ({duration / 3600:.1f} h)"
    if drift is not None and drift > EF_MAX_DRIFT:
        return "out", f"{what}: Puls-Drift {drift:.0f} %"
    if brick:
        return "check", None  # der Drift zeigt nicht, ob der Puls schon ab dem Start erhöht war
    if drift is None:
        return "check", None
    return "ok", f"{what}, Puls-Drift {max(drift, 0):.0f} %"


def ef_series(activities: list[dict], today: date, ftp=0, threshold_pace: float = 0,
              drift: dict | None = None, ftp_confirmed: bool = True) -> dict:
    """Pro Sport: vergleichbare Punkte, nicht gezählte Einheiten mit Grund und Trend.

    Punkte: {date, name, ef (roh), at_ref (W bzw. m/min beim Referenzpuls), ef_adj (at_ref / Referenzpuls), note?}.
    ftp: aktuelle FTP oder FTP-Verlauf (Liste {date, watts}) – dann zählt die FTP am Tag der Einheit.
    threshold_pace: Schwellentempo Laufen in s/km – skaliert wie die FTP die Grenzen der Puls-Steigung.
    drift: Puls-Drift in % je Aktivitäts-id (siehe decoupling) für lange Einheiten und Koppelläufe.
    ftp_confirmed: False = FTP nicht gemessen (Standardwert, geschätzt) – dann kein Filter nach NP/FTP, sonst fielen bei
    einer zu hohen Standard-FTP alle Fahrten als „zu locker“ heraus; skaliert wird trotzdem.

    Lange Einheiten zählen, wenn der Drift höchstens 5 % beträgt. Koppelläufe (und lange Einheiten ohne Verlauf)
    zählen, wenn sie nicht schlechter sind als die normalen Einheiten ±3 Wochen – sonst hat der Puls vom Rad bzw.
    der Drift den Wert gedrückt.
    """
    drift = drift or {}
    scale = {"ride": ftp_on(today.isoformat(), ftp), "run": 60000 / threshold_pace if threshold_pace else 0}
    after_ride = _brick_check(activities)

    out = {}
    for sport in ("ride", "run"):
        candidates, pending, excluded = [], [], []
        for a in activities:
            ef = efficiency(a) if a["sport"] == sport else None
            if not ef or (a.get("duration") or 0) < EF_DURATION[sport][0]:
                continue
            p = {"date": a["date"], "ef": round(ef, 3), "name": a["name"]}
            brick = sport == "run" and after_ride(a)
            reason = _not_comparable(a, ftp_on(a["date"], ftp) if ftp_confirmed else 0)
            status, note = ("out", reason) if reason else _length_or_brick(a, sport, brick, drift.get(a.get("id")))
            if status == "out":
                excluded.append({**p, "reason": note})
                continue
            c = {**p, "x": _output(a), "hr": a["metrics"]["avg_hr"], "brick": brick,
                 "hours": (a.get("duration") or 0) / 3600, **({"note": note} if note else {})}
            (candidates if status == "ok" else pending).append(c)

        slope = _hr_slope(candidates, sport, scale[sport])
        ref_hr = round(median(c["hr"] for c in candidates) / 5) * 5 if candidates else None

        def to_point(c: dict) -> dict | None:
            base = {k: c[k] for k in ("date", "ef", "name", "note") if k in c}
            offset = ref_hr - c["hr"]
            if abs(offset) > EF_MAX_HR_OFFSET:
                excluded.append({**base, "reason": f"Ø-Puls {c['hr']:.0f} zu weit vom Referenzpuls {ref_hr}"})
                return None
            at_ref = c["x"] + offset / slope
            return {**base, "at_ref": round(at_ref, 1), "ef_adj": round(at_ref / ref_hr, 3)}

        points = [p for p in map(to_point, candidates) if p]

        # Koppelläufe und lange Einheiten ohne Verlauf: mit den normalen Einheiten der Wochen davor und danach vergleichen
        tolerance = _neighbour_tolerance(points)
        for c in pending:
            what = "Koppellauf" if c["brick"] else f"lang ({c['hours']:.1f} h)"
            near = [p["at_ref"] for p in points if _days_between(p["date"], c["date"]) <= EF_NEIGHBOUR_DAYS]
            if len(near) < EF_NEIGHBOUR_MIN:
                excluded.append({**{k: c[k] for k in ("date", "ef", "name")},
                                 "reason": f"{what}: zu wenig normale Einheiten ±3 Wochen zum Vergleich"})
                continue
            p = to_point(c)
            if not p:
                continue
            diff = p["at_ref"] / median(near) - 1
            if diff < -tolerance:
                cause = "Puls vom Radfahren erhöht" if c["brick"] else "vermutlich Puls-Drift"
                excluded.append({k: p[k] for k in ("date", "ef", "name")}
                                | {"reason": f"{what}: {diff * 100:+.0f} % zu den Einheiten ±3 Wochen ({cause})"})
            else:
                points.append({**p, "note": f"{what}, {diff * 100:+.0f} % zu den Einheiten ±3 Wochen"})

        points.sort(key=lambda p: p["date"])
        excluded.sort(key=lambda p: p["date"])
        out[sport] = {"points": points, "excluded": excluded, **_trend(points, today, "at_ref"),
                      "ref_hr": ref_hr, "slope": round(slope, 3),
                      "unit": "W/bpm" if sport == "ride" else "m/min/bpm",
                      "at_ref_unit": "W" if sport == "ride" else "m/min"}
    current_ftp = ftp_on(today.isoformat(), ftp)
    out["ride"]["np_range"] = [round(current_ftp * f) for f in EF_IF_RANGE] if current_ftp and ftp_confirmed else None
    return out


def zone_weeks(activities: list[dict], today: date, hard_ids: set[str] = frozenset(), weeks: int = 8) -> list[dict]:
    """Sekunden in Zone 1–5 pro Woche (Ausdauersportarten) und harte von allen Einheiten, älteste Woche zuerst. Dazu die
    Zonen nach Watt bzw. Tempo (Rad, Laufen, Rudern mit Verlauf) und wie oft der Puls nicht dazu passte."""
    first = monday(today) - timedelta(weeks=weeks - 1)
    out = []
    for i in range(weeks):
        start = first + timedelta(weeks=i)
        end = (start + timedelta(days=6)).isoformat()
        zones, signal = [0] * 5, [0] * 5
        week = [a for a in activities if a["sport"] in ENDURANCE_SPORTS and start.isoformat() <= a["date"] <= end]
        for a in week:
            m = a.get("metrics") or {}
            if m.get("hr_zones"):
                zones = [x + y for x, y in zip(zones, five(m["hr_zones"]))]
            if m.get("signal_zones"):
                signal = [x + y for x, y in zip(signal, m["signal_zones"])]
        total, signal_total = sum(zones), sum(signal)
        checks = [(a.get("metrics") or {}).get("zone_check") for a in week]
        out.append({"week_start": start.isoformat(), "zones": zones,
                    "low_pct": round((zones[0] + zones[1]) / total * 100) if total else None,
                    "signal_zones": signal,
                    "signal_low_pct": round((signal[0] + signal[1]) / signal_total * 100) if signal_total else None,
                    "checked": sum(bool(c) for c in checks), "mismatch": sum(bool(c) and not c["fits"] for c in checks),
                    "sessions": len(week), "hard": sum(a["id"] in hard_ids for a in week)})
    return out


def power_curve(activities: list[dict], today: date, ftp: float) -> dict:
    """Beste Leistung je Dauer (Rad) für 90 und 365 Tage, dazu FTP-Schätzungen aus den 90 Tagen."""
    def best(days: int) -> dict[int, dict]:
        since = (today - timedelta(days=days)).isoformat()
        out: dict[int, dict] = {}
        for a in activities:
            if a["sport"] != "ride" or a["date"] < since:
                continue
            for d, watts in ((a.get("metrics") or {}).get("mmp") or {}).items():
                if watts > out.get(int(d), {}).get("watts", 0):
                    out[int(d)] = {"watts": watts, "date": a["date"], "name": a["name"]}
        return out

    recent, year = best(90), best(365)
    estimates = []
    if 1200 in recent:
        estimates.append({"method": "95 % der besten 20 min", "watts": round(recent[1200]["watts"] * 0.95)})
    if 300 in recent and 1200 in recent:  # Critical Power aus 5 und 20 min (2-Parameter-Modell)
        cp = (recent[1200]["watts"] * 1200 - recent[300]["watts"] * 300) / (1200 - 300)
        estimates.append({"method": "Critical Power (5 + 20 min)", "watts": round(cp)})
    if 3600 in recent:
        estimates.append({"method": "Beste 60 min", "watts": round(recent[3600]["watts"])})
    as_list = lambda curve: [{"duration": d, **v} for d, v in sorted(curve.items())]  # noqa: E731
    return {"recent": as_list(recent), "year": as_list(year), "ftp": ftp, "estimates": estimates}
