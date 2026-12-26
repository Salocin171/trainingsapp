"""Garmin Connect: Workouts hochladen und im Garmin-Kalender einplanen.

Die Uhr holt sich geplante Workouts beim nächsten Sync
automatisch aus dem Garmin-Connect-Kalender.

Nutzt die inoffizielle Bibliothek `garminconnect`. Einmalig anmelden im Einrichtungsdialog (login/login_mfa)
oder im Terminal mit  .venv/bin/python -m app.garmin_login
Danach liegen Tokens in ~/.trainingsapp/garmin_tokens.
"""
from collections import Counter
from datetime import date, datetime, timedelta

from .. import config, exercises, zones
from ..activity_files import LAP_KINDS, sport_from_text
from ..templates import circuit_exercises, circuit_for
from ..workouts import flatten, lthr_for, repeat, step_target
from .maccal import step_lines

SPORT_TYPES = {
    "run": {"sportTypeId": 1, "sportTypeKey": "running"},
    "ride": {"sportTypeId": 2, "sportTypeKey": "cycling"},
    "other": {"sportTypeId": 3, "sportTypeKey": "other"},
    "swim": {"sportTypeId": 4, "sportTypeKey": "swimming"},
    "strength": {"sportTypeId": 5, "sportTypeKey": "strength_training"},
    "mobility": {"sportTypeId": 3, "sportTypeKey": "other"},  # Dehnen/Yoga als "Sonstiges"
    "row": {"sportTypeId": 3, "sportTypeKey": "other"},       # Rudern als "Sonstiges" (Tempo-Ziele siehe _target)
}
STEP_TYPES = {
    "warmup": {"stepTypeId": 1, "stepTypeKey": "warmup"},
    "cooldown": {"stepTypeId": 2, "stepTypeKey": "cooldown"},
    "interval": {"stepTypeId": 3, "stepTypeKey": "interval"},
    "steady": {"stepTypeId": 3, "stepTypeKey": "interval"},
    "recovery": {"stepTypeId": 4, "stepTypeKey": "recovery"},
    "rest": {"stepTypeId": 5, "stepTypeKey": "rest"},
    "repeat": {"stepTypeId": 6, "stepTypeKey": "repeat"},
}
TARGET_TYPES = {
    "none": {"workoutTargetTypeId": 1, "workoutTargetTypeKey": "no.target"},
    "power": {"workoutTargetTypeId": 2, "workoutTargetTypeKey": "power.zone"},
    "hr": {"workoutTargetTypeId": 4, "workoutTargetTypeKey": "heart.rate.zone"},
    "cadence": {"workoutTargetTypeId": 3, "workoutTargetTypeKey": "cadence"},
    "pace": {"workoutTargetTypeId": 6, "workoutTargetTypeKey": "pace.zone"},
}

_clients: dict = {}  # Token-Ordner → Client (online hat jeder Nutzer einen eigenen Ordner)


def client():
    """Angemeldeten Garmin-Client liefern (Tokens aus der einmaligen Anmeldung)."""
    folder = config.garmin_token_dir()
    if folder not in _clients:
        from garminconnect import Garmin

        if not folder.exists():
            raise RuntimeError("Nicht bei Garmin angemeldet – in den Einstellungen „Einrichtung“ öffnen und Garmin verbinden.")
        g = Garmin()
        g.login(str(folder))
        _clients[folder] = g
    return _clients[folder]


def is_connected() -> bool:
    return config.garmin_token_dir().exists()


# Anmeldung aus dem Browser (Einrichtungsdialog). Das Passwort wird nicht gespeichert, nur die Sitzungs-Tokens.
_pending_mfa: dict = {}  # Token-Ordner → (Client, Zustand), wartet auf den Code


def _store_login(g) -> str:
    folder = config.garmin_token_dir()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    g.client.dump(str(folder))
    _clients[folder] = g
    return g.get_full_name() or ""


def login(email: str, password: str) -> dict:
    """Mit E-Mail und Passwort anmelden. {"mfa": True}, wenn Garmin einen Code verlangt (dann login_mfa)."""
    from garminconnect import Garmin

    _pending_mfa.pop(config.garmin_token_dir(), None)
    g = Garmin(email.strip(), password, return_on_mfa=True)
    status, state = g.login()
    if status:  # "needs_mfa": Code per E-Mail/App, Anmeldung später fortsetzen
        _pending_mfa[config.garmin_token_dir()] = g, state
        return {"mfa": True}
    return {"mfa": False, "name": _store_login(g)}


