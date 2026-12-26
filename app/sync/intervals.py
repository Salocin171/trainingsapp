"""intervals.icu: Brücke zu Uhren ohne eigene Anbindung (Polar, Suunto, Coros, Wahoo …).

- Aktivitäten: intervals.icu holt sie von der verbundenen Uhr, die App lädt sie von dort (import_activities).
- Geplante Workouts: intervals.icu überträgt sie an Wahoo (und je nach Hersteller weitere Geräte), wenn dort unter
  Settings → Connections das Gerät verbunden und "Upload planned workouts" aktiv ist.

API-Schlüssel: intervals.icu → Settings → Developer Settings → API Key, Athleten-ID (i12345) steht daneben.
Eintragen in den Einstellungen der App (intervals_api_key / intervals_athlete_id) oder in .env
(INTERVALS_API_KEY=..., INTERVALS_ATHLETE_ID=i12345); die Einstellungen haben Vorrang.
"""
from datetime import date, timedelta

import httpx

from .. import config, zones
from ..workouts import flatten, fmt_duration, step_target

BASE = "https://intervals.icu/api/v1"
SPORT = {"ride": "Ride", "run": "Run", "swim": "Swim", "row": "Rowing", "strength": "WeightTraining",
         "mobility": "Yoga", "other": "Workout"}
TARGET_SUFFIX = {"power": "", "pace": " Pace", "hr": " LTHR"}


def credentials(settings: dict | None = None) -> tuple[str, str]:
    """(API-Key, Athleten-ID): aus den Einstellungen, sonst aus .env (nur lokal – online gehört .env dem Betreiber)."""
    if settings is None:
        from .. import db  # erst hier: die Sync-Module brauchen die Datenbank sonst nicht
        settings = db.get_settings()
    key = (settings.get("intervals_api_key") or "").strip()
    athlete = (settings.get("intervals_athlete_id") or "").strip()
    if config.ONLINE_HOST:
        return key, athlete
    return key or config.INTERVALS_API_KEY, athlete or config.INTERVALS_ATHLETE_ID


def is_connected(settings: dict | None = None) -> bool:
    return all(credentials(settings))


def _http(settings: dict | None = None) -> tuple[httpx.Client, str]:
    """(Client, Athleten-ID)."""
    key, athlete = credentials(settings)
    if not (key and athlete):
        raise RuntimeError("intervals.icu ist nicht eingerichtet – API-Key und Athleten-ID unter Einstellungen → "
                           "Uhr & Geräte eintragen.")
    return httpx.Client(base_url=BASE, auth=("API_KEY", key), timeout=20), athlete


def _line(s: dict, workout: dict) -> str:
    lo, hi = s.get("cadence") or (0, 0)
    return _target_line(s, workout) + (f" {lo}rpm" if lo == hi else f" {lo}-{hi}rpm") * bool(lo)


def _length(s: dict) -> str:
    """Dauer oder Strecke; „m“ heißt bei intervals.icu Minuten, Meter schreibt man „mtr“."""
    meters = s.get("distance")
    return fmt_duration(s["duration"]) if not meters else f"{meters // 1000}km" if meters % 1000 == 0 else f"{meters}mtr"


def _target_line(s: dict, workout: dict) -> str:
    suffix = TARGET_SUFFIX.get(step_target(workout, s), "")
    low, high = round(s.get("low", 0)), round(s.get("high", s.get("low", 0)))
    if not low and not high:  # Pause, Stabi, Dehnen: nur Dauer
        return f"- {_length(s)}"
    if s["kind"] in ("warmup", "cooldown") and low != high:
        a, b = (low, high) if s["kind"] == "warmup" else (high, low)
        return f"- {_length(s)} ramp {a}-{b}%{suffix}"
    target = f"{low}%" if low == high else f"{low}-{high}%"
    return f"- {_length(s)} {target}{suffix}"


def to_text(workout: dict) -> str:
    """Workout in der Textsyntax von intervals.icu (wird dort strukturiert geparst)."""
    blocks, current = [], []
    for s in workout.get("steps", []):
        if s.get("kind") == "repeat":
            if current:
                blocks.append("\n".join(current))
                current = []
            # verschachtelte Wiederholungen kennt intervals.icu nicht → aufgelöst innerhalb des Blocks
            lines = [f"{int(s['count'])}x"] + [_line(c, workout) for c in flatten(s.get("steps", []))]
            blocks.append("\n".join(lines))
        else:
            current.append(_line(s, workout))
    if current:
        blocks.append("\n".join(current))
    text = "\n\n".join(blocks)
    if workout.get("description"):
        text = workout["description"] + "\n\n" + text
    return text


def push(workout: dict, settings: dict) -> dict:
    payload = {
        "category": "WORKOUT",
        "start_date_local": f"{workout['date']}T00:00:00",
        "type": SPORT.get(workout.get("sport", "other"), "Workout"),
        "name": workout.get("name", "Workout"),
        "description": to_text(workout),
    }
    existing = (workout.get("sync") or {}).get("intervals", {}).get("event_id")
    client, athlete = _http(settings)
    with client as h:
        path = f"/athlete/{athlete}/events"
        r = h.put(f"{path}/{existing}", json=payload) if existing else h.post(path, json=payload)
        if existing and r.status_code == 404:
            r = h.post(path, json=payload)
        r.raise_for_status()
        return {"event_id": r.json()["id"]}


def remove(workout: dict) -> None:
    event_id = (workout.get("sync") or {}).get("intervals", {}).get("event_id")
    if event_id and is_connected():
        client, athlete = _http()
        with client as h:
            h.delete(f"/athlete/{athlete}/events/{event_id}")


