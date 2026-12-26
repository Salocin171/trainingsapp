"""Aktivitäten ohne Garmin-Anbindung: Dateien (FIT, GPX, TCX) und von Hand eingetragene Einheiten.

Für alle Uhren und Apps, die eine Datei exportieren können (Polar, Suunto, Coros, Wahoo, Apple Health über
Export-Apps, Zwift …), und für alle ohne Uhr. Ergebnis ist immer eine Aktivität im Format von db.upsert_activities:

    {"id", "date", "sport", "name", "duration" (s), "tss", "distance" (m), "metrics": {avg_hr, max_hr, np, …}}

Dateien liefern dazu "stream" (Verlauf), "laps" (Runden) und "route" (GPS-Punkte) in der Form von sync/garmin.parse_stream,
parse_laps und parse_route; die Datei selbst wird nicht gespeichert.

TSS wie beim Garmin-Import: Wert aus der Datei, sonst aus Normalized Power (Rad), sonst aus dem Puls (hrTSS),
sonst pauschal. Von Hand: Puls, sonst die Anstrengung (RPE) als Intensität – eine Schätzung.
"""
import hashlib
import io
import math
import uuid
from datetime import datetime, timezone
from xml.etree import ElementTree

from . import zones
from .route import distance as _distance

MAX_FILE_BYTES = 40 * 1024 * 1024
SPORT_NAMES = {"swim": "Schwimmen", "ride": "Rad", "run": "Laufen", "row": "Rudern", "strength": "Kraft / Stabi",
               "mobility": "Dehnen / Yoga", "other": "Training"}


LAP_KINDS = {"WARMUP": "warmup", "ACTIVE": "interval", "INTERVAL": "interval", "RECOVERY": "recovery",
             "REST": "rest", "COOLDOWN": "cooldown"}  # so heißen Runden eines Workouts bei Garmin (JSON und FIT)
PAUSE_SECONDS = 30   # größerer Abstand zwischen zwei Punkten = Pause. shortcut: kürzere Stopps zählen als Bewegung, FIT nennt sie genau (Ereignis „timer“)
STREAM_POINTS = 2000  # so viele Punkte bleiben für Abschnitte gespeichert, wie bei Garmin


class FileError(ValueError):
    """Datei lässt sich nicht lesen oder enthält keine Aktivität."""


# --- TSS ----------------------------------------------------------------------------------------------------------

def estimate_tss(sport: str, seconds: float, settings: dict, np: float | None = None, avg_hr: float | None = None,
                 rpe: float | None = None) -> float:
    """TSS ohne Wert aus der Datei – zones.activity_tss (Quelle dort)."""
    return zones.activity_tss(sport, seconds, settings, np, avg_hr, rpe=rpe)[0]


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
    whole = ("avg_hr", "max_hr", "np", "avg_power", "max_power", "elevation_gain", "cadence", "kj", "temp")  # ganze Zahlen; speed bleibt in m/s
    metrics = {k: (round(v) if k in whole else v) for k, v in metrics.items() if v}
    if tss is None:
        tss, metrics["tss_source"] = zones.activity_tss(sport, seconds, settings, metrics.get("np"), metrics.get("avg_hr"))
    else:
        metrics["tss_source"] = "file"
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


def _route(points: list[dict]) -> list[list]:
    return [[p.get("lat"), p.get("lon"), p.get("ele"), p.get("distance")] for p in points if p["time"] is not None]


def _stream(points: list[dict]) -> dict | None:
    """Punkte {"time", "hr", "power", "speed", "distance", "cadence"} → Verlauf wie sync/garmin.parse_stream: t = Sekunden ohne
    Pausen, elapsed = mit Pausen."""
    points = sorted((p for p in points if p["time"] is not None), key=lambda p: p["time"])
    if len(points) < 2:
        return None
    elapsed = [(p["time"] - points[0]["time"]).total_seconds() for p in points]
    t = [0.0]
    for a, b in zip(elapsed, elapsed[1:]):
        t.append(t[-1] + (b - a if b - a <= PAUSE_SECONDS else 0))
    out = {"t": t, "elapsed": elapsed, "hr": [p.get("hr") for p in points]}
    for key in ("power", "speed", "distance", "cadence"):
        if any(p.get(key) is not None for p in points):
            out[key] = [p.get(key) for p in points]
    return out