def login_mfa(code: str) -> dict:
    folder = config.garmin_token_dir()
    if folder not in _pending_mfa:
        raise RuntimeError("Keine Anmeldung wartet auf einen Code – bitte E-Mail und Passwort erneut senden.")
    g, state = _pending_mfa[folder]
    g.resume_login(state, code.strip())
    _pending_mfa.pop(folder, None)
    return {"mfa": False, "name": _store_login(g)}


def _target(workout: dict, s: dict, settings: dict) -> dict:
    """Hauptziel des Schritts; eine Trittfrequenz kommt dazu – als Hauptziel, wenn es sonst keins gibt, sonst als Zweitziel."""
    main = _main_target(workout, s, settings)
    if not s.get("cadence") or workout.get("sport") in ("strength", "mobility"):
        return main
    lo, hi = s["cadence"]
    if lo == hi:  # Garmin braucht einen Bereich
        lo, hi = lo - 3, hi + 3
    if main["targetType"] is TARGET_TYPES["none"]:
        return {"targetType": TARGET_TYPES["cadence"], "targetValueOne": lo, "targetValueTwo": hi}
    return {**main, "secondaryTargetType": TARGET_TYPES["cadence"],
            "secondaryTargetValueOne": lo, "secondaryTargetValueTwo": hi}


def _main_target(workout: dict, s: dict, settings: dict) -> dict:
    target, sport = step_target(workout, s), workout.get("sport")
    low, high = float(s.get("low", 0)) / 100, float(s.get("high", s.get("low", 0))) / 100
    if sport in ("strength", "mobility") or not low:
        return {"targetType": TARGET_TYPES["none"]}
    if sport == "row" and target != "hr":
        # Rudern geht als "Sonstiges" an Garmin – ein Split pro 500 m lässt sich dort nicht vorgeben,
        # das Ziel steht in der Beschreibung (Puls-Ziele funktionieren)
        return {"targetType": TARGET_TYPES["none"]}
    # Watt, bpm oder m/s; ohne bekannte Schwelle nach Puls bzw. ganz ohne Ziel – nie ein 0-Ziel
    t = zones.absolute_target(sport, target, low * 100, high * 100, settings)
    if not t:
        return {"targetType": TARGET_TYPES["none"]}
    return {"targetType": TARGET_TYPES[t["type"]], "targetValueOne": t["low"], "targetValueTwo": t["high"]}


def exercise(ex) -> dict:
    """Garmin-Felder einer Zirkel-Übung (Text oder {"name", "garmin"?, "weight"?}): Name (und Gewicht) als Notiz,
    dazu category + exerciseName – aber nur, wenn die Kombination im Garmin-Katalog steht (siehe app/exercises.py)."""
    ex = {"name": ex} if isinstance(ex, str) else ex
    # Gewicht nur als Notiz: wie Garmin „weightValue“ liest (kg oder g), ist nicht verlässlich belegt
    note = ex.get("name", "") + (f" · {exercises.weight_text(ex['weight'])}" if ex.get("weight") else "")
    key = exercises.resolve(ex)
    if not key:
        return {"description": note}
    category, name = key.split("/")
    return {"description": note, "category": category, "exerciseName": name}


def _exercise_fields(workout: dict, ex: dict) -> dict:
    fields = exercise(ex)  # den Übungskatalog kennt Garmin nur bei Kraft
    return fields if workout.get("sport") == "strength" else {"description": fields["description"]}


def unmatched(workout: dict) -> list[str]:
    """Übungen eines Kraft-Zirkels, die Garmin nicht kennt – sie erscheinen auf der Uhr nur als Notiz."""
    circuit = circuit_for(workout) if workout.get("sport") == "strength" else None
    return [e["name"] for e in circuit_exercises(circuit or {}) if e.get("name") and not exercises.resolve(e)]


MAX_STEPS = 50  # mehr Schritte nimmt Garmin Connect nicht an (Forum „50 step workout limit“), Wiederholungen zählen einmal


