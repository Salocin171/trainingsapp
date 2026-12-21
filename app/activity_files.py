"""Aktivitäten ohne Garmin-Anbindung: Dateien (FIT, GPX, TCX) und von Hand eingetragene Einheiten.

Für alle Uhren und Apps, die eine Datei exportieren können (Polar, Suunto, Coros, Wahoo, Apple Health über
Export-Apps, Zwift …), und für alle ohne Uhr. Ergebnis ist immer eine Aktivität im Format von db.upsert_activities:

    {"id", "date", "sport", "name", "duration" (s), "tss", "distance" (m), "metrics": {avg_hr, max_hr, np, …}}

TSS wie beim Garmin-Import: Wert aus der Datei, sonst aus Normalized Power (Rad), sonst aus dem Puls (hrTSS),
sonst pauschal. Von Hand: Puls, sonst die Anstrengung (RPE) als Intensität – eine Schätzung.
"""
import hashlib
import io
import math
import uuid
from datetime import datetime, timezone
from xml.etree import ElementTree

from .workouts import FLAT_TSS_PER_HOUR

MAX_FILE_BYTES = 40 * 1024 * 1024
SPORT_NAMES = {"swim": "Schwimmen", "ride": "Rad", "run": "Laufen", "row": "Rudern", "strength": "Kraft / Stabi",
               "mobility": "Dehnen / Yoga", "other": "Training"}
LTHR_KEY = {"ride": "lthr_ride", "run": "lthr_run", "row": "lthr_row", "swim": "lthr_run"}
FALLBACK_TSS_PER_HOUR = 50  # wie beim Garmin-Import, wenn weder Leistung noch Puls bekannt sind
# Anstrengung (RPE 0–10) → geschätzter Intensitätsfaktor für von Hand eingetragene Einheiten ohne Puls
RPE_IF = {0: 0.5, 1: 0.55, 2: 0.6, 3: 0.65, 4: 0.7, 5: 0.75, 6: 0.8, 7: 0.85, 8: 0.9, 9: 0.95, 10: 1.0}


class FileError(ValueError):
    """Datei lässt sich nicht lesen oder enthält keine Aktivität."""


# --- TSS ----------------------------------------------------------------------------------------------------------

def estimate_tss(sport: str, seconds: float, settings: dict, np: float | None = None, avg_hr: float | None = None,
                 rpe: float | None = None) -> float:
    hours = seconds / 3600
    if sport == "ride" and np and settings.get("ftp"):
        return round(hours * (np / settings["ftp"]) ** 2 * 100, 1)
    lthr = settings.get(LTHR_KEY.get(sport, ""))
    if avg_hr and lthr and sport in LTHR_KEY:
        return round(hours * (avg_hr / lthr) ** 2 * 100, 1)
    if rpe is not None and sport not in FLAT_TSS_PER_HOUR:
        return round(hours * RPE_IF[max(0, min(10, round(rpe)))] ** 2 * 100, 1)
    return round(hours * FLAT_TSS_PER_HOUR.get(sport, FALLBACK_TSS_PER_HOUR), 1)


def normalized_power(samples: list[tuple[datetime, float]]) -> float | None:
    """NP aus (Zeit, Watt): auf Sekunden auffüllen (Lücken bis 5 s), 30-s-Mittel, 4. Potenz."""
    if len(samples) < 60:
        return None
    per_second: list[float] = []
    for (t, watts), (t_next, _) in zip(samples, samples[1:]):
        gap = (t_next - t).total_seconds()
        if 0 < gap <= 5:
            per_second += [watts] * int(round(gap))
    if len(per_second) < 60:
        return None
    window, rolling, total = 30, [], sum(per_second[:30])
    rolling.append(total / window)
    for i in range(window, len(per_second)):
        total += per_second[i] - per_second[i - window]
        rolling.append(total / window)
    return round((sum(x ** 4 for x in rolling) / len(rolling)) ** 0.25)


# --- Sportart aus Dateiangaben ---------------------------------------------------------------------------------------

def sport_from_text(text: str | None) -> str:
    t = (text or "").lower()
    if "row" in t:  # rowing, indoor_rowing – vor "run" (Laufen) prüfen
        return "row"
    if "swim" in t:
        return "swim"
    if any(k in t for k in ("cycl", "bik", "ride")):
        return "ride"
    if "run" in t:
        return "run"
    if "strength" in t:
        return "strength"
    if any(k in t for k in ("yoga", "pilates", "stretch", "mobility", "breathwork")):
        return "mobility"
    return "other"