def thin(stream: dict) -> dict:
    """Verlauf auf höchstens STREAM_POINTS Punkte kürzen: Zeit und Strecke am Beginn jeder Gruppe, sonst der Mittelwert
    (ohne Aussetzer; 0 W und Stehen zählen mit)."""
    size = math.ceil(len(stream["t"]) / STREAM_POINTS)

    def mean(key: str, values: list) -> float | None:
        values = [v for v in values if v or v == 0 and key in ("power", "speed")]
        return round(sum(values) / len(values), 2) if values else None
    return stream if size <= 1 else {
        key: [values[i] if key in ("t", "elapsed", "distance") else mean(key, values[i:i + size])
              for i in range(0, len(values), size)] + values[-1:] for key, values in stream.items()}


def _lap(start: float, seconds: float, meters: float, sport: str, **values) -> dict:
    """Runde wie sync/garmin.parse_laps; leere Werte fehlen."""
    lap = {"start": round(start), "duration": round(seconds, 1), "distance": round(meters, 1),
           "speed": meters / seconds if meters and seconds else None, **values}
    if sport == "swim" and not meters:
        lap["kind"] = "rest"
    return {k: v for k, v in lap.items() if v is not None}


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

    sessions, activity, power, heart, points, rounds, temps = [], None, [], [], [], [], []
    try:
        with fitdecode.FitReader(io.BytesIO(data), check_crc=fitdecode.CrcCheck.DISABLED) as fit:
            for frame in fit:
                if frame.frame_type != fitdecode.FIT_FRAME_DATA:
                    continue
                if frame.name == "session":
                    sessions.append(frame)
                elif frame.name == "lap":
                    rounds.append(frame)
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
                        if (degrees := frame.get_value("temperature", fallback=None)) is not None:
                            temps.append(degrees)
                        points.append({"time": t, "hr": float(hr) if hr else None, "power": float(w) if w is not None else None,
                                       "speed": float(speed) if speed is not None else None,
                                       "distance": frame.get_value("distance", fallback=None),
                                       "cadence": frame.get_value("cadence", fallback=None),
                                       "ele": frame.get_value("enhanced_altitude", fallback=None) or frame.get_value("altitude", fallback=None),
                                       **{k: v and v * 180 / 2 ** 31 for k, v in (  # Semicircles → Grad
                                           ("lat", frame.get_value("position_lat", fallback=None)),
                                           ("lon", frame.get_value("position_long", fallback=None)))}})
    except Exception:  # noqa: BLE001 – kaputte oder andere Datei
        raise FileError("Die Datei ist keine lesbare FIT-Datei. Exportiere die Aktivität erneut als FIT, GPX oder TCX.") from None
    if not sessions:
        raise FileError("Die FIT-Datei enthält keine Aktivität (z. B. ein Workout oder eine Strecke).")
    session = sessions[0]
    # shortcut: von einem Triathlon in einer Datei kommt nur der erste Teil, bei Bedarf je Einheit eine Aktivität anlegen
    if len(sessions) > 1 and isinstance(stop := sessions[1].get_value("start_time", fallback=None), datetime):
        power, points = [p for p in power if p[0] < stop], [p for p in points if p["time"] < stop]
        heart = [p["hr"] for p in points if p["hr"]]
        rounds = [r for r in rounds if (r.get_value("start_time", fallback=None) or stop) < stop]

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
    legs = 2 if sport == "run" else 1  # FIT zählt beim Laufen nur ein Bein
    for p in points:
        p["cadence"] = p["cadence"] and p["cadence"] * legs
    np = value("normalized_power") or (normalized_power(power) if sport == "ride" else None)
    avg_hr = value("avg_heart_rate") or (sum(heart) / len(heart) if heart else None)
    metrics = {
        "avg_hr": avg_hr, "max_hr": value("max_heart_rate") or (max(heart) if heart else None),
        "np": np, "avg_power": value("avg_power"), "max_power": value("max_power"), "if": value("intensity_factor"),
        "kj": (value("total_work") or 0) / 1000, "elevation_gain": value("total_ascent"),
        "cadence": (value("avg_cadence") or 0) * legs,
        "temp": min(temps, default=None),  # wie beim Garmin-Import: das Minimum liegt näher an der Lufttemperatur
        "indoor": "indoor" in sub or "virtual" in sub or "treadmill" in sub,
    }
    if seconds and value("total_distance"):
        metrics["speed"] = round(float(value("total_distance")) / seconds, 3)
    file_tss = value("training_stress_score")
    laps = []
    for r in rounds:
        of = lambda name: r.get_value(name, fallback=None)  # noqa: B023, E731 – nur in diesem Durchlauf benutzt
        begin = of("start_time")
        laps.append(_lap((begin - start).total_seconds() if isinstance(begin, datetime) else 0,
                         float(of("total_timer_time") or of("total_elapsed_time") or 0), float(of("total_distance") or 0), sport,
                         hr=of("avg_heart_rate"), max_hr=of("max_heart_rate"), power=of("avg_power"), np=of("normalized_power"),
                         cadence=(of("avg_cadence") or 0) * legs or None, elevation_gain=of("total_ascent"),
                         kind=LAP_KINDS.get(str(of("intensity")).upper()), step=of("wkt_step_index")))
    return {**_activity(source_id, start_local, sport, seconds, float(value("total_distance") or 0), settings, metrics,
                        float(file_tss) if file_tss else None), "stream": _stream(points), "laps": laps, "route": _route(points)}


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
    times, coords, hr, power, rows, places, meters = [], [], [], [], [], [], 0.0
    for pt in (p for p in track.iter() if _tag(p) == "trkpt"):
        t = _time(getattr(_child(pt, "time"), "text", None))
        if t is None:
            continue
        times.append(t)
        place = {}
        try:
            coords.append((float(pt.get("lat")), float(pt.get("lon"))))
            meters += _distance(coords[-2:])  # fortlaufend, nicht jedes Mal die ganze Strecke
            place = {"lat": coords[-1][0], "lon": coords[-1][1], "ele": _num(_child(pt, "ele"))}
        except (TypeError, ValueError):
            pass
        if (h := _num(_find(pt, "hr"))) is not None:
            hr.append(h)
        w = _num(_find(pt, "power")) or _num(_find(pt, "PowerInWatts"))
        if w is not None:
            power.append((t, w))
        rows.append((t, h, w, meters if coords else None))
        places.append({**place, "time": t, "distance": meters})
    if len(times) < 2:
        raise FileError("Die GPX-Datei enthält keine Zeitstempel – ohne sie lässt sich die Dauer nicht bestimmen.")
    sport = sport_from_text(getattr(_child(track, "type"), "text", ""))
    metrics = {"avg_hr": sum(hr) / len(hr) if hr else None, "max_hr": max(hr) if hr else None,
               "np": normalized_power(power) if sport == "ride" else None,
               "avg_power": sum(w for _, w in power) / len(power) if power else None}
    speeds = _speeds([r[0] for r in rows], [r[3] for r in rows])
    stream = _stream([{"time": r[0], "hr": r[1], "power": r[2], "speed": v, "distance": r[3]} for r, v in zip(rows, speeds)])
    return {**_activity(source_id, _local(times[0]), sport, _moving_seconds(times), _distance(coords), settings, metrics),
            "stream": stream, "laps": [], "route": _route(places)}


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

    hr, power, rows, places = [], [], [], []
    for tp in (p for p in activity.iter() if _tag(p) == "Trackpoint"):
        if (h := bpm(tp, "HeartRateBpm")) is not None:
            hr.append(h)
        t = _time(getattr(_child(tp, "Time"), "text", None))
        w = _num(_find(tp, "Watts"))
        if t and w is not None:
            power.append((t, w))
        if t:
            rows.append((t, h, w, _num(_child(tp, "DistanceMeters"))))
            places.append({"time": t, "lat": _num(_find(tp, "LatitudeDegrees")), "lon": _num(_find(tp, "LongitudeDegrees")),
                           "ele": _num(_child(tp, "AltitudeMeters")), "distance": rows[-1][3]})
    max_hr = max((m for lap in laps if (m := bpm(lap, "MaximumHeartRateBpm"))), default=None)
    sport = sport_from_text(activity.get("Sport"))
    metrics = {"avg_hr": sum(hr) / len(hr) if hr else None, "max_hr": max_hr or (max(hr) if hr else None),
               "np": normalized_power(power) if sport == "ride" else None,
               "avg_power": sum(w for _, w in power) / len(power) if power else None}
    speeds = _speeds([r[0] for r in rows], [r[3] for r in rows])
    return {**_activity(source_id, _local(start), sport, seconds, distance, settings, metrics),
            "stream": _stream([{"time": r[0], "hr": r[1], "power": r[2], "speed": v, "distance": r[3]}
                               for r, v in zip(rows, speeds)]),
            "laps": [_lap((begin - start).total_seconds() if (begin := _time(lap.get("StartTime"))) else 0,
                          _num(_child(lap, "TotalTimeSeconds")) or 0, _num(_child(lap, "DistanceMeters")) or 0, sport,
                          hr=bpm(lap, "AverageHeartRateBpm"), max_hr=bpm(lap, "MaximumHeartRateBpm")) for lap in laps],
            "route": _route(places)}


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
        tss, source = zones.activity_tss(sport, activity["duration"], settings, m.get("np"), m.get("avg_hr"))
        activity = {**activity, "sport": sport, "metrics": {**m, "tss_source": source},
                    "name": activity["name"].replace(SPORT_NAMES[activity["sport"]], SPORT_NAMES[sport], 1), "tss": tss}
    return activity