def circuit_steps(workout: dict) -> list[dict] | None:
    """Zirkel für Kraft und Dehnen als Schritte: Aufwärmen/Abkühlen aus dem Workout, dazwischen je Runde jede Übung + Pause."""
    circuit = circuit_for(workout) if workout.get("sport") in ("strength", "mobility") else None
    if not circuit or workout["sport"] == "mobility" and not circuit_exercises(circuit):
        return None
    if workout["sport"] == "mobility":
        circuit = _stretching(circuit, len(workout.get("steps", [])))
    items = circuit_exercises(circuit) or [{"name": ""}]
    round_steps = []
    for i, ex in enumerate(items):
        # Dauer bei Wiederholungen nur als Schätzung (für die Gesamtdauer)
        round_steps.append({"kind": "interval", "duration": ex.get("seconds", circuit["work"]), "low": 0, "high": 0,
                            "exercise": ex, **({"reps": ex["reps"]} if "reps" in ex else {})})
        pause = circuit["round_rest"] if i == len(items) - 1 and circuit["round_rest"] else circuit["rest"]
        if pause:
            round_steps.append({"kind": "rest", "duration": pause, "low": 0, "high": 0})
    steps = workout.get("steps", [])
    return ([s for s in steps if s.get("kind") == "warmup"] + [repeat(circuit["rounds"], *round_steps)]
            + [s for s in steps if s.get("kind") == "cooldown"])


def _stretching(circuit: dict, extra: int) -> dict:
    """Dehnen läuft bei Garmin als „Sonstiges“: Übungen als Notiz, Wiederholungen bis zur Runden-Taste. Würden es zu viele
    Schritte, steckt die Pause in der Übung."""
    items = [{**e, "name": f"{e['name']} · {e['reps']} Wdh", "reps": 0} if e.get("reps") else e for e in circuit_exercises(circuit)]
    if circuit["rest"] and 2 * len(items) + 1 + extra > MAX_STEPS:
        items = [e if "reps" in e else {**e, "seconds": (e.get("seconds") or circuit["work"]) + circuit["rest"]} for e in items]
        circuit = {**circuit, "rest": 0}
    return {**circuit, "exercises": items}


def _end(s: dict) -> dict:
    """Schrittende: Zeit, Strecke (Meter), Wiederholungen (Kraft) oder – Wiederholungen ohne Zahl – Runden-Taste."""
    if s.get("distance"):
        return {"endCondition": {"conditionTypeId": 3, "conditionTypeKey": "distance"}, "endConditionValue": float(s["distance"])}
    if "reps" not in s:
        return {"endCondition": {"conditionTypeId": 2, "conditionTypeKey": "time"}, "endConditionValue": int(s["duration"])}
    if not s["reps"]:
        return {"endCondition": {"conditionTypeId": 1, "conditionTypeKey": "lap.button"}}
    return {"endCondition": {"conditionTypeId": 10, "conditionTypeKey": "reps"}, "endConditionValue": int(s["reps"])}


def _steps(workout: dict, steps: list[dict], settings: dict, counter: list[int]) -> list[dict]:
    out = []
    for s in steps:
        counter[0] += 1
        if s.get("kind") == "repeat":
            out.append({
                "type": "RepeatGroupDTO",
                "stepOrder": counter[0],
                "stepType": STEP_TYPES["repeat"],
                "numberOfIterations": int(s["count"]),
                "endCondition": {"conditionTypeId": 7, "conditionTypeKey": "iterations"},
                "endConditionValue": int(s["count"]),
                "smartRepeat": False,
                # Zirkel: keine Rundenpause nach der letzten Runde; Rad/Lauf/Schwimmen unverändert
                "skipLastRestStep": workout.get("sport") in ("strength", "mobility"),
                "workoutSteps": _steps(workout, s.get("steps", []), settings, counter),
            })
        else:
            out.append({
                "type": "ExecutableStepDTO",
                "stepOrder": counter[0],
                "stepType": STEP_TYPES.get(s["kind"], STEP_TYPES["interval"]),
                **_end(s),
                **_target(workout, s, settings),
                **(_exercise_fields(workout, s["exercise"]) if (s.get("exercise") or {}).get("name") else {}),
            })
    return out