def _activity(source_id: str, start: datetime, sport: str, seconds: float, distance: float, settings: dict,
              metrics: dict, tss: float | None = None) -> dict:
    if seconds <= 0:
        raise FileError("Die Datei enthält keine Dauer.")
    whole = ("avg_hr", "max_hr", "np", "avg_power", "elevation_gain")  # ganze Zahlen; speed bleibt in m/s
    metrics = {k: (round(v) if k in whole else v) for k, v in metrics.items() if v}
    if tss is None:
        tss = estimate_tss(sport, seconds, settings, metrics.get("np"), metrics.get("avg_hr"))
    return {
        "id": source_id, "date": start.date().isoformat(), "sport": sport,
        "name": f"{SPORT_NAMES[sport]} {start:%H:%M}", "duration": int(round(seconds)), "tss": round(tss, 1),
        "distance": round(distance or 0, 1),
        "metrics": {**metrics, "start_time": start.strftime("%Y-%m-%d %H:%M:%S")},
    }


def _local(dt: datetime) -> datetime:
    """Zeit aus der Datei (UTC) in die lokale Zeit dieses Computers, ohne Zeitzone."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().replace(tzinfo=None)


def _stream(points: list[tuple]) -> dict | None:
    """Punkte (Zeit, Puls, Watt, m/s) → Verlauf wie sync/garmin.parse_stream (t in s ab Start). Die Datei wird nicht
    gespeichert – services.import_file fasst den Verlauf gleich zusammen (zones.stream_stats)."""
    points = sorted(p for p in points if p[0] is not None)
    if len(points) < 2:
        return None
    t0 = points[0][0]
    out = {"t": [(p[0] - t0).total_seconds() for p in points], "hr": [p[1] for p in points]}
    for i, key in ((2, "power"), (3, "speed")):
        if any(p[i] is not None for p in points):
            out[key] = [p[i] for p in points]
    return out


def _speeds(times: list, meters: list) -> list:
    """m/s zwischen aufeinanderfolgenden Punkten aus der kumulierten Strecke (GPX/TCX ohne Geschwindigkeit)."""
    out = [None]
    for i in range(1, len(times)):
        dt = (times[i] - times[i - 1]).total_seconds() if times[i] and times[i - 1] else 0
        out.append((meters[i] - meters[i - 1]) / dt if dt > 0 and meters[i] is not None and meters[i - 1] is not None else None)
    return out


# --- FIT ---------------------------------------------------------------------------------------------------------

def parse_fit(data: bytes, settings: dict, source_id: str) -> dict:
    import fitdecode  # nur hier gebraucht

    session, activity, power, heart, points = None, None, [], [], []
    try:
        with fitdecode.FitReader(io.BytesIO(data), check_crc=fitdecode.CrcCheck.DISABLED) as fit:
            for frame in fit:
                if frame.frame_type != fitdecode.FIT_FRAME_DATA:
                    continue
                if frame.name == "session" and session is None:  # Mehrsport: erste Einheit
                    session = frame
                elif frame.name == "activity":
                    activity = frame
                elif frame.name == "record":
                    t = frame.get_value("timestamp", fallback=None)
                    if isinstance(t, datetime):
                        if (w := frame.get_value("power", fallback=None)) is not None:
                            power.append((t, float(w)))
                        if hr := frame.get_value("heart_rate", fallback=None):
                            heart.append(float(hr))
                        speed = frame.get_value("enhanced_speed", fallback=None) or frame.get_value("speed", fallback=None)
                        points.append((t, float(hr) if hr else None, float(w) if w is not None else None,
                                       float(speed) if speed is not None else None))
    except Exception:  # noqa: BLE001 – kaputte oder andere Datei
        raise FileError("Die Datei ist keine lesbare FIT-Datei. Exportiere die Aktivität erneut als FIT, GPX oder TCX.") from None
    if session is None:
        raise FileError("Die FIT-Datei enthält keine Aktivität (z. B. ein Workout oder eine Strecke).")

    value = lambda name: session.get_value(name, fallback=None)  # noqa: E731
    start = value("start_time")
    if not isinstance(start, datetime):
        raise FileError("Die FIT-Datei enthält keine Startzeit.")
    # Lokale Zeit des Geräts: activity.local_timestamp − activity.timestamp = Zeitzone beim Aufzeichnen
    local_end = activity.get_value("local_timestamp", fallback=None) if activity else None
    utc_end = activity.get_value("timestamp", fallback=None) if activity else None
    if isinstance(local_end, datetime) and isinstance(utc_end, datetime):
        offset = local_end.replace(tzinfo=None) - utc_end.replace(tzinfo=None)
        start_local = start.replace(tzinfo=None) + offset
    else:
        start_local = _local(start)

    sub = str(value("sub_sport") or "")
    sport = sport_from_text(sub) if sport_from_text(sub) != "other" else sport_from_text(str(value("sport") or ""))
    seconds = float(value("total_timer_time") or value("total_elapsed_time") or 0)
    np = value("normalized_power") or (normalized_power(power) if sport == "ride" else None)
    avg_hr = value("avg_heart_rate") or (sum(heart) / len(heart) if heart else None)
    metrics = {
        "avg_hr": avg_hr, "max_hr": value("max_heart_rate") or (max(heart) if heart else None),
        "np": np, "avg_power": value("avg_power"), "elevation_gain": value("total_ascent"),
        "indoor": "indoor" in sub or "virtual" in sub or "treadmill" in sub,
    }
    if seconds and value("total_distance"):
        metrics["speed"] = round(float(value("total_distance")) / seconds, 3)
    file_tss = value("training_stress_score")
    return {**_activity(source_id, start_local, sport, seconds, float(value("total_distance") or 0), settings, metrics,
                        float(file_tss) if file_tss else None), "stream": _stream(points)}


# --- GPX / TCX ---------------------------------------------------------------------------------------------------

def _tag(el) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _child(el, name: str):
    return next((c for c in el if _tag(c) == name), None)


def _find(el, name: str):
    """Erstes Element mit diesem Namen irgendwo unterhalb (Namensräume egal)."""
    return next((c for c in el.iter() if _tag(c) == name), None)


def _time(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        t = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    # ohne Zeitzone gilt UTC (GPX-Standard); gemischte Angaben in einer Datei ließen sich sonst nicht vergleichen
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _num(el) -> float | None:
    try:
        return float(el.text) if el is not None and el.text else None
    except ValueError:
        return None


def _distance(points: list[tuple[float, float]]) -> float:
    """Strecke in Metern aus Koordinaten (Haversine)."""
    total = 0.0
    for (lat1, lon1), (lat2, lon2) in zip(points, points[1:]):
        p1, p2 = math.radians(lat1), math.radians(lat2)
        dp, dl = p2 - p1, math.radians(lon2 - lon1)
        a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        total += 2 * 6371000 * math.asin(math.sqrt(min(1.0, a)))
    return total


def _moving_seconds(times: list[datetime], max_gap: float = 30) -> float:
    """Bewegungszeit: Pausen (Abstand > max_gap s zwischen zwei Punkten) zählen nicht."""
    return sum(gap for a, b in zip(times, times[1:]) if 0 < (gap := (b - a).total_seconds()) <= max_gap)


def _xml(data: bytes):
    try:
        return ElementTree.fromstring(data)
    except ElementTree.ParseError as e:
        raise FileError(f"Datei nicht lesbar: {e}") from None


def parse_gpx(data: bytes, settings: dict, source_id: str) -> dict:
    root = _xml(data)
    track = _find(root, "trk")
    if track is None:
        raise FileError("Die GPX-Datei enthält keinen Track.")
    times, coords, hr, power, rows, meters = [], [], [], [], [], 0.0
    for pt in (p for p in track.iter() if _tag(p) == "trkpt"):
        t = _time(getattr(_child(pt, "time"), "text", None))
        if t is None:
            continue
        times.append(t)
        try:
            coords.append((float(pt.get("lat")), float(pt.get("lon"))))
            meters += _distance(coords[-2:])  # fortlaufend, nicht jedes Mal die ganze Strecke
        except (TypeError, ValueError):
            pass
        if (h := _num(_find(pt, "hr"))) is not None:
            hr.append(h)
        w = _num(_find(pt, "power")) or _num(_find(pt, "PowerInWatts"))
        if w is not None:
            power.append((t, w))
        rows.append((t, h, w, meters if coords else None))
    if len(times) < 2:
        raise FileError("Die GPX-Datei enthält keine Zeitstempel – ohne sie lässt sich die Dauer nicht bestimmen.")
    sport = sport_from_text(getattr(_child(track, "type"), "text", ""))
    metrics = {"avg_hr": sum(hr) / len(hr) if hr else None, "max_hr": max(hr) if hr else None,
               "np": normalized_power(power) if sport == "ride" else None,
               "avg_power": sum(w for _, w in power) / len(power) if power else None}
    speeds = _speeds([r[0] for r in rows], [r[3] for r in rows])
    stream = _stream([(r[0], r[1], r[2], v) for r, v in zip(rows, speeds)])
    return {**_activity(source_id, _local(times[0]), sport, _moving_seconds(times), _distance(coords), settings, metrics),
            "stream": stream}


def parse_tcx(data: bytes, settings: dict, source_id: str) -> dict:
    root = _xml(data)
    activity = _find(root, "Activity")
    if activity is None:
        raise FileError("Die TCX-Datei enthält keine Aktivität.")
    laps = [el for el in activity if _tag(el) == "Lap"]
    if not laps:
        raise FileError("Die TCX-Datei enthält keine Runden.")
    start = _time(laps[0].get("StartTime")) or _time(getattr(_child(activity, "Id"), "text", None))
    if start is None:
        raise FileError("Die TCX-Datei enthält keine Startzeit.")
    seconds = sum(_num(_child(lap, "TotalTimeSeconds")) or 0 for lap in laps)
    distance = sum(_num(_child(lap, "DistanceMeters")) or 0 for lap in laps)
    def bpm(el, name: str) -> float | None:  # <HeartRateBpm><Value>142</Value></HeartRateBpm>
        box = _child(el, name)
        return _num(_child(box, "Value")) if box is not None else None

    hr, power, rows = [], [], []
    for tp in (p for p in activity.iter() if _tag(p) == "Trackpoint"):
        if (h := bpm(tp, "HeartRateBpm")) is not None:
            hr.append(h)
        t = _time(getattr(_child(tp, "Time"), "text", None))
        w = _num(_find(tp, "Watts"))
        if t and w is not None:
            power.append((t, w))
        if t:
            rows.append((t, h, w, _num(_child(tp, "DistanceMeters"))))
    max_hr = max((m for lap in laps if (m := bpm(lap, "MaximumHeartRateBpm"))), default=None)
    sport = sport_from_text(activity.get("Sport"))
    metrics = {"avg_hr": sum(hr) / len(hr) if hr else None, "max_hr": max_hr or (max(hr) if hr else None),
               "np": normalized_power(power) if sport == "ride" else None,
               "avg_power": sum(w for _, w in power) / len(power) if power else None}
    speeds = _speeds([r[0] for r in rows], [r[3] for r in rows])
    return {**_activity(source_id, _local(start), sport, seconds, distance, settings, metrics),
            "stream": _stream([(r[0], r[1], r[2], v) for r, v in zip(rows, speeds)])}


PARSERS = {"fit": parse_fit, "gpx": parse_gpx, "tcx": parse_tcx}


def parse_file(filename: str, data: bytes, settings: dict, sport: str = "") -> dict:
    """Datei → Aktivität. `sport` überschreibt die erkannte Sportart (z. B. GPX ohne Angabe)."""
    if len(data) > MAX_FILE_BYTES:
        raise FileError(f"Datei zu groß (über {MAX_FILE_BYTES // 1024 // 1024} MB).")
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in PARSERS:
        raise FileError("Nur FIT-, GPX- oder TCX-Dateien.")
    source_id = f"file:{hashlib.sha1(data).hexdigest()[:16]}"  # gleiche Datei nochmal = dieselbe Aktivität
    activity = PARSERS[ext](data, settings, source_id)
    if sport and sport != activity["sport"]:
        m = activity["metrics"]
        activity = {**activity, "sport": sport,
                    "name": activity["name"].replace(SPORT_NAMES[activity["sport"]], SPORT_NAMES[sport], 1),
                    "tss": estimate_tss(sport, activity["duration"], settings, m.get("np"), m.get("avg_hr"))}
    return activity


# --- Von Hand ------------------------------------------------------------------------------------------------------

def manual(values: dict, settings: dict) -> dict:
    """Einheit von Hand: date, sport, minutes, optional name, km, avg_hr, rpe."""
    sport = values["sport"]
    seconds = float(values["minutes"]) * 60
    if seconds <= 0:
        raise FileError("Bitte eine Dauer angeben.")
    avg_hr, rpe = values.get("avg_hr") or None, values.get("rpe")
    # Startzeit nur, wenn angegeben – eine erfundene (12:00) täuschte sonst Koppelläufe und Doppelte vor
    start = datetime.fromisoformat(f"{values['date']}T{values['time']}") if values.get("time") else None
    metrics = {"avg_hr": avg_hr, "manual": True}
    km = float(values.get("km") or 0)
    if km and seconds:
        metrics["speed"] = round(km * 1000 / seconds, 3)
    return {
        "id": f"manual:{uuid.uuid4().hex[:12]}", "date": values["date"], "sport": sport,
        "name": (values.get("name") or "").strip() or SPORT_NAMES.get(sport, "Training"),
        "duration": int(round(seconds)), "tss": estimate_tss(sport, seconds, settings, avg_hr=avg_hr, rpe=rpe),
        "distance": km * 1000,
        "metrics": {**{k: v for k, v in metrics.items() if v},
                    **({"start_time": start.strftime("%Y-%m-%d %H:%M:%S")} if start else {})},
    }