# Sportart-Einstellungen von intervals.icu (Athletenprofil, Feld sportSettings): je Eintrag "types" (z. B. ["Ride",
# "VirtualRide"]), "ftp" (W), "lthr", "max_hr" (bpm), "threshold_pace" (immer m/s; pace_units nur für die Anzeige).
PROFILE_SPORTS = {"Ride": ("ride", "lthr_ride", None, None), "Run": ("run", "lthr_run", "threshold_pace", 1000),
                  "Swim": ("swim", None, "css", 100), "Rowing": ("row", "lthr_row", "row_pace", 500)}


def parse_profile(athlete: dict) -> dict:
    """Athletenprofil → Schwellen der App (fehlende Werte fehlen im Ergebnis)."""
    out = {}
    for entry in athlete.get("sportSettings") or []:
        for kind in entry.get("types") or []:
            if kind not in PROFILE_SPORTS:
                continue
            sport, lthr_key, pace_key, meters = PROFILE_SPORTS[kind]
            if sport == "ride" and entry.get("ftp"):
                out["ftp"] = round(entry["ftp"])
            if lthr_key and entry.get("lthr"):
                out[lthr_key] = round(entry["lthr"])
            if pace_key and entry.get("threshold_pace"):
                out[pace_key] = round(meters / entry["threshold_pace"])  # m/s → Sekunden je Strecke
            if entry.get("max_hr"):  # die App kennt einen Maximalpuls: der höchste aller Sportarten
                out["max_hr"] = max(out.get("max_hr", 0), round(entry["max_hr"]))
    return out


def import_profile(settings: dict | None = None) -> dict:
    client, athlete = _http(settings)
    with client as h:
        r = h.get(f"/athlete/{athlete}")
        r.raise_for_status()
    return parse_profile(r.json())


def parse_body(rows: list[dict]) -> dict[str, dict]:
    """Wellness-Einträge → {Tag: {"weight" (kg), "resting_hr", "hrv" (ms), "sleep" (Sekunden), "readiness"}}."""
    keys = {"weight": "weight", "restingHR": "resting_hr", "hrv": "hrv", "sleepSecs": "sleep", "readiness": "readiness"}
    days = {row["id"]: {ours: row[theirs] for theirs, ours in keys.items() if row.get(theirs)} for row in rows if row.get("id")}
    return {day: values for day, values in days.items() if values}


def import_body(settings: dict, start: date, end: date) -> dict[str, dict]:
    client, athlete = _http(settings)
    with client as h:
        r = h.get(f"/athlete/{athlete}/wellness", params={"oldest": start.isoformat(), "newest": end.isoformat()})
        r.raise_for_status()
    return parse_body(r.json())


def import_activities(settings: dict, days: int = 120) -> list[dict]:
    """Einheiten, die über Strava zu intervals.icu kamen, darf die API nicht weitergeben: Sie liefert nur Kennung und
    Startzeit ("_note"). Solche Einträge kommen als {"withheld": True, "start_time"} zurück, damit die App es sagen kann."""
    params = {"oldest": (date.today() - timedelta(days=days)).isoformat(), "newest": date.today().isoformat()}
    client, athlete = _http(settings)
    with client as h:
        r = h.get(f"/athlete/{athlete}/activities", params=params)
        r.raise_for_status()
    sport_map = {"Ride": "ride", "VirtualRide": "ride", "GravelRide": "ride", "MountainBikeRide": "ride",
                 "EBikeRide": "ride", "EMountainBikeRide": "ride", "TrackRide": "ride", "Cyclocross": "ride",
                 "Run": "run", "VirtualRun": "run", "TrailRun": "run", "Swim": "swim", "OpenWaterSwim": "swim", "Rowing": "row", "VirtualRow": "row",
                 "WeightTraining": "strength", "Yoga": "mobility", "Pilates": "mobility"}
    raw = [a for a in r.json() if a.get("start_date_local")]
    withheld = [{"withheld": True, "start_time": a["start_date_local"]} for a in raw if a.get("_note") and not a.get("type")]
    out = []
    for a in raw:
        if a.get("_note") and not a.get("type") or a.get("type") == "Transition":  # Wechsel im Triathlon: keine Einheit
            continue
        sport = sport_map.get(a.get("type"), "other")
        # ohne Belastung von intervals.icu nicht 0, sondern wie bei Dateien geschätzt (NP, Puls, pauschal)
        tss, source = (float(a["icu_training_load"]), "intervals") if a.get("icu_training_load") else zones.activity_tss(
            sport, float(a.get("moving_time") or 0), settings, a.get("icu_weighted_avg_watts"), a.get("average_heartrate"))
        out.append({
            "id": f"intervals:{a['id']}",
            "date": a["start_date_local"][:10],
            "sport": sport,
            "name": a.get("name") or "Aktivität",
            "duration": int(a.get("moving_time") or 0),
            "tss": tss,
            "distance": float(a.get("distance") or 0),
            "metrics": {k: v for k, v in {
                "avg_hr": a.get("average_heartrate"), "np": a.get("icu_weighted_avg_watts"),
                "speed": a.get("average_speed"), "hr_zones": a.get("icu_hr_zone_times"),
                "avg_power": a.get("icu_average_watts"), "start_time": a.get("start_date_local"),
                "elevation_gain": a.get("total_elevation_gain"), "tss_source": source,
            }.items() if v} | ({"indoor": True} if a.get("type") in ("VirtualRide", "VirtualRun") or a.get("trainer") else {}),
        })
    return withheld + out