def _description(workout: dict, settings: dict) -> str:
    """Beschreibung; beim Rudern mit dem Ablauf samt Split pro 500 m, weil Garmin dafür kein Ziel kennt."""
    text = workout.get("description", "")
    if workout.get("sport") == "row" and workout.get("steps"):
        text = "\n\n".join(x for x in (text, "\n".join(step_lines(workout, workout["steps"], settings))) if x)
    return text


def to_garmin_json(workout: dict, settings: dict) -> dict:
    sport = SPORT_TYPES.get(workout.get("sport", "other"), SPORT_TYPES["other"])
    steps = circuit_steps(workout) or workout.get("steps", [])
    return {
        "workoutName": workout.get("name", "Workout")[:80],
        "description": _description(workout, settings),
        "sportType": sport,
        "estimatedDurationInSecs": sum(int(s["duration"]) for s in flatten(steps)),
        "workoutSegments": [{
            "segmentOrder": 1,
            "sportType": sport,
            "workoutSteps": _steps(workout, steps, settings, [0]),
        }],
    }


def push(workout: dict, settings: dict) -> dict:
    g = client()
    created = g.upload_workout(to_garmin_json(workout, settings))
    workout_id = created["workoutId"]
    scheduled = g.schedule_workout(workout_id, workout["date"])
    remove(workout)  # erst jetzt: scheitert das Hochladen, bleibt die alte Fassung auf der Uhr
    return {"workout_id": workout_id, "schedule_id": (scheduled or {}).get("workoutScheduleId")}


def remove(workout: dict) -> None:
    info = (workout.get("sync") or {}).get("garmin")
    if info and info.get("workout_id"):
        try:
            client().delete_workout(info["workout_id"])  # entfernt auch den Kalendereintrag
        except Exception:
            pass  # wurde evtl. schon in Garmin Connect gelöscht


# --- Import erledigter Aktivitäten ----------------------------------------

def activity_tss(a: dict, settings: dict, sport: str = "") -> tuple[float, str]:
    """(TSS, Quelle): Garmin-Wert falls vorhanden, sonst geschätzt wie überall (zones.activity_tss: NP, Puls, pauschal –
    Kraft und Dehnen wie geplant statt 50 je Stunde)."""
    if a.get("trainingStressScore"):
        return float(a["trainingStressScore"]), "garmin"
    seconds = float(a.get("movingDuration") or a.get("duration") or 0)
    return zones.activity_tss(sport, seconds, settings, a.get("normPower"), a.get("averageHR"))


INDOOR_TYPES = {"indoor_cycling", "virtual_ride", "treadmill_running", "indoor_running", "virtual_run"}
MMP_DURATIONS = (1, 5, 10, 30, 60, 120, 300, 600, 1200, 1800, 3600, 7200)  # Sekunden


def activity_metrics(a: dict, sport: str) -> dict:
    """Kennzahlen aus der Garmin-Zusammenfassung – reicht für EF, Zonenzeiten und Leistungskurve.

    speed/gap in m/s (gap = steigungsbereinigt), hr_zones = Sekunden in Pulszone 1–5,
    mmp = beste Durchschnittsleistung je Dauer (nur Rad).
    """
    type_key = (a.get("activityType") or {}).get("typeKey", "")
    m = {
        "avg_hr": a.get("averageHR"), "max_hr": a.get("maxHR"), "np": a.get("normPower"),
        "avg_power": a.get("avgPower"), "speed": a.get("averageSpeed"), "gap": a.get("avgGradeAdjustedSpeed"),
        "if": a.get("intensityFactor"),
        # für die EF-Regeln (analysis._not_comparable): Koppellauf, Rolle/Laufband, Wettkampf, Intervalle, Hügel
        "start_time": a.get("startTimeLocal"), "indoor": type_key in INDOOR_TYPES,
        "event_type": (a.get("eventType") or {}).get("typeKey"),
        "anaerobic_te": a.get("anaerobicTrainingEffect"), "elevation_gain": a.get("elevationGain"),
        # Uhrsensor: das Maximum ist vom Handgelenk aufgeheizt, das Minimum liegt näher an der Lufttemperatur
        "temp": None if type_key in INDOOR_TYPES else a.get("minTemperature"),
    }
    zones = [a.get(f"hrTimeInZone_{i}") for i in range(1, 6)]
    if any(zones):
        m["hr_zones"] = [round(z or 0) for z in zones]
    if sport == "ride":
        mmp = {str(d): a[f"maxAvgPower_{d}"] for d in MMP_DURATIONS if a.get(f"maxAvgPower_{d}")}
        if mmp:
            m["mmp"] = mmp
    return {k: v for k, v in m.items() if v is not None}