# --- Von Hand ------------------------------------------------------------------------------------------------------

def manual(values: dict, settings: dict) -> dict:
    """Einheit von Hand: date, sport, minutes, optional name, km, avg_hr, rpe."""
    sport = values["sport"]
    seconds = float(values["minutes"]) * 60
    if seconds <= 0:
        raise FileError("Bitte eine Dauer angeben.")
    avg_hr, rpe = values.get("avg_hr") or None, values.get("rpe")
    tss, source = zones.activity_tss(sport, seconds, settings, avg_hr=avg_hr, rpe=rpe)
    # Startzeit nur, wenn angegeben – eine erfundene (12:00) täuschte sonst Koppelläufe und Doppelte vor
    start = datetime.fromisoformat(f"{values['date']}T{values['time']}") if values.get("time") else None
    metrics = {"avg_hr": avg_hr, "manual": True, "tss_source": source}
    km = float(values.get("km") or 0)
    if km and seconds:
        metrics["speed"] = round(km * 1000 / seconds, 3)
    return {
        "id": f"manual:{uuid.uuid4().hex[:12]}", "date": values["date"], "sport": sport,
        "name": (values.get("name") or "").strip() or SPORT_NAMES.get(sport, "Training"),
        "duration": int(round(seconds)), "tss": tss,
        "distance": km * 1000,
        "metrics": {**{k: v for k, v in metrics.items() if v},
                    **({"start_time": start.strftime("%Y-%m-%d %H:%M:%S")} if start else {})},
    }