def _list_activities(start: str, end: str) -> list[dict]:
    """Wie get_activities_by_date der Bibliothek, aber mit den Teilen eines Triathlons (excludeChildren)."""
    params, out = {"startDate": start, "endDate": end, "limit": "100", "excludeChildren": "false"}, []
    for first in range(0, 100_000, 100):  # begrenzt, falls Garmin nie eine leere Seite liefert
        page = client().connectapi("/activitylist-service/activities/search/activities", params={**params, "start": str(first)})
        if not page:
            break
        out += page
    return out


def import_activities(settings: dict, days: int = 120) -> list[dict]:
    """Mehrsport (Triathlon, Koppeltraining) kommt in Teilen: Schwimmen, Rad und Laufen zählen je für ihre Sportart, die
    Wechsel nicht. metrics["multisport"] = Kennung der Gesamteinheit, von ihr kommt auch das Kennzeichen „Wettkampf“."""
    raw = _list_activities((date.today() - timedelta(days=days)).isoformat(), date.today().isoformat())
    by_id, split = {a["activityId"]: a for a in raw}, {a.get("parentId") for a in raw}
    out = []
    for a in raw:
        type_key, parent = (a.get("activityType") or {}).get("typeKey", ""), a.get("parentId")
        if a["activityId"] in split or parent and "transition" in type_key:
            continue
        if parent in by_id:
            a = {**a, "eventType": by_id[parent].get("eventType")}
        sport = sport_from_text(type_key)
        tss, source = activity_tss(a, settings, sport)
        out.append({
            "id": f"garmin:{a['activityId']}",
            "date": a["startTimeLocal"][:10],
            "sport": sport,
            "name": a.get("activityName") or "Aktivität",
            "duration": int(a.get("movingDuration") or a.get("duration") or 0),
            "tss": round(tss, 1),
            "distance": float(a.get("distance") or 0),
            "metrics": {**activity_metrics(a, sport), "tss_source": source, **({"multisport": f"garmin:{parent}"} if parent else {})},
        })
    return out


# --- Runden und Verlauf einer Aktivität (für die Abschnitte im Aktivitätsdialog) -------------------------

SWIM_STROKES = {"FREESTYLE": "Kraul", "BREASTSTROKE": "Brust", "BACKSTROKE": "Rücken", "BUTTERFLY": "Delfin",
                "IM": "Lagen", "MIXED": "Lagen", "DRILL": "Technik"}


def _lap_stroke(lap: dict) -> str | None:
    strokes = Counter(x.get("swimStroke") for x in lap.get("lengthDTOs") or [] if x.get("swimStroke"))
    return SWIM_STROKES.get(strokes.most_common(1)[0][0]) if strokes else None


def parse_laps(raw: dict, sport: str) -> list[dict]:
    """Runden aus get_activity_splits → [{start, duration, distance, speed, hr, power, kind, step …}].

    start = Sekunden seit Beginn, speed in m/s, kind aus dem Workout auf der Uhr (warmup/interval/recovery/rest/cooldown),
    step = Index des Workout-Schritts (FIT-Reihenfolge, siehe laps.fit_steps). Beim Schwimmen sind Runden ohne Strecke
    Pausen am Beckenrand."""
    laps = raw.get("lapDTOs") or []
    times = [datetime.fromisoformat(lap["startTimeGMT"]) if lap.get("startTimeGMT") else None for lap in laps]
    first = next((t for t in times if t), None)
    out = []
    for lap, t in zip(laps, times):
        distance = float(lap.get("distance") or 0)
        item = {
            "start": round((t - first).total_seconds()) if t and first else None,
            "duration": round(float(lap.get("duration") or 0), 1), "distance": round(distance, 1),
            "speed": lap.get("averageSpeed") if distance else None, "gap": lap.get("avgGradeAdjustedSpeed"),
            "hr": lap.get("averageHR"), "max_hr": lap.get("maxHR"),
            "power": lap.get("averagePower"), "np": lap.get("normalizedPower"),
            "cadence": lap.get("averageRunCadence") or lap.get("averageBikeCadence") or lap.get("averageSwimCadence"),
            "elevation_gain": lap.get("elevationGain"),
            "kind": LAP_KINDS.get(lap.get("intensityType") or ""), "step": lap.get("wktStepIndex"),
            "swolf": lap.get("averageSWOLF") or None, "strokes": lap.get("totalNumberOfStrokes") or None,
            "stroke": _lap_stroke(lap) if sport == "swim" else None,
        }
        if sport == "swim" and not distance:
            item["kind"] = "rest"
        out.append({k: v for k, v in item.items() if v is not None})
    return out


def parse_stream(raw: dict) -> dict | None:
    """Verlauf aus get_activity_details → {"t": [s], "hr": [...], "power": [...], "cadence": [...], "distance": [m],
    "speed"/"gap": [m/s]} (gap = steigungsbereinigt, nur Laufen). t = Timer-Zeit in Sekunden (ohne Pausen), passend zu den
    Schrittdauern eines Workouts; "elapsed" = Uhrzeit seit dem Start samt Pausen (für Bestzeiten)."""
    index = {m["key"]: m["metricsIndex"] for m in raw.get("metricDescriptors") or []}
    rows = [r["metrics"] for r in raw.get("activityDetailMetrics") or []]
    if not rows or "sumDuration" not in index and "directTimestamp" not in index:
        return None
    t0 = rows[0][index["directTimestamp"]] if "directTimestamp" in index else 0
    time = [r[index["sumDuration"]] if "sumDuration" in index else (r[index["directTimestamp"]] - t0) / 1000 for r in rows]
    cadence_key = next((k for k in ("directBikeCadence", "directDoubleCadence", "directRunCadence") if k in index), None)
    stream = {"t": [round(x or 0, 1) for x in time]}
    if "directTimestamp" in index and t0:
        stream["elapsed"] = [round(((r[index["directTimestamp"]] or t0) - t0) / 1000, 1) for r in rows]
    for name, key in (("hr", "directHeartRate"), ("power", "directPower"), ("cadence", cadence_key),
                      ("distance", "sumDistance"), ("speed", "directSpeed"), ("gap", "directGradeAdjustedSpeed")):
        if key in index:
            values = [r[index[key]] for r in rows]
            if any(values):
                stream[name] = [None if v is None else round(v, 1) for v in values]
    return stream


def import_laps(activity_id: str, sport: str) -> list[dict]:
    return parse_laps(client().get_activity_splits(activity_id), sport)


def import_stream(activity_id: str) -> dict | None:
    return parse_stream(client().get_activity_details(activity_id, maxchart=2000))


def parse_route(raw: dict) -> list[list]:
    """GPS-Punkte aus get_activity_details → [[Breite, Länge, Höhe, Meter]] (route.py); leer ohne GPS (Rolle, Becken)."""
    index = {m["key"]: m["metricsIndex"] for m in raw.get("metricDescriptors") or []}
    if not {"directLatitude", "directLongitude"} <= index.keys():
        return []
    keys = [index.get(k) for k in ("directLatitude", "directLongitude", "directElevation", "sumDistance")]
    return [[None if k is None else r["metrics"][k] for k in keys] for r in raw.get("activityDetailMetrics") or []]


def import_route(activity_id: str) -> list[list]:
    return parse_route(client().get_activity_details(activity_id, maxchart=2000))


def parse_profile(ftp_raw, lactate_raw: dict, zones_raw: list) -> dict:
    """Garmin-Antworten → Einstellungen (ftp, lthr_run, lthr_ride, threshold_pace, max_hr).

    Fehlende Werte fehlen im Ergebnis. CSS kommt separat (css_seconds), siehe main.refresh_settings_from_garmin.
    """
    out = {}
    ftp = (ftp_raw[0] if ftp_raw else {}) if isinstance(ftp_raw, list) else (ftp_raw or {})
    if ftp.get("functionalThresholdPower"):
        out["ftp"] = round(ftp["functionalThresholdPower"])
    lt = (lactate_raw or {}).get("speed_and_heart_rate") or {}
    zones = {z.get("sport"): z for z in zones_raw or []}
    if lt.get("heartRate"):
        out["lthr_run"] = int(lt["heartRate"])
    lthr_ride = lt.get("heartRateCycling") or (zones.get("CYCLING") or {}).get("lactateThresholdHeartRateUsed")
    if lthr_ride:
        out["lthr_ride"] = int(lthr_ride)
    if lt.get("speed"):
        out["threshold_pace"] = round(1000 / (lt["speed"] * 10))  # Garmin liefert die Schwelle in 10 m/s
    weight = ((lactate_raw or {}).get("power") or {}).get("weight")
    if weight:
        out["weight"] = round(float(weight), 1)
    max_hr = (zones.get("DEFAULT") or zones.get("RUNNING") or {}).get("maxHeartRateUsed")
    if max_hr:
        out["max_hr"] = int(max_hr)
    # Pulszonen der Uhr (Untergrenzen Z1–Z5, Methode) zum Vergleich mit den Zonen der App – Felder laut Antwort von
    # get_heart_rate_zones (zoneNFloor, trainingMethod); ohne sportartige Einstellung gilt DEFAULT
    watch = {}
    for sport, key in (("run", "RUNNING"), ("ride", "CYCLING")):
        z = zones.get(key) or zones.get("DEFAULT") or {}
        floors = [z.get(f"zone{i}Floor") for i in range(1, 6)]
        if all(floors):
            watch[sport] = {"floors": [int(f) for f in floors], "method": z.get("trainingMethod") or ""}
    if watch:
        out["watch_zones"] = watch
    return out


def import_profile() -> dict:
    """Aktuelle Rad-FTP, Laktatschwelle (Puls Lauf/Rad + Tempo) und Max-Puls aus Garmin Connect."""
    g = client()
    raw = {}
    for key, fetch in (("ftp_raw", g.get_cycling_ftp),
                       ("lactate_raw", lambda: g.get_lactate_threshold(latest=True)),
                       ("zones_raw", g.get_heart_rate_zones),
                       ("css_raw", g.get_critical_swim_speed)):
        try:
            raw[key] = fetch()
        except Exception:
            raw[key] = None  # einzelner Wert fehlt → die anderen trotzdem übernehmen
    css = css_seconds(raw.pop("css_raw"))
    return {**parse_profile(**raw), **({"css_garmin": css} if css else {})}


def import_wellness(day: str) -> dict:
    """Trainingsbereitschaft und HRV-Status des Tages (falls die Uhr sie liefert)."""
    g = client()
    out = {}
    try:
        readiness = g.get_training_readiness(day)
        if isinstance(readiness, list) and readiness:
            out["readiness"] = readiness[0].get("score")
    except Exception:
        pass
    try:
        hrv = g.get_hrv_data(day) or {}
        out["hrv_status"] = (hrv.get("hrvSummary") or {}).get("status")
    except Exception:
        pass
    return out


def parse_body(rhr, sleep, hrv, weight) -> dict[str, dict]:
    """Antworten der Tagesreihen → {Tag: {"resting_hr", "sleep" (Sekunden), "hrv" (ms, letzte Nacht), "weight" (kg)}}."""
    days: dict[str, dict] = {}

    def add(day, key, value) -> None:
        if day and value:
            days.setdefault(str(day)[:10], {})[key] = value

    for row in rhr or []:
        add(row.get("calendarDate"), "resting_hr", row.get("value"))
    for row in sleep or []:
        values = {**row, **(row.get("values") or {})}
        add(row.get("calendarDate"), "sleep", values.get("totalSleepTimeInSeconds") or values.get("sleepTimeSeconds"))
    for row in hrv or []:
        add(row.get("calendarDate"), "hrv", row.get("lastNightAvg"))
    for summary in (weight or {}).get("dailyWeightSummaries") or []:
        latest = summary.get("latestWeight") or next(iter(summary.get("allWeightMetrics") or []), {})
        grams = latest.get("weight")
        add(summary.get("summaryDate") or latest.get("calendarDate"), "weight", grams and round(grams / 1000, 1))
    return days


def import_body(settings: dict, start: date, end: date) -> dict[str, dict]:
    """Ruhepuls, Schlaf, HRV und Gewicht je Tag. Was die Uhr nicht misst, fehlt; ohne jede Antwort ist die Verbindung weg."""
    g, first, last = client(), start.isoformat(), end.isoformat()
    answers, errors = [], []
    for fetch in (lambda: g.get_rhr_daily(first, last), lambda: g.get_sleep_daily(first, last),
                  lambda: (g.get_hrv_data_range(first, last) or {}).get("hrvSummaries"), lambda: g.get_weigh_ins(first, last)):
        try:
            answers.append(fetch())
        except Exception as e:  # noqa: BLE001 – z. B. keine Waage
            answers.append(None)
            errors.append(e)
    if len(errors) == len(answers):
        raise errors[0]
    return parse_body(*answers)


# --- Kennzahlen, die Garmin selbst berechnet -------------------------------

TRAINING_STATUS_DE = {
    "PRODUCTIVE": "Produktiv", "MAINTAINING": "Erhaltend", "RECOVERY": "Erholung", "UNPRODUCTIVE": "Unproduktiv",
    "DETRAINING": "Leistungsabbau", "OVERREACHING": "Überlastung", "PEAKING": "Höchstform",
    "STRAINED": "Angespannt", "NO": "Kein Status",
}


def css_seconds(raw: dict) -> dict | None:
    """Garmin-CSS (mm/s) → {"css": Sekunden pro 100 m, "at": Messzeitpunkt}."""
    speed = (raw or {}).get("criticalSwimSpeed")
    if not speed:
        return None
    return {"css": round(100 / (speed / 1000)), "at": raw.get("measurementTimestampLocal", "")}


def _vo2(entry: dict, key: str):
    return ((entry or {}).get(key) or {}).get("vo2MaxPreciseValue")


def import_metrics(today: date) -> dict:
    """Kennzahlen für die Analyse-Seite. Fehlt ein Wert, bleibt er None (Garmin liefert nicht alles für jeden)."""
    g = client()
    t, ago90, ago365 = today.isoformat(), (today - timedelta(days=90)).isoformat(), (today - timedelta(days=365)).isoformat()

    def safe(fn):
        try:
            return fn()
        except Exception:
            return None

    out = {}
    status = safe(lambda: g.get_training_status(t)) or {}
    latest = next(iter(((status.get("mostRecentTrainingStatus") or {}).get("latestTrainingStatusData") or {}).values()), {})
    acute = latest.get("acuteTrainingLoadDTO") or {}
    phrase = (latest.get("trainingStatusFeedbackPhrase") or "").split("_")[0]
    out["training_status"] = {
        "label": TRAINING_STATUS_DE.get(phrase, phrase.title() or None),
        "acute_load": acute.get("dailyTrainingLoadAcute"), "chronic_load": acute.get("dailyTrainingLoadChronic"),
        "ratio": acute.get("dailyAcuteChronicWorkloadRatio"), "ratio_status": acute.get("acwrStatus"),
    } if latest else None
    vo2 = status.get("mostRecentVO2Max") or {}
    out["vo2max"] = {"run": _vo2(vo2, "generic"), "ride": _vo2(vo2, "cycling")}
    out["vo2max_series"] = [
        {"date": (e.get("generic") or e.get("cycling") or {}).get("calendarDate"),
         "run": _vo2(e, "generic"), "ride": _vo2(e, "cycling")}
        for e in safe(lambda: g.get_max_metrics_range(ago90, t)) or [] if isinstance(e, dict)
    ]
    heat = safe(lambda: g.get_heat_altitude_acclimation(t)) or {}
    out["heat_acclimation"] = heat.get("heatAcclimationPercentage")
    endurance = safe(lambda: g.get_endurance_score(ago90, t)) or {}
    series = [{"date": d, "value": v.get("groupAverage")} for d, v in sorted((endurance.get("groupMap") or {}).items())]
    out["endurance"] = {"current": series[-1]["value"], "series": series} if series else None
    pred = safe(g.get_race_predictions) or {}
    out["race_predictions"] = {k: pred.get(f"time{k}") for k in ("5K", "10K", "HalfMarathon", "Marathon")} if pred else None
    ftp = safe(lambda: g.get_functional_threshold_power_range(ago365, t, sport="CYCLING")) or []
    out["ftp_series"] = [{"date": e["from"], "value": e["value"]} for e in ftp if isinstance(e, dict) and e.get("value")]
    out["css"] = css_seconds(safe(lambda: g.get_critical_swim_speed(t)))
    return out
