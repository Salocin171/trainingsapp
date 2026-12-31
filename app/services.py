"""Abläufe, die Datenbank, Fachlogik und Übertragung an Geräte verbinden.

Schichten der App:
    routes/    HTTP: Eingaben prüfen (schemas.py), Statuscodes, Antworten
    services   dieses Modul: holt Daten aus db, ruft die Fachmodule auf, sendet an sync/
    Fachmodule reine Funktionen ohne Datenbank (compliance, recommend, periodization, volume, nutrition …)
    db / sync  Speicher (SQLite) bzw. Anbindungen (Garmin, intervals.icu, Zwift, Kalender)

Services kennen kein HTTP. Erwartbare Fehler werfen sie als ServiceError (→ 400) oder ExternalError (→ 502).
"""
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import date, datetime, timedelta
from threading import Lock

from . import (activity_files, analysis, availability, compliance, conflicts, db, duplicates, feedback, illness,
               insights, laps, library, nutrition, periodization, plan_import, plan_prompt, recommend, reports, route,
               strength, templates, volume, zones)
from .load import compute_series, daily_tss
from .sync import TARGETS, available, supports
from .sync import status as sync_status
from .workouts import SPORTS, estimate_tss, flatten, lthr_for, summarize, with_distances

log = logging.getLogger(__name__)

GARMIN_METRICS_MAX_AGE = timedelta(hours=6)
HISTORY_DAYS = 180  # so weit zurück zählen Aktivitäten für Vorschläge und Rückmeldungen
# CTL einschwingen: Mit 180 Tagen fehlten noch ~1,4 % des damaligen Werts (bei CTL 60 knapp 1 Punkt, die Analyse mit
# ganzer Historie zeigte deshalb einen anderen Wert als die Seitenleiste). Nach 400 Tagen bleibt < 0,01 %.
TSS_HISTORY_DAYS = 400


class ServiceError(Exception):
    """Ungültige Anfrage, z. B. unbekanntes Ziel oder fehlerhafter Plan."""


class ExternalError(Exception):
    """Ein externer Dienst (Garmin, intervals.icu, Kalender-App) hat nicht wie erwartet geantwortet."""


def connected(settings: dict | None = None) -> dict:
    return sync_status(settings or db.get_settings())


# --- Workouts speichern, übertragen, löschen ---------------------------------

def _on_devices(names, action) -> tuple[dict, dict]:
    """action(Ziel) für alle Ziele gleichzeitig, gewartet wird nur auf das langsamste. Fehler pro Ziel sammeln statt
    abzubrechen → ({Ziel: Ergebnis}, {Ziel: Fehler})."""
    done, errors = {}, {}
    with ThreadPoolExecutor() as pool:  # Kontext mitgeben: online steht darin der Nutzer
        jobs = {name: pool.submit(copy_context().run, action, name) for name in dict.fromkeys(names)}
    for name, job in jobs.items():
        try:
            done[name] = job.result()
        except Exception as e:  # noqa: BLE001 – Fehlermeldung geht an die Oberfläche
            errors[name] = str(e)
    return done, errors


def sync_workout(workout: dict, targets: list[str], settings: dict | None = None) -> dict:
    """An die gewünschten Ziele senden. Bei Krankheit wird nur gemerkt, wohin das Workout soll (paused); update_devices
    holt es nach."""
    if _current_illness():
        saved = db.save_workout({**workout, "paused": sorted({*(workout.get("paused") or []), *targets})})
        return {"workout": summarize(saved), "errors": {}, "warnings": [PAUSED]}
    settings = settings or db.get_settings()

    def push(name: str) -> dict:
        if not available(name):
            raise ServiceError("gibt es in der Online-Version nicht")
        return TARGETS[name].push(workout, settings)

    sent, errors = _on_devices(targets, push)
    waiting = [t for t in workout.get("paused") or [] if t not in targets or t in errors]
    saved = db.save_workout({**{k: v for k, v in workout.items() if k != "paused"},
                             "sync": {**(workout.get("sync") or {}), **sent}, **({"paused": waiting} if waiting else {})})
    return {"workout": summarize(saved), "errors": errors, **_sync_warnings(saved, targets, settings)}


ZWIFT_FTP_NOTICE_DAYS = 14  # so lange nach einer FTP-Änderung an Zwift erinnern


def _sync_warnings(workout: dict, targets, settings: dict | None = None) -> dict:
    """Hinweise beim Senden: Kraft-Übungen, die Garmin nur als Notiz kennt; Zwift und intervals.icu rechnen die Prozente
    mit ihren eigenen Schwellen – weichen die ab, stimmen Watt bzw. Tempo auf dem Gerät nicht."""
    settings = settings or db.get_settings()
    warnings = []
    unknown = TARGETS["garmin"].unmatched(workout) if "garmin" in targets else []
    if unknown:
        warnings.append(f"Garmin kennt diese Übungen nicht, auf der Uhr stehen sie nur als Notiz: {', '.join(unknown)}")
    changed = (settings.get("threshold_meta") or {}).get("ftp", {}).get("date") or ""
    if "zwift" in targets and settings.get("ftp") and changed >= (date.today() - timedelta(days=ZWIFT_FTP_NOTICE_DAYS)).isoformat():
        warnings.append(f"Neue FTP seit {date.fromisoformat(changed):%d.%m.}: in Zwift ebenfalls {settings['ftp']} W eintragen – "
                        "Zwift rechnet die Prozente der Datei mit seiner eigenen FTP.")
    if "zwift" in targets and any(s.get("distance") for s in flatten(workout.get("steps", []))):
        warnings.append("Zwift kennt in Workouts nur Zeiten: Schritte mit Strecke laufen dort so lange, wie die App schätzt.")
    if "intervals" in targets:
        seen = settings.get("intervals_seen") or {}
        differ = [f"{zones.THRESHOLD_LABELS[k]} {zones.fmt_threshold(k, v)} (App: {zones.fmt_threshold(k, settings[k])})"
                  for k, v in seen.items() if settings.get(k) and v and v != settings[k]]
        if differ:
            warnings.append(f"intervals.icu rechnet mit anderen Schwellen: {', '.join(differ)}. Dort angleichen, sonst stimmen "
                            "Watt bzw. Tempo auf dem Gerät nicht.")
    return {"warnings": warnings} if warnings else {}


def store_workout(data: dict, settings: dict | None = None, chosen: list[str] | None = None) -> dict:
    """Workout speichern. Bereits übertragene Ziele aktuell halten, sonst Auto-Sync – nur wo der Sport passt
    und das Ziel eingerichtet ist (sonst käme bei jedem Speichern ein Fehler, z. B. ohne intervals.icu-Schlüssel).
    chosen: im Editor angehakte Ziele, sie ersetzen den Auto-Sync; was dort abgewählt ist, verschwindet vom Gerät."""
    settings = settings or db.get_settings()
    workout, errors = db.save_workout(with_distances(data, settings)), {}
    ready, wanted = connected(settings), set(settings["auto_sync"] if chosen is None else chosen)
    if chosen is not None:
        off = {k: v for k, v in (workout.get("sync") or {}).items() if k not in wanted}
        rest, errors = _withdraw({**workout, "sync": off})
        workout = db.save_workout({**workout, "sync": {**{k: v for k, v in (workout.get("sync") or {}).items() if k in wanted}, **rest["sync"]},
                                   **({"paused": [t for t in workout["paused"] if t in wanted]} if workout.get("paused") else {})})
    # auch bereits übertragene Ziele nur, wenn sie die Sportart (noch) verstehen – z. B. Laufen nicht mehr an Zwift
    targets = sorted(t for t in ((workout.get("sync") or {}).keys() - errors.keys()) | {t for t in wanted if ready.get(t)}
                     if supports(t, workout.get("sport")))
    if workout.get("status") == "done" or not targets:
        return {"workout": summarize(workout), "errors": errors}
    res = sync_workout(workout, targets, settings)
    return {**res, "errors": {**errors, **res["errors"]}}


def remove_workout(workout: dict) -> dict:
    """Workout löschen, auch auf den Geräten. Liefert Fehler pro Ziel."""
    # online: alte Zwift-/Kalender-Einträge überspringen
    _, errors = _on_devices(filter(available, workout.get("sync") or {}), lambda name: TARGETS[name].remove(workout))
    db.delete_workout(workout["id"])
    return errors


def _store_all(workouts: list[dict]) -> dict:
    """Neue Workouts speichern (Auto-Sync wie bei jedem neuen Workout) → {"workouts", "errors"}."""
    settings, saved, errors = db.get_settings(), [], []
    for w in workouts:
        res = store_workout(w, settings)
        saved.append(res["workout"])
        errors += [f"{w['date']} {w.get('name', '')}: {k}: {v}" for k, v in res["errors"].items()]
    return {"workouts": saved, "errors": errors}


def copy_workout(workout: dict, dates: list[str]) -> dict:
    """Workout auf andere Tage kopieren – nur der Inhalt, ohne Sync-Infos, Status und Feedback."""
    if len(dates) > library.MAX_COPIES:
        raise ServiceError(f"Höchstens {library.MAX_COPIES} Kopien auf einmal")
    return _store_all([library.copy_to(workout, d) for d in dates])


def copy_week(source: date, target: date) -> dict:
    """Alle Workouts einer Woche (Mo–So) in eine andere Woche kopieren, je auf denselben Wochentag."""
    start = library.week_start(source)
    if start == library.week_start(target):
        raise ServiceError("Ziel ist dieselbe Woche – wähle eine andere Woche")
    workouts = db.list_workouts(start.isoformat(), (start + timedelta(days=6)).isoformat())
    if not workouts:
        raise ServiceError("In dieser Woche steht nichts, was sich kopieren ließe")
    return _store_all(library.shift_week(workouts, source, target))


def add_to_library(workout: dict, name: str = "", item_id: int | None = None) -> dict:
    """Als eigene Vorlage speichern: neu, mit item_id eine vorhandene ändern. Gibt es dieselbe schon, bleibt es bei der."""
    item = library.as_template(workout, name)
    if not item.get("sport"):
        raise ServiceError("Workout ohne Sportart lässt sich nicht speichern")
    if item_id:
        remove_from_library(item_id, keep=True)
        return db.save_library({**item, "id": item_id})
    return next((x for x in db.list_library() if library.as_template(x) == item), None) or db.save_library(item)


def remove_from_library(item_id: int, keep: bool = False) -> None:
    """Eigene Vorlage löschen samt gleichen Kopien, die ältere Versionen doppelt anlegten. keep: nur die Kopien."""
    items = db.list_library()
    item = next((x for x in items if x["id"] == item_id), None)
    if not item:
        raise LookupError("Diese Vorlage gibt es nicht (mehr).")
    for x in items:
        if library.as_template(x) == library.as_template(item) and not (keep and x["id"] == item_id):
            db.delete_library(x["id"])


def apply_library(item: dict, day: str) -> dict:
    """Bibliotheks-Workout an einem Tag einplanen."""
    return store_workout(library.copy_to(item, day))


def bulk_sync(target: str, days: int, resend: bool) -> dict:
    """Alle geplanten, noch nicht übertragenen Workouts ab heute an ein Ziel senden (z. B. nach der Einrichtung)."""
    if target not in TARGETS:
        raise ServiceError(f"Unbekanntes Ziel: {target}")
    if _current_illness():
        raise ServiceError(PAUSED)
    today = date.today()
    settings = db.get_settings()
    pending = [w for w in db.list_workouts(today.isoformat(), (today + timedelta(days=days)).isoformat())
               if w.get("status") != "done" and (resend or target not in (w.get("sync") or {}))
               and supports(target, w.get("sport"))]
    errors = []
    for w in pending:
        errors += [f"{w['date']} {w['name']}: {e}" for e in sync_workout(w, [target], settings)["errors"].values()]
    return {"sent": len(pending) - len(errors), "errors": errors}


def workout_details(workout: dict) -> dict:
    return {**summarize(workout), "nutrition": nutrition.for_workout(workout, db.get_settings(), db.list_workouts)}


def nutrition_plan(workout: dict) -> dict:
    return nutrition.for_workout(workout, db.get_settings(), db.list_workouts)


# --- Kalender ----------------------------------------------------------------

def calendar(start: str, end: str) -> dict:
    """Workouts mit Compliance und Konflikten, Aktivitäten mit Zuordnung, Wettkämpfe und Wocheninfo (Blöcke)."""
    today = date.today()
    settings = db.get_settings()
    b_c_races = db.list_races()
    workouts = db.list_workouts(start, end)
    activities = db.list_activities(start, end)
    rating, unplanned, links = compliance.evaluate(workouts, activities, today, settings)
    clash = {c["workout_id"]: c for c in conflicts.check(workouts, conflicts.race_list(settings, b_c_races), today,
                                                         recommend.has_sport(settings, "ride"))}
    races = [{"name": settings["goal_name"] or "Wettkampf", "date": settings["goal_date"], "priority": "A"}] \
        if settings.get("goal_date") else []
    races += b_c_races
    today_iso = today.isoformat()
    return {
        "illnesses": [_illness_brief(i) for i in db.list_illnesses() if i["start"] <= end and (i["end"] or today_iso) >= start],
        "workouts": [{**summarize(w), "compliance": rating.get(w["id"]),
                      "conflict": {k: clash[w["id"]][k] for k in ("phase", "problem", "race")} if w["id"] in clash else None}
                     for w in workouts],
        "activities": [{**a, "unplanned": a["id"] in unplanned, "plan": links.get(a["id"])} for a in activities],
        "races": [r for r in races if start <= r["date"] <= end],
        "weeks": periodization.calendar_weeks(settings, date.fromisoformat(start),
                                              date.fromisoformat(end) - timedelta(days=1)),
    }


def save_activity_feedback(activity_id: str, values: dict) -> None:
    """RPE / Befinden / Notiz speichern; eine Zuordnung zum Plan (plan_link) bleibt erhalten, der eigene Name auch, wenn
    keiner mitkommt (None). Leerer Name = wieder der aus Garmin bzw. der Datei."""
    keep = {"plan_link"} | ({"name"} if values.get("name") is None else set())
    kept = {k: v for k, v in db.get_feedback(activity_id).items() if k in keep}
    db.save_feedback(activity_id, kept | {k: v for k, v in values.items() if v not in (None, "")})


def _planned_for(activity: dict, settings: dict) -> dict | None:
    """Geplantes Workout, dem die Aktivität zugeordnet ist (automatisch oder von Hand), sonst None."""
    day = activity["date"]
    workouts = db.list_workouts(day, day)
    _, _, links = compliance.evaluate(workouts, db.list_activities(day, day), date.today(), settings)
    link = links.get(activity["id"])
    return next((w for w in workouts if link and w["id"] == link["workout_id"]), None)


def activity_laps(activity_id: str) -> dict:
    """Abschnitte (Zwischenzeiten, Puls, Pace/Leistung je Intervall) einer Aktivität, siehe laps.py.

    Runden und Verlauf kommen beim ersten Öffnen von Garmin und bleiben im Zwischenspeicher – eine erledigte
    Aktivität ändert sich nicht mehr."""
    activity = db.get_activity(activity_id)
    if not activity:
        raise LookupError("Aktivität nicht gefunden")
    source, _, raw_id = activity_id.partition(":")
    if source not in ("garmin", "file"):
        return {"source": "none", "message": "Abschnitte gibt es nur für Aktivitäten von Garmin und aus Dateien."}
    settings = db.get_settings()
    key = f"laps:{activity_id}"
    cached = db.get_cache(key)
    data = cached[1] if cached else {}
    garmin = TARGETS["garmin"]
    if "laps" not in data:
        if source == "file":  # vor diesem Stand hochgeladen
            return {"source": "none", "message": "Von dieser Datei fehlen die Runden. Lade sie unter „Aktivitäten“ noch einmal hoch, "
                                                 "dann stehen sie hier."}
        if not garmin.is_connected():
            return {"source": "none", "message": "Garmin ist nicht verbunden – Abschnitte lassen sich nicht laden."}
        try:
            data["laps"] = garmin.import_laps(raw_id, activity["sport"])
        except Exception as e:  # noqa: BLE001
            raise ExternalError(f"Runden von Garmin nicht abrufbar: {e}") from e
        db.set_cache(key, datetime.now().isoformat(timespec="minutes"), data)
    workout = _planned_for(activity, settings)
    by_plan = workout and activity["sport"] in laps.PLAN_CUT_SPORTS
    by_distance = len(data["laps"]) <= 1 and activity["sport"] in laps.SPLIT_METERS
    if source == "garmin" and (by_plan or by_distance) and "stream" not in data and garmin.is_connected():
        try:  # nur nötig, wenn geschnitten wird: nach Plan (Rolle ohne Workout auf der Uhr) oder nach Strecke (ohne Runden)
            data["stream"] = garmin.import_stream(raw_id)
            db.set_cache(key, datetime.now().isoformat(timespec="minutes"), data)
        except Exception:  # noqa: BLE001 – dann eben nur die Runden
            pass
    # Ziele mit der FTP vom Tag der Einheit (Garmin-Verlauf), nicht der heutigen
    metrics = db.get_cache("garmin_metrics")
    history = [{"date": e["date"], "watts": e["value"]} for e in ((metrics or (None, {}))[1] or {}).get("ftp_series") or []]
    if history:
        settings = {**settings, "ftp": analysis.ftp_on(activity["date"], history + [
            {"date": date.today().isoformat(), "watts": settings["ftp"]}])}
    return laps.build(activity, data["laps"], data.get("stream"), workout, settings)


def activity_route(activity_id: str) -> dict:
    """Strecke einer Aktivität als GPS-Punkte (route.py): von Garmin beim ersten Öffnen, aus Dateien beim Hochladen."""
    activity = db.get_activity(activity_id)
    if not activity:
        raise LookupError("Aktivität nicht gefunden")
    key, (source, _, raw_id) = f"route:{activity_id}", activity_id.partition(":")
    if cached := db.get_cache(key):
        return {"points": cached[1]}
    if source != "garmin" or activity["metrics"].get("indoor") or not TARGETS["garmin"].is_connected():
        return {"points": []}
    try:
        points = route.simplify(TARGETS["garmin"].import_route(raw_id))
    except Exception as e:  # noqa: BLE001
        raise ExternalError(f"Strecke von Garmin nicht abrufbar: {e}") from e
    db.set_cache(key, datetime.now().isoformat(timespec="minutes"), points)
    return {"points": points}


def link_activity(activity_id: str, workout_id: int | None) -> None:
    """Zuordnung Aktivität ↔ Workout von Hand: None = automatisch, 0 = gehört zu keinem Workout."""
    data = {k: v for k, v in db.get_feedback(activity_id).items() if k != "plan_link"}
    db.save_feedback(activity_id, data if workout_id is None else {**data, "plan_link": workout_id})


# --- Belastung & Empfehlungen ------------------------------------------------

def load_context(today: date) -> tuple[list[dict], dict[str, float]]:
    """Aktivitäten der letzten Monate und TSS pro Tag (inkl. von Hand als erledigt markierter Workouts)."""
    tss_start = (today - timedelta(days=TSS_HISTORY_DAYS)).isoformat()
    long_history = db.list_activities(tss_start, today.isoformat())
    tss = daily_tss(long_history, db.list_workouts(tss_start, today.isoformat()))
    history_start = (today - timedelta(days=HISTORY_DAYS)).isoformat()
    return [a for a in long_history if a["date"] >= history_start], tss


def _ctl_yesterday(tss: dict[str, float], today: date) -> dict | None:
    yesterday = today - timedelta(days=1)
    return compute_series(tss, yesterday, yesterday)[-1] if tss else None


def load_series(days: int) -> list[dict]:
    today = date.today()
    _, tss = load_context(today)
    return compute_series(tss, today - timedelta(days=days), today)


def _ease(days: list[dict], workouts: list[dict], ill: dict) -> list[dict]:
    """Vorschläge an den Wiedereinstieg nach einer Krankheit anpassen (illness.comeback)."""
    suggested = [d["workout"] for d in days if d.get("workout")]
    changes = {id(old): new for old, new in illness.comeback([*workouts, *suggested], ill["end"], ill["easy_until"])}
    out = []
    for d in days:
        w = d.get("workout")
        if id(w) not in changes:
            out.append(d)
        elif new := changes[id(w)]:
            new["name"] = new["name"].split(" (statt ")[0]
            out.append({**d, "kind": new["template"], "workout": new, "tss": estimate_tss(new),
                        "reasons": ["Wiedereinstieg nach der Krankheit: kurz und locker"]})
    return out


def lifts(today: date | None = None) -> list[dict]:
    """Verlauf der Gewichte (strength.lifts) aus erledigten Kraft-Einheiten, auch solchen, die eine Aktivität erledigt hat;
    dann zählt deren Anstrengung, falls das Workout keine hat."""
    today = today or date.today()
    mine = [w for w in db.list_workouts("0000-01-01", today.isoformat()) if w.get("sport") == "strength"]
    if not any(isinstance(e, dict) and e.get("weight") for w in mine for e in (w.get("circuit") or {}).get("exercises") or []):
        return []
    activities = [a for a in db.list_activities(mine[0]["date"], today.isoformat()) if a["sport"] == "strength"]
    settings = db.get_settings()
    links = compliance.evaluate(mine, activities, today, settings)[2]
    rpe = {links[a["id"]]["workout_id"]: a["feedback"].get("rpe") for a in activities if a["id"] in links}
    done = [w for w in compliance.mark_matched(mine, activities, today, settings) if w.get("status") == "done"]
    return strength.lifts([{**w, "rpe": rpe.get(w["id"])} if w.get("rpe") is None else w for w in done])


def build_template(kind: str, sport: str, minutes: int) -> dict:
    """Vorlage für den Editor, Kraft mit den Gewichten vom letzten Mal."""
    workout = templates.build(kind, sport, minutes, db.get_settings())
    if workout["sport"] == "strength":
        workout["circuit"] = strength.fill(workout["circuit"], lifts())[0]
    return workout


def _with_weights(days: list[dict], settings: dict) -> list[dict]:
    """Kraft-Vorschläge mit den Gewichten vom letzten Mal, in Belastungswochen gesteigert, wenn es leicht genug war."""
    if not any(d.get("sport") == "strength" for d in days):
        return days
    history = lifts()
    for d in days:
        if d.get("sport") == "strength" and d.get("workout", {}).get("circuit"):
            recovery = periodization.week_info(settings, date.fromisoformat(d["date"]))["recovery"]
            d["workout"]["circuit"], raised = strength.fill(d["workout"]["circuit"], history, not recovery)
            if raised:
                d["reasons"].append("Mehr Gewicht, die letzten zwei Einheiten waren leicht genug: " + ", ".join(raised))
    return days


def recommendations(horizon: int) -> dict:
    today = date.today()
    settings = db.get_settings()
    activities, tss = load_context(today)
    full_series = compute_series(tss, today - timedelta(days=60), today)
    # Startzustand = Ende von gestern; heute Erledigtes wird in plan_days mitgezählt.
    state = {"ctl": 0.0, "atl": 0.0, "today_tss": tss.get(today.isoformat(), 0.0)}
    if (yesterday := _ctl_yesterday(tss, today)):
        state.update(ctl=yesterday["ctl"], atl=yesterday["atl"])
    # Workouts der ganzen betroffenen Wochen, damit die Wochenstunden richtig verteilt werden
    last_week_end = periodization.monday(today + timedelta(days=horizon - 1)) + timedelta(days=6)
    workouts = compliance.mark_matched(
        db.list_workouts(periodization.monday(today).isoformat(), last_week_end.isoformat()), activities, today, settings)
    wellness = db.get_wellness(today.isoformat())
    recent_workouts = db.list_workouts((today - timedelta(days=21)).isoformat(), today.isoformat())
    fb = feedback.evaluate(feedback.entries(recent_workouts, activities), state["ctl"] - state["atl"], state["ctl"], today)
    fb["hints"] += feedback.threshold_hints(activities, settings, today)
    races = db.list_races()
    month_ago = (today - timedelta(days=28)).isoformat()
    hard = volume.hard_ids([a for a in activities if a["date"] >= month_ago],
                           db.list_workouts(month_ago, today.isoformat()), today, settings)
    ill = illness_status()
    # Vorschläge abgeschaltet (Einstellung "suggestions") oder krank: Zustand, Block und Warnungen bleiben
    days = recommend.plan_days(settings, today, state, workouts, activities, wellness, horizon, fb, races) \
        if settings.get("suggestions", True) and not ill["current"] else []
    if ill["easy"]:
        days = _ease(days, workouts, ill["easy"])
    return {
        "status": {**recommend.analyze(full_series, activities, wellness, settings, today, fb, races, hard), "illness": ill},
        "days": _with_weights(days, settings),
        "suggestions": bool(settings.get("suggestions", True)),
    }


# --- Krankheit (Regeln für den Wiedereinstieg: illness.py) -------------------

PAUSED = "Du bist krankgemeldet: An die Geräte geht das erst, wenn du wieder gesund bist."
_device_lock = Lock()  # zwei offene Fenster sollen nichts doppelt senden. shortcut: ein Schloss für alle, bei vielen Online-Nutzern je Nutzer
DEVICE_SECONDS = 6  # so lange arbeitet ein Aufruf von update_devices, danach zeigt die Oberfläche den Stand


def _current_illness() -> dict | None:
    return next((i for i in db.list_illnesses() if not i["end"]), None)


def _illness(illness_id: int) -> dict:
    found = next((i for i in db.list_illnesses() if i["id"] == illness_id), None)
    if not found:
        raise LookupError("Diese Krankheit gibt es nicht (mehr).")
    return found


def _illness_brief(ill: dict) -> dict:
    last = ill["end"] or date.today().isoformat()
    return {**{k: ill.get(k) for k in ("id", "start", "end", "fever", "easy_until")}, "removed": len(ill["removed"]),
            "days": (date.fromisoformat(last) - date.fromisoformat(ill["start"])).days + 1}


def illness_status() -> dict:
    """current: laufende Krankheit, ask: heute noch nicht gefragt, easy: Wiedereinstieg mit den Minuten für heute,
    jobs: so viele Trainings sind auf den Geräten noch nicht auf diesem Stand (update_devices)."""
    today = date.today().isoformat()
    ill = _current_illness()
    after = None if ill else next((i for i in db.list_illnesses() if i["end"] < today <= (i.get("easy_until") or "")), None)
    return {"current": _illness_brief(ill) if ill else None, "ask": bool(ill) and ill["asked"] < today,
            "easy": {**_illness_brief(after), "minutes": illness.limit(after["end"], today)} if after else None,
            "jobs": len(_device_jobs())}


def illnesses() -> list[dict]:
    """Alle eingetragenen Krankheiten, neueste zuerst."""
    return [_illness_brief(i) for i in reversed(db.list_illnesses())]


def _take_off(ill: dict, last: str) -> dict:
    """Nicht erledigte Trainings der Krankheitstage bis last aus dem Plan nehmen. Sie bleiben in removed: So lässt sich eine
    Krankmeldung zurücknehmen, und update_devices weiß, was auf den Geräten noch weg muss."""
    workouts = compliance.mark_matched(db.list_workouts(ill["start"], last), db.list_activities(ill["start"], last),
                                       date.today(), db.get_settings())
    gone = [w for w in workouts if w.get("status") != "done"]
    ill = db.save_illness({**ill, "removed": [*ill["removed"], *gone]})
    for w in gone:
        db.delete_workout(w["id"])
    return ill


def _put_back(ill: dict, after: str = "") -> dict:
    """Herausgenommene Trainings mit Datum nach `after` wieder einplanen; fürs Wiedereinsteigen gekürzte bekommen ihren
    alten Inhalt zurück."""
    for w in (w for w in ill["removed"] if w["date"] > after):
        shortened = db.get_workout(w.get("replaced_by") or 0)
        w = {k: v for k, v in w.items() if k not in ("id", "replaced_by")}
        if shortened:
            w |= {"id": shortened["id"], "sync": shortened.get("sync") or {}}
        db.save_workout(w)
    return db.save_illness({**ill, "removed": [w for w in ill["removed"] if w["date"] <= after]})


def report_illness(start: str, end: str | None, fever: bool, easy: bool) -> dict:
    """Krank seit start; mit end (letzter Krankheitstag) gleich als überstanden eintragen."""
    today = date.today().isoformat()
    if start > today:
        raise ServiceError("Der Beginn liegt in der Zukunft.")
    if any(start <= (i["end"] or "9999") and (end or "9999") >= i["start"] for i in db.list_illnesses()):
        raise ServiceError("Für diese Tage ist schon eine Krankheit eingetragen.")
    _check_end(start, end)
    ill = db.save_illness({"start": start, "end": None, "fever": False, "asked": today, "easy_until": "", "removed": []})
    if end:
        return recover(ill["id"], end, fever, easy)
    ill = _take_off(ill, today)
    return {**illness_status(), "removed": len(ill["removed"]), "eased": 0}


def _check_end(start: str, end: str | None) -> None:
    if end and not start <= end <= date.today().isoformat():
        raise ServiceError("Der letzte Krankheitstag muss zwischen Beginn und heute liegen.")


def still_ill(illness_id: int) -> dict:
    """Noch krank: Auch die Trainings bis heute fallen weg, morgen fragt die App wieder."""
    ill, today = _illness(illness_id), date.today().isoformat()
    if ill["end"]:
        raise ServiceError("Diese Krankheit ist schon beendet.")
    before = len(ill["removed"])
    ill = db.save_illness({**_take_off(ill, today), "asked": today})
    return {**illness_status(), "removed": len(ill["removed"]) - before, "eased": 0}


def recover(illness_id: int, end: str, fever: bool, easy: bool) -> dict:
    """Wieder gesund, end = letzter Krankheitstag. easy: harte und lange Trainings der ersten Tage kürzen oder streichen,
    nach Fieber oder Gliederschmerzen (fever) länger."""
    ill = _illness(illness_id)
    _check_end(ill["start"], end)
    ill = _take_off(_put_back(ill, end), end)
    gone, changes = len(ill["removed"]), []
    if easy:
        ill["easy_until"] = illness.easy_until(ill["start"], end, fever)
        today = date.today()
        coming = compliance.mark_matched(db.list_workouts(today.isoformat(), ill["easy_until"]),
                                         db.list_activities(today.isoformat(), today.isoformat()), today, db.get_settings())
        changes = illness.comeback(coming, end, ill["easy_until"])
    for old, new in changes:
        if new:  # auf den Geräten steht noch die alte Fassung oder nichts: neu senden
            targets = sorted({*(old.get("paused") or []), *(old.get("sync") or {})})
            ill["removed"].append({**old, "sync": {}, "paused": targets, "replaced_by": old["id"]})
        else:
            ill["removed"].append(old)
    ill = db.save_illness({**ill, "end": end, "fever": fever})
    for old, new in changes:
        if new:
            db.save_workout({**new, "paused": sorted({*(old.get("paused") or []), *(old.get("sync") or {})})})
        else:
            db.delete_workout(old["id"])
    return {**illness_status(), "removed": gone, "eased": len(changes)}


def delete_illness(illness_id: int) -> dict:
    """Krankmeldung zurücknehmen: Alles steht wieder im Plan wie vorher."""
    ill = _illness(illness_id)
    back = len(ill["removed"])
    _put_back(ill)
    db.delete_illness(illness_id)
    return {**illness_status(), "back": back}


def _device_jobs() -> list[tuple[str, dict, dict | None]]:
    """Was auf den Geräten noch nicht zum Plan passt: ("remove" | "send", Workout, Krankheit bei herausgenommenen)."""
    ill = _current_illness()
    jobs = [("remove", w, i) for i in db.list_illnesses() for w in i["removed"] if w.get("sync")]
    for w in db.list_workouts(date.today().isoformat(), "9999-12-31"):
        if w.get("status") != "done" and w.get("sync" if ill else "paused"):
            jobs.append(("remove" if ill else "send", w, None))
    return jobs


def _withdraw(workout: dict) -> tuple[dict, dict]:
    """Von allen Geräten nehmen und merken, wohin es wieder soll (paused) → (Workout, Fehler je Ziel)."""
    synced = workout.get("sync") or {}
    reachable = [name for name in synced if available(name)]
    _, errors = _on_devices(reachable, lambda name: TARGETS[name].remove(workout))
    # was scheitert, bleibt in sync und kommt beim nächsten Mal wieder dran
    return {**workout, "sync": {name: synced[name] for name in errors},
            "paused": sorted({*(workout.get("paused") or []), *reachable})}, errors


def update_devices(skip: int = 0) -> dict:
    """Geräte an den Plan angleichen: bei Krankheit abräumen, danach wieder senden. Arbeitet nur ein paar Sekunden; die
    Oberfläche ruft es auf, bis nichts mehr übrig ist, und beim nächsten Öffnen geht es weiter. skip: so viele sind schon
    gescheitert (sie bleiben vorn stehen) → {"left", "failed", "errors"}."""
    failed, done, errors = 0, 0, []
    with _device_lock:
        deadline, jobs = time.monotonic() + DEVICE_SECONDS, _device_jobs()[skip:]
        for action, w, ill in jobs:
            if done and time.monotonic() > deadline:
                break
            if action == "send":
                problems = sync_workout(w, w["paused"])["errors"]
            else:
                changed, problems = _withdraw(w)
                if ill:
                    ill = _illness(ill["id"])
                    db.save_illness({**ill, "removed": [changed if x == w else x for x in ill["removed"]]})
                else:
                    db.save_workout(changed)
            done, failed = done + 1, failed + bool(problems)
            errors += [f"{w['date']} {w.get('name', '')}: {k}: {v}" for k, v in problems.items()]
    return {"left": len(jobs) - done, "failed": skip + failed, "errors": errors}


# --- Konflikte geplanter Workouts mit Wettkämpfen ----------------------------

def current_conflicts() -> list[dict]:
    today = date.today()
    settings = db.get_settings()
    race_list = conflicts.race_list(settings, db.list_races())
    if not race_list:
        return []
    last = max(date.fromisoformat(r["date"]) for r in race_list) + timedelta(days=30)  # inkl. Erholung danach
    return conflicts.check(db.list_workouts(today.isoformat(), last.isoformat()), race_list, today,
                           recommend.has_sport(settings, "ride"))


def apply_conflicts(workout_ids: list[int]) -> dict:
    """Vorschläge für die gewählten Workouts übernehmen (neu geprüft, damit nichts Veraltetes geändert wird)."""
    applied, errors = [], []
    settings = db.get_settings()
    for c in current_conflicts():
        if c["workout_id"] not in workout_ids:
            continue
        if c["action"] == "delete":
            errors += [f"{c['date']} {c['name']} ({k}): {v}" for k, v in remove_workout(db.get_workout(c["workout_id"])).items()]
        else:
            res = store_workout(c["proposal"], settings)
            errors += [f"{c['date']} {c['name']} → {k}: {v}" for k, v in res["errors"].items()]
        applied.append({"workout_id": c["workout_id"], "date": c["date"], "action": c["action"]})
    return {"applied": applied, "errors": errors}


# --- Umfang & Ziele ------------------------------------------------------------

def _volume_data(start: date, end: date, settings: dict) -> tuple[list[dict], list[dict]]:
    activities = db.list_activities(start.isoformat(), end.isoformat())
    workouts = db.list_workouts(start.isoformat(), end.isoformat())
    return activities, compliance.mark_matched(workouts, activities, date.today(), settings)


def weeks(before: int | None, after: int | None) -> list[dict]:
    """Wochenstunden; ohne Angabe zwei ganze Belastungszyklen (vorheriger + laufender)."""
    today = date.today()
    settings = db.get_settings()
    if before is None or after is None:
        before, after = periodization.cycle_window(settings, today)
    monday = periodization.monday(today)
    activities, workouts = _volume_data(monday - timedelta(weeks=before), monday + timedelta(weeks=after, days=6), settings)
    return volume.weeks(settings, activities, workouts, today, before, after)


def week_summary(start: str) -> dict:
    """Wochenübersicht für die Kalender-Wochenansicht (Woche, in der `start` liegt)."""
    today = date.today()
    monday = periodization.monday(date.fromisoformat(start))
    sunday = monday + timedelta(days=6)
    settings = db.get_settings()
    activities = db.list_activities(monday.isoformat(), sunday.isoformat())
    workouts = compliance.mark_matched(db.list_workouts(monday.isoformat(), sunday.isoformat()), activities, today, settings)
    # Belastung am Ende der Woche: bisherige TSS plus geplante Workouts von heute bis Sonntag
    _, tss = load_context(today)
    if sunday >= today:
        upcoming = compliance.mark_matched(db.list_workouts(today.isoformat(), sunday.isoformat()),
                                           db.list_activities(today.isoformat(), today.isoformat()), today, settings)
        for w in upcoming:
            if w.get("status") != "done":
                tss[w["date"]] = tss.get(w["date"], 0.0) + estimate_tss(w)
    load = compute_series(tss, sunday, sunday)[-1] if tss else None
    return volume.week_summary(settings, monday, activities, workouts, today, load)


def goals() -> list[dict]:
    today = date.today()
    goal_list = db.list_goals()
    if not goal_list:
        return []
    ranges = [volume.period_range(g, today) for g in goal_list]
    activities, workouts = _volume_data(min(r[0] for r in ranges), max(r[1] for r in ranges), db.get_settings())
    return [volume.goal_progress(g, activities, workouts, today) for g in goal_list]


# --- Plan-Import und KI-Auftrag ----------------------------------------------

def parse_plan(plan: dict, start: str | None, warnings: list | None = None) -> tuple[list[dict], date, date]:
    try:
        return plan_import.parse(plan, date.today(), start, warnings, db.get_settings())
    except plan_import.PlanError as e:
        raise ServiceError(str(e)) from e


def replaceable(first: date, last: date) -> list[dict]:
    """Geplante, nicht erledigte Workouts im Zeitraum (werden beim Import mit replace ersetzt)."""
    return [w for w in db.list_workouts(first.isoformat(), last.isoformat()) if w.get("status") != "done"]


def import_plan(plan: dict, start: str | None, replace: bool) -> dict:
    warnings: list[str] = []
    workouts, first, last = parse_plan(plan, start, warnings)
    errors = []
    removed = 0
    if replace:
        for w in replaceable(first, last):
            errors += [f"{w['date']} {w['name']} entfernen ({k}): {v}" for k, v in remove_workout(w).items()]
            removed += 1
    settings = db.get_settings()
    for w in workouts:
        res = store_workout(w, settings)
        errors += [f"{w['date']} {w['name']} → {k}: {v}" for k, v in res["errors"].items()]
    return {"created": len(workouts), "removed": removed, "start": first.isoformat(), "end": last.isoformat(),
            "errors": errors, "warnings": warnings}


def plan_brief(start: str, weeks_: int, notes: str | None) -> tuple[str, list[str], int]:
    """KI-Auftrag für einen Block → (Text, Fehler beim Lesen der Kalender, Anzahl Tage mit Terminen)."""
    today = date.today()
    first = periodization.monday(date.fromisoformat(start)) if start else plan_import.default_start(today)
    weeks_ = max(1, min(weeks_, 8))
    settings = db.get_settings()
    activities, tss = load_context(today)
    yesterday = _ctl_yesterday(tss, today)
    past = volume.weeks(settings, activities, [], today, before=4, after=0)[:-1] if activities else []
    busy, errors = availability.busy(settings.get("calendar_ics") or [], first, first + timedelta(weeks=weeks_, days=-1))
    text = plan_prompt.build(settings, first, weeks_, conflicts.race_list(settings, db.list_races()),
                             yesterday["ctl"] if yesterday else None, [w["done_hours"] for w in past], busy,
                             settings.get("availability", "") if notes is None else notes,
                             db.DEFAULT_SETTINGS["week_pattern"], strength.brief(lifts(today), today))
    return text, errors, len(busy)


# --- Garmin & andere Quellen -------------------------------------------------

def _days_to_old_multisport() -> int:
    """Einmal nach dem Update: so weit zurück laden, dass auch früher als „Sonstiges“ gespeicherte Triathlons in Teilen
    ankommen (duplicates.replace_multisport) – beim Öffnen lädt die App sonst nur die letzten zwei Wochen."""
    if db.get_cache("multisport"):
        return 0
    old = [a["date"] for a in db.list_activities("0001-01-01", date.today().isoformat())
           if a["id"].startswith("garmin:") and a["sport"] == "other" and a["distance"]]
    return (date.today() - date.fromisoformat(old[0])).days if old else 0


def import_activities(source: str, days: int) -> dict:
    """→ {"imported": neue bzw. aktualisierte Einheiten ohne Doppelte, "withheld": Einheiten, die intervals.icu nicht
    herausgibt und die auch nicht von Garmin da sind}"""
    if source not in ("garmin", "intervals"):
        raise ServiceError("Quelle muss garmin oder intervals sein")
    if source == "intervals":  # Schwellen zuerst: TSS ohne icu_training_load rechnet damit
        refresh_settings_from_intervals()
    else:
        days = max(days, _days_to_old_multisport())
    try:
        items = TARGETS[source].import_activities(db.get_settings(), days)
        withheld = [a for a in items if a.get("withheld")]
        items = [a for a in items if not a.get("withheld")]
        count = db.upsert_activities(items)
        duplicates.replace_multisport(items)
        count -= len(duplicates.clean_up() & {a["id"] for a in items})
        known = db.list_activities((date.today() - timedelta(days=days + 1)).isoformat(), date.today().isoformat()) if withheld else []
        if source == "garmin":
            db.set_cache("multisport", datetime.now().isoformat(timespec="minutes"), True)
            today = date.today().isoformat()
            db.upsert_wellness({today: TARGETS["garmin"].import_wellness(today)})
    except Exception as e:  # noqa: BLE001
        raise ExternalError(f"Import fehlgeschlagen: {e}") from e
    fill_body(source)
    if source == "garmin":
        fill_stream_stats()
    return {"imported": count, "withheld": sum(not duplicates.twin(a, known) for a in withheld)}


BODY_DAYS = 365          # so weit zurück lädt die App Gewicht, Ruhepuls, HRV und Schlaf
BODY_CHUNK = 28          # Tage je Abruf (mehr liefert Garmin bei Schlaf und HRV nicht auf einmal)
BODY_OVERLAP = 3         # die letzten Tage noch einmal: Uhren übertragen Schlaf und Gewicht oft später
BODY_FETCH_SECONDS = 10  # je Import höchstens so lange; ältere Tage kommen beim nächsten


def fill_body(source: str, seconds: float = BODY_FETCH_SECONDS) -> None:
    """Körperwerte seit dem letzten Import nachladen, danach Stück für Stück ältere. Klappt es nicht, bleibt der
    Aktivitäten-Import trotzdem gültig; der nächste Import setzt an derselben Stelle fort."""
    key, today = f"body:{source}", date.today()
    known = (db.get_cache(key) or (None, {}))[1]
    first = date.fromisoformat(known["from"]) if known else today + timedelta(days=1)  # ab hier lückenlos geladen
    deadline = time.monotonic() + seconds
    try:
        if known:
            start = max(date.fromisoformat(known["until"]) - timedelta(days=BODY_OVERLAP), today - timedelta(days=BODY_DAYS))
            while start <= today:
                end = min(start + timedelta(days=BODY_CHUNK - 1), today)
                db.upsert_wellness(TARGETS[source].import_body(db.get_settings(), start, end))
                db.set_cache(key, datetime.now().isoformat(timespec="minutes"), {"from": first.isoformat(), "until": end.isoformat()})
                start = end + timedelta(days=1)
        while first > today - timedelta(days=BODY_DAYS) and time.monotonic() < deadline:
            start = max(first - timedelta(days=BODY_CHUNK), today - timedelta(days=BODY_DAYS))
            db.upsert_wellness(TARGETS[source].import_body(db.get_settings(), start, first - timedelta(days=1)))
            first = start
            db.set_cache(key, datetime.now().isoformat(timespec="minutes"), {"from": first.isoformat(), "until": today.isoformat()})
    except Exception as e:  # noqa: BLE001
        log.warning("Körperwerte von %s nicht geladen: %s", source, e)


STREAM_DAYS = 365          # so weit zurück lädt die App Verläufe (eigene Pulszonen, FTP-Tests)
STREAM_FETCH_SECONDS = 20  # je Import höchstens so lange; der Rest kommt beim nächsten Import


def _swim_laps(activity: dict) -> list[dict]:
    """Runden einer Schwimmeinheit (Zwischenspeicher laps:<id> wie im Aktivitätsdialog, sonst von Garmin)."""
    key = f"laps:{activity['id']}"
    data = (db.get_cache(key) or (None, {}))[1]
    if "laps" not in data:
        data["laps"] = TARGETS["garmin"].import_laps(activity["id"].partition(":")[2], "swim")
        db.set_cache(key, datetime.now().isoformat(timespec="minutes"), data)
    return data["laps"]


def _stats_current(entry: dict | None, sport: str) -> bool:
    """Zusammenfassung vorhanden und aktuell – Schwimmen braucht kein Watt-/Tempo-Histogramm (Tempo kommt aus den Runden)."""
    return bool(entry) and (sport == "swim" or entry.get("version", 1) >= zones.STATS_VERSION)


def _load_stream_stats(activity: dict) -> dict:
    """Verlauf einmal laden und alles daraus auf einmal zusammenfassen: Puls- und Watt-/Tempo-Histogramm, Minutenmittel
    (Abgleich Watt/Tempo gegen Puls), beste Watt (FTP-Tests) und Puls-Drift – statt den Verlauf dafür mehrfach zu holen."""
    key = f"stream:{activity['id']}"
    cached = db.get_cache(key)
    stats = cached[1] if cached and _stats_current(cached[1], activity["sport"]) else None
    if stats is None:
        stream = TARGETS["garmin"].import_stream(activity["id"].partition(":")[2])
        speed = zones.signal_base("run", db.get_settings()) if activity["sport"] == "run" else None
        stats = {**zones.stream_stats(stream, activity["sport"], db.get_settings()["weight"]),
                 "decoupling": analysis.decoupling(stream, activity["sport"], speed)}
    if activity["sport"] == "swim" and "bests" not in stats:
        laps = _swim_laps(activity)
        stats |= {"swim": zones.swim_laps(laps), "bests": zones.swim_bests(laps)}
    db.set_cache(key, datetime.now().isoformat(timespec="minutes"), stats)
    return stats


def fill_stream_stats(seconds: float = STREAM_FETCH_SECONDS) -> int:
    """Verläufe der Garmin-Einheiten laden, neueste zuerst → Puls je Schlag (eigene Pulszonen) und beste Watt
    (FTP-Tests). Gespeichert wird nur die kleine Zusammenfassung (zones.stream_stats)."""
    if not TARGETS["garmin"].is_connected():
        return 0
    today = date.today()
    known = db.cache_entries("stream:")

    def missing(a: dict) -> bool:  # Verlauf fehlt, ist eine ältere Zusammenfassung oder beim Schwimmen fehlen die Runden
        entry = known.get(f"stream:{a['id']}")
        return not _stats_current(entry, a["sport"]) or a["sport"] == "swim" and "bests" not in entry

    todo = [a for a in reversed(db.list_activities((today - timedelta(days=STREAM_DAYS)).isoformat(), today.isoformat()))
            if a["id"].startswith("garmin:") and a["sport"] in zones.LTHR_KEY and missing(a)]
    deadline, done, failures = time.monotonic() + seconds, 0, 0
    for a in todo:
        if time.monotonic() > deadline or failures == 3:  # 3× nacheinander: Garmin bremst, beim nächsten Import weiter
            break
        try:
            _load_stream_stats(a)
        except Exception:  # noqa: BLE001 – eine kaputte Einheit hält die älteren nicht auf
            failures += 1
            continue
        done, failures = done + 1, 0
    return done


FTP_TEST_DAYS = 30  # so alte Tests fragt die App noch nach


def ftp_test_pending() -> dict | None:
    """Neuester FTP-Test (geplantes Test-Workout oder „FTP“/„Ramp Test“ im Namen), über den noch nicht entschieden
    wurde und dessen Ergebnis von der eingestellten FTP abweicht – sonst None."""
    settings, today = db.get_settings(), date.today()
    start = (today - timedelta(days=FTP_TEST_DAYS)).isoformat()
    rides = [a for a in db.list_activities(start, today.isoformat()) if a["sport"] == "ride"]
    decided = db.cache_entries("ftptest:")
    last_decided = max((d.get("date", "") for d in decided.values()), default="")
    workouts = db.list_workouts(start, today.isoformat())
    _, _, links = compliance.evaluate(workouts, rides, today, settings)
    planned = {w["id"]: w.get("template") for w in workouts}
    for a in reversed(rides):
        if a["date"] < last_decided or f"ftptest:{a['id']}" in decided:
            continue
        link = links.get(a["id"])
        kind = planned.get(link["workout_id"]) if link else None
        kind = kind if kind in zones.FTP_TESTS else zones.ftp_test_kind(a["name"])
        if not kind:
            continue
        stats = db.get_cache(f"stream:{a['id']}")
        stats = stats[1] if stats else {}
        if not stats and a["id"].startswith("garmin:") and TARGETS["garmin"].is_connected():
            try:
                stats = _load_stream_stats(a)
            except Exception:  # noqa: BLE001 – beim nächsten Mal
                continue
        ftp = zones.ftp_from_test(kind, stats.get("power") or {}, settings.get("weight") or None)
        if ftp and ftp != settings["ftp"]:
            return {"activity_id": a["id"], "date": a["date"], "name": a["name"], "test": zones.FTP_TESTS[kind][0],
                    "ftp": ftp, "current": settings["ftp"]}
    return None


def ftp_test_decide(activity_id: str, accept: bool) -> dict:
    """Ergebnis des erkannten Tests übernehmen oder nicht; danach fragt die App nur noch nach neueren Tests."""
    test = ftp_test_pending()
    if not test or test["activity_id"] != activity_id:
        raise ServiceError("Zu dieser Einheit gibt es keinen offenen FTP-Test mehr.")
    if accept:
        db.save_settings({"ftp": test["ftp"]}, source="test")
    db.set_cache(f"ftptest:{activity_id}", datetime.now().isoformat(timespec="minutes"),
                 {"date": test["date"], "ftp": test["ftp"], "accepted": accept})
    return settings_with_hints()


def import_file(filename: str, data: bytes, sport: str = "") -> dict:
    """FIT/GPX/TCX-Datei als Aktivität speichern (für Uhren ohne direkte Anbindung)."""
    if sport and sport not in activity_files.SPORT_NAMES:
        raise ServiceError(f"Unbekannte Sportart: {sport}")
    try:
        activity = activity_files.parse_file(filename, data, db.get_settings(), sport)
    except activity_files.FileError as e:
        raise ServiceError(f"{filename}: {e}") from None
    stream, rounds, points = activity.pop("stream", None), activity.pop("laps", []), route.simplify(activity.pop("route", []))
    if stream and activity["sport"] == "ride" and (best := zones.best_powers(stream, TARGETS["garmin"].MMP_DURATIONS)):
        activity["metrics"]["mmp"] = best
    db.undelete_activity(activity["id"])  # bewusst erneut hochgeladen
    db.upsert_activities([activity])
    db.set_cache(f"route:{activity['id']}", datetime.now().isoformat(timespec="minutes"), points)
    db.set_cache(f"laps:{activity['id']}", datetime.now().isoformat(timespec="minutes"),
                 {"laps": rounds, **({"stream": activity_files.thin(stream)} if stream else {})})
    if stream:  # Datei wird nicht gespeichert: Verlauf gleich zusammenfassen (eigene Zonen, Abgleich, Drift)
        db.set_cache(f"stream:{activity['id']}", datetime.now().isoformat(timespec="minutes"),
                     {**zones.stream_stats(stream, activity["sport"], db.get_settings()["weight"]),
                      "decoupling": analysis.decoupling(stream, activity["sport"], zones.signal_base("run", db.get_settings())
                                                        if activity["sport"] == "run" else None)})
    return activity


def add_manual_activity(values: dict) -> dict:
    """Einheit von Hand eintragen; RPE, Befinden und Notiz landen im Feedback (fließen in die Vorschläge ein)."""
    try:
        activity = activity_files.manual(values, db.get_settings())
    except activity_files.FileError as e:
        raise ServiceError(str(e)) from None
    db.upsert_activities([activity])
    fb = {k: values.get(k) for k in ("rpe", "feel", "note") if values.get(k) not in (None, "")}
    if fb:
        db.save_feedback(activity["id"], fb)
    return activity


def setup_intervals(api_key: str, athlete_id: str) -> dict:
    """intervals.icu-Zugang prüfen (eine Abfrage der heutigen Aktivitäten) und in den Einstellungen speichern."""
    settings = {"intervals_api_key": api_key.strip(), "intervals_athlete_id": athlete_id.strip()}
    if not all(settings.values()):
        raise ServiceError("API-Key und Athleten-ID eintragen.")
    try:
        TARGETS["intervals"].import_activities(settings, days=0)
    except Exception as e:  # noqa: BLE001
        raise ServiceError(f"intervals.icu hat den Zugang abgelehnt – API-Key und Athleten-ID prüfen ({e}).") from None
    db.save_settings(settings)
    refresh_settings_from_intervals()
    return db.get_settings()


def save_settings(values: dict, source: str = "manuell") -> dict:
    """Einstellungen speichern. Schwellen werden auf Plausibilität geprüft: Fehler (z. B. LTHR über dem Maximalpuls)
    werden nicht gespeichert, Hinweise kommen mit der Antwort (threshold_hints)."""
    current = db.get_settings()
    problems = zones.check_thresholds({**current, **values}, changed=set(values) & {*zones.THRESHOLD_KEYS, "weight"})
    errors = [p["text"] for p in problems if p["level"] == "error"]
    if errors:
        raise ServiceError(" ".join(errors))
    saved = db.save_settings(values, source=source)
    return _for_ui(saved, [p for p in problems if p["level"] == "hint"])


def _for_ui(settings: dict, hints: list[dict]) -> dict:
    """Einstellungen für die Oberfläche: dazu die Schwellen zum Rechnen (fehlende geschätzt), die Vorbelegung der
    Renntag-Planung und Auffälligkeiten der Schwellen."""
    return {**settings, "effective": zones.resolve(settings), "race_preset": nutrition.race_preset(settings),
            "threshold_hints": hints}


# Bis zum Update: Puls-Zone 2 in % LTHR (Friel; Rudern mit den Laufgrenzen) und Schwimm-Zone 2 in % CSS-Geschwindigkeit
OLD_HR_ZONE2 = {"ride": (81, 90), "run": (85, 90), "row": (85, 90)}
OLD_SWIM_ZONE2 = (80, 90)


def update_notice() -> dict | None:
    """Einmaliger Hinweis für bestehende Nutzer nach dem Update auf ein Zonenmodell je Sportart: was sich an den
    sichtbaren Zonen geändert hat (mit den eigenen bpm bzw. Tempi) und welche Schwellen vermutlich noch Standardwerte sind."""
    s = db.get_settings()
    if s.get("notice_seen") == db.NOTICE_VERSION:
        return None
    items, label = [], {"ride": "Rad", "run": "Laufen", "row": "Rudern"}
    for sport, (old_lo, old_hi) in OLD_HR_ZONE2.items():
        lthr = s.get(zones.LTHR_KEY[sport])
        if lthr:
            new = zones.hr_zones(sport, lthr)[1]
            items.append(f"{label[sport]}: Puls-Zone 2 jetzt {new['low']}–{new['high']} statt "
                         f"{zones.bpm(lthr, old_lo)}–{zones.bpm(lthr, old_hi) - 1} bpm – sie passt jetzt "
                         + ("zu den Wattzonen (Coggan)." if sport == "ride" else "zur Grundlage nach Tempo."))
    if s.get("css"):
        lo, hi = zones.zone_range("swim", 2)
        pace = lambda pct: zones.fmt_threshold("css", s["css"] / (pct / 100)).replace("/100 m", "")  # noqa: E731
        items.append(f"Schwimmen: Zone 2 jetzt {pace(hi)}–{pace(lo)} statt {pace(OLD_SWIM_ZONE2[1])}–"
                     f"{pace(OLD_SWIM_ZONE2[0])} /100 m (Zonen nach Coquelin) – lockere Bahnen bis 90 % CSS zählen als Zone 1.")
    items.append("Locker, mittel und hart gelten jetzt für Plan und Ausführung gleich. Ob ein Plan eingehalten wurde, "
                 "prüft die App zuerst nach Watt bzw. Tempo – der Puls steht als eigener Hinweis daneben.")
    items.append("Passen Puls und Watt bzw. Tempo über Wochen nicht zusammen, nennt die App, welche Schwelle vermutlich "
                 "nicht stimmt.")
    presumed = [{"key": k, "label": zones.THRESHOLD_LABELS[k], "value": zones.fmt_threshold(k, s[k])}
                for k in zones.THRESHOLD_KEYS if (s["threshold_meta"].get(k) or {}).get("source") == "vermutlich_standard"
                and s.get(k)]
    return {"version": db.NOTICE_VERSION, "items": items, "presumed": presumed}


def notice_seen(confirm: list[str]) -> dict:
    """Hinweis gelesen; `confirm`: vermutete Standardwerte, die der Nutzer als eigene Werte bestätigt."""
    meta = {k: {"source": "manuell"} for k in confirm if k in zones.THRESHOLD_KEYS}
    db.save_settings({"notice_seen": db.NOTICE_VERSION, **({"threshold_meta": meta} if meta else {})})
    return settings_with_hints()


def settings_with_hints() -> dict:
    """Einstellungen für die Oberfläche mit allen Auffälligkeiten der gespeicherten Schwellen."""
    settings = db.get_settings()
    return _for_ui(settings, zones.check_thresholds(settings))


def _merge_profile(settings: dict, profile: dict, seen_key: str, source: str) -> tuple[dict, list[dict]]:
    """Profil eines Anbieters (Garmin, intervals.icu) einarbeiten – der neuere Wert gewinnt: Ein Wert des Anbieters wird
    übernommen, wenn er sich dort seit dem letzten Abgleich geändert hat oder der Wert der App nicht gemessen ist
    (Standard, geschätzt). Sonst bleibt der eigene Wert (Test, eigene Angabe), die Abweichung wird gemeldet.
    → (zu speichernde Werte, Abweichungen)."""
    seen, meta = settings.get(seen_key) or {}, settings["threshold_meta"]
    values, kept = {}, []
    for key, value in profile.items():
        if key not in zones.THRESHOLD_KEYS:
            values[key] = value
            continue
        if settings.get(key) == value:
            continue
        own = meta.get(key) or {}
        changed_there = key in seen and seen[key] != value
        if changed_there or own.get("source", "standard") in (*zones.UNCONFIRMED, source):
            values[key] = value
        elif seen.get(key) != value:  # nur einmal melden, nicht bei jedem Öffnen der App
            kept.append({"key": key, "label": zones.THRESHOLD_LABELS[key], "app": settings.get(key), "provider": value,
                         "source": zones.SOURCES.get(own.get("source"), ""), "date": own.get("date", "")})
    # unplausible Kombinationen (z. B. LTHR über dem Maximalpuls der App) nicht übernehmen
    for problem in zones.check_thresholds({**settings, **values}, changed=set(values)):
        if problem["level"] == "error":
            for key in problem["keys"]:
                values.pop(key, None)
    values[seen_key] = {k: v for k, v in profile.items() if k in zones.THRESHOLD_KEYS}
    return values, kept


def refresh_settings_from_garmin() -> dict:
    """Leistungswerte aus Garmin übernehmen (die Oberfläche ruft das bei jedem Öffnen auf) – nur, was neuer ist als der
    Wert der App; Abweichungen kommen als "kept" zurück."""
    settings = db.get_settings()
    garmin = TARGETS["garmin"]
    if not settings["garmin_profile"] or not garmin.is_connected():
        return {"changed": {}, "kept": [], "settings": settings}
    try:
        profile = garmin.import_profile()
    except Exception as e:  # noqa: BLE001
        raise ExternalError(f"Garmin-Werte nicht abrufbar: {e}") from e
    # CSS: nur eine NEUE Garmin-Messung übernehmen (z. B. nach einem CSS-Test), nicht den eigenen Wert überschreiben
    css = profile.pop("css_garmin", None)
    watch = profile.pop("watch_zones", None)
    values, kept = _merge_profile(settings, profile, "garmin_seen", "garmin")
    if css and css["at"] != settings["css_garmin_seen"]:
        if settings["css_garmin_seen"]:
            values["css"] = css["css"]
        values["css_garmin_seen"] = css["at"]
    changed = {k: v for k, v in values.items() if settings.get(k) != v and not k.endswith("_seen")}
    stamp = datetime.now().isoformat(timespec="minutes") if profile else settings["garmin_profile_at"]
    # Pulszonen der Uhr gegen die der App: nur melden, wenn sich der Unterschied geändert hat (nicht bei jedem Öffnen)
    differ = watch_zone_differences(watch, {**settings, **values})
    seen = {**values.get("garmin_seen", settings.get("garmin_seen") or {}), "watch_zones": differ}
    report = differ if differ and differ != (settings.get("garmin_seen") or {}).get("watch_zones") else []
    saved = db.save_settings({**values, "garmin_seen": seen, "garmin_profile_at": stamp}, source="garmin")
    return {"changed": changed, "kept": kept, "watch": report, "settings": saved}


WATCH_ZONE_TOLERANCE = 2  # bpm – kleinere Abweichungen sind Rundung


def watch_zone_differences(watch: dict | None, settings: dict) -> list[dict]:
    """Pulszonen der Garmin-Uhr gegen die der App (Untergrenzen Z2–Z5) → je Sportart die bpm-Werte, die auf der Uhr
    eingetragen werden sollten, damit Uhr und App dasselbe anzeigen."""
    out = []
    for sport, z in (watch or {}).items():
        lthr = lthr_for(sport, settings)
        if not lthr:
            continue
        app = [row["low"] for row in zones.hr_zones(sport, lthr, settings.get("max_hr"))[1:]]
        if any(abs(a - w) > WATCH_ZONE_TOLERANCE for a, w in zip(app, z["floors"][1:])):
            out.append({"sport": sport, "app": app, "watch": z["floors"][1:], "method": z["method"]})
    return out


def refresh_settings_from_intervals(settings: dict | None = None) -> dict:
    """Schwellen aus dem Profil von intervals.icu (FTP, LTHR, Schwellentempo je Sportart) – wie bei Garmin gewinnt der
    neuere Wert. Fehler beim Abruf ändern nichts."""
    settings = settings or db.get_settings()
    try:
        profile = TARGETS["intervals"].import_profile(settings)
    except Exception:  # noqa: BLE001 – Profil ist eine Zugabe zum Import
        return {"changed": {}, "kept": []}
    values, kept = _merge_profile(settings, profile, "intervals_seen", "intervals")
    changed = {k: v for k, v in values.items() if settings.get(k) != v and not k.endswith("_seen")}
    db.save_settings(values, source="intervals")
    return {"changed": changed, "kept": kept}


def setup_estimate(birth_year: int | None, sex: str, level: str, weight: float | None) -> dict:
    """Startwerte für die Einrichtung (werden nicht gespeichert – die Oberfläche trägt sie als „geschätzt“ ein)."""
    return zones.estimate_thresholds(birth_year or None, sex, level, weight or None, date.today().year)


def setup_garmin(email: str, password: str, code: str) -> dict:
    """Garmin aus dem Browser verbinden und Leistungswerte zum Vorausfüllen liefern (noch nicht gespeichert)."""
    garmin = TARGETS["garmin"]
    try:
        res = garmin.login_mfa(code) if code else garmin.login(email, password)
    except Exception as e:  # noqa: BLE001 – Meldung geht an die Oberfläche
        if type(e).__name__ == "GarminConnectTooManyRequestsError":
            raise ServiceError("Garmin nimmt gerade keine Anmeldung an. Bitte etwa eine Stunde warten – weitere Versuche "
                               "können die Sperre verlängern.") from e
        if "Invalid Username or Password" in str(e):
            raise ServiceError("E-Mail oder Passwort stimmt nicht. Es gelten die Zugangsdaten von Garmin Connect.") from e
        raise ServiceError(f"Garmin-Anmeldung fehlgeschlagen: {e}") from e
    if res["mfa"]:
        return res
    try:
        profile = garmin.import_profile()
    except Exception:  # noqa: BLE001 – Werte sind nur ein Vorschlag
        profile = {}
    css = profile.pop("css_garmin", None)
    profile.pop("watch_zones", None)  # Vergleich mit der Uhr erst beim nächsten Abgleich (refresh_settings_from_garmin)
    if css:  # neue Nutzer: CSS sofort übernehmen und die Messung als gesehen merken
        profile.update(css=css["css"], css_garmin_seen=css["at"])
    # gleich speichern: der Import des letzten Jahres soll schon mit den eigenen Schwellen rechnen
    values, _ = _merge_profile(db.get_settings(), {k: v for k, v in profile.items() if k != "css_garmin_seen"},
                               "garmin_seen", "garmin")
    if "css_garmin_seen" in profile:
        values["css_garmin_seen"] = profile["css_garmin_seen"]
    db.save_settings({**values, "garmin_profile_at": datetime.now().isoformat(timespec="minutes")}, source="garmin")
    return {**res, "profile": profile}


def _garmin_metrics(today: date, refresh: bool | None) -> tuple[dict | None, str | None, str | None, bool]:
    """Garmin-Kennzahlen, 6 h zwischengespeichert → (Kennzahlen, Fehler, Abrufzeit, veraltet). refresh: True = neu abrufen,
    None = nur veraltete, False = gar nicht (der Abruf dauert Sekunden, die Oberfläche holt ihn nach)."""
    cached = db.get_cache("garmin_metrics")
    if cached and not refresh and datetime.now() - datetime.fromisoformat(cached[0]) < GARMIN_METRICS_MAX_AGE:
        return cached[1], None, cached[0], False
    if not TARGETS["garmin"].is_connected():
        return None, None, None, False
    fetched_at, metrics = cached or (None, None)
    if refresh is False:
        return metrics, None, fetched_at, True
    try:
        metrics = TARGETS["garmin"].import_metrics(today)
    except Exception as e:  # noqa: BLE001
        return metrics, str(e), fetched_at, False
    fetched_at = datetime.now().isoformat(timespec="minutes")
    db.set_cache("garmin_metrics", fetched_at, metrics)
    return metrics, None, fetched_at, False


# --- Zonenrechner ----------------------------------------------------------------

ZONE_SOURCE_DAYS = 730  # Wettkämpfe der letzten zwei Jahre als Vorschlag


def zone_sources() -> dict:
    """Eigene Daten für den Zonenrechner: als Wettkampf markierte Aktivitäten (ohne Triathlon-Teile, die laufen mit
    Vorermüdung), Garmin-Prognosen und -CSS (nur aus dem Zwischenspeicher, kein Abruf), FTP-Schätzungen aus der
    Leistungskurve, aktuelle Einstellungen."""
    today = date.today()
    settings = db.get_settings()
    activities = db.list_activities((today - timedelta(days=ZONE_SOURCE_DAYS)).isoformat(), today.isoformat())
    races = [{"date": a["date"], "name": a["name"], "sport": a["sport"], "meters": a["distance"], "seconds": a["duration"]}
             for a in activities if a["metrics"].get("event_type") == "race" and not a["metrics"].get("multisport")
             and a["sport"] in ("run", "swim", "row") and a.get("distance") and a.get("duration")]
    cached = db.get_cache("garmin_metrics")
    metrics = (cached[1] if cached else None) or {}
    predictions = {k: v for k, v in (metrics.get("race_predictions") or {}).items() if v}
    curve = analysis.power_curve(activities, today, settings["ftp"])
    ride_estimates = curve["estimates"]
    return {
        "races": sorted(races, key=lambda r: r["date"], reverse=True),
        "garmin_predictions": predictions,  # Sekunden für 5K, 10K, HalfMarathon, Marathon
        "garmin_css": (metrics.get("css") or {}).get("css"),
        "ride_estimates": ride_estimates,
        "vo2": _vo2_own(metrics, curve),
        "inputs": settings.get("zone_inputs") or {},
        "settings": {k: settings.get(k) for k in ("ftp", "threshold_pace", "css", "row_pace", "max_hr", "lthr_run",
                                                  "lthr_ride", "lthr_row", "garmin_profile", "weight")},
    }


def _vo2_own(metrics: dict, curve: dict) -> dict:
    """Eigene Daten für die VO2max-Schätzung: Garmin-Werte (Zwischenspeicher) und beste 5 min der letzten 90 Tage."""
    p5 = next((p["watts"] for p in curve["recent"] if p["duration"] == 300), None)
    return {"garmin": {k: v for k, v in (metrics.get("vo2max") or {}).items() if v}, "p5": p5}


def zones_calculate(inputs: dict) -> dict:
    """Schwellen und Zonen schätzen; die Eingaben werden gemerkt (zone_inputs)."""
    settings = db.get_settings()
    save = inputs.pop("save", True)
    today = date.today()
    activities = db.list_activities((today - timedelta(days=365)).isoformat(), today.isoformat())
    curve = analysis.power_curve(activities, today, settings["ftp"])
    cached = db.get_cache("garmin_metrics")
    own = {"vo2": _vo2_own((cached[1] if cached else None) or {}, curve)}
    if inputs.get("ride", {}).get("use_own", True):
        own["ride_estimates"] = curve["estimates"]
    if save:
        db.save_settings({"zone_inputs": inputs})
    return zones.calculate(inputs, settings, own)


REPORT_WEEKS = 12      # Umfang: so viele Wochen bzw. Monate zurück
REPORT_MONTHS = 12
REPORT_MAX_YEARS = 10


def _season_tss(settings: dict, planned: dict[str, float], today: date, until: str) -> dict[str, float]:
    """Angenommener TSS je Tag, wo noch nichts geplant ist (Wochen ohne Workout und nach dem letzten): Soll-Stunden der
    Saisonplanung. Ein einzelnes weit entferntes Workout macht die Wochen davor nicht zur Trainingspause."""
    weeks = {periodization.monday(day) for day in (today, *map(date.fromisoformat, planned))}
    last, out, day = max(planned, default=today.isoformat()), {}, today + timedelta(days=1)
    while day.isoformat() <= until:
        if day.isoformat() > last or periodization.monday(day) not in weeks:
            out[day.isoformat()] = periodization.week_info(settings, day)["target_hours"] * periodization.TSS_PER_HOUR / 7
        day += timedelta(days=1)
    return out


def _fitness(today: date, settings: dict, activities: list[dict], past_workouts: list[dict]) -> dict:
    """Fitness-Verlauf mit Prognose bis zum letzten Wettkampf: geplante Workouts (schon per Aktivität erledigte zählen
    nicht doppelt), wo nichts geplant ist die Saisonplanung."""
    horizon = (today + timedelta(days=reports.FORECAST_MAX_DAYS)).isoformat()
    upcoming = compliance.mark_matched(db.list_workouts(today.isoformat(), horizon),
                                       [a for a in activities if a["date"] == today.isoformat()], today, settings)
    planned, races = reports.planned_tss(upcoming, today), conflicts.race_list(settings, db.list_races())
    end = max([*planned, *(r["date"] for r in races if r["date"] <= horizon)], default="")
    return reports.fitness_chart(daily_tss(activities, past_workouts), planned, races, today,
                                 _season_tss(settings, planned, today, end))


def long_term(today: date, settings: dict, activities: list[dict]) -> dict:
    """Fitness-Verlauf mit Prognose, Umfang, Jahresvergleich und Bestleistungen aus allen Aktivitäten."""
    past_workouts = db.list_workouts("0000-01-01", today.isoformat())
    first = min([a["date"] for a in activities] + [w["date"] for w in past_workouts if w.get("status") == "done"],
                default=today.isoformat())
    fitness = _fitness(today, settings, activities, past_workouts)
    items = reports.done_items(activities, past_workouts)
    years = min(REPORT_MAX_YEARS, today.year - int(first[:4]) + 1)
    year_ago = (today - timedelta(days=365)).isoformat()
    return {
        "fitness": fitness,
        "volume": {"week": reports.periods(items, today, "week", REPORT_WEEKS),
                   "month": reports.periods(items, today, "month", REPORT_MONTHS),
                   "year": reports.periods(items, today, "year", years)},
        "year_compare": reports.year_compare(items, today),
        "records": {scope: reports.records(activities, items, fitness["series"], since)
                    for scope, since in (("all", ""), ("year", year_ago), ("season", f"{today.year}-01-01"))},
    }


def insights_data(period: str, first: str, last: str, unit: str, sports: list[str], year: int | None, preload: int) -> dict:
    """Alle Bereiche der Analyse-Seite zu einem Filter (insights.py), dazu Fitness-Verlauf und Rekorde."""
    today = date.today()
    if preload not in zones.PRELOADS:
        raise ServiceError(f"Vorbelastung muss einer dieser Werte sein (kJ): {', '.join(map(str, zones.PRELOADS))}")
    try:
        start, end = insights.window(period, first, last, today)
    except ValueError as e:
        raise ServiceError(str(e)) from None
    units = insights.units(start, end)
    unit = unit if unit in units else "week"
    settings = db.get_settings()
    activities = db.list_activities("0000-01-01", today.isoformat())
    workouts = db.list_workouts("0000-01-01", today.isoformat())
    items = reports.done_items(activities, workouts)
    available = [s for s in SPORTS if any(it["sport"] == s for it in items)]
    chosen = [s for s in available if s in sports] or available
    items = [it for it in items if it["sport"] in chosen]
    mine = [a for a in activities if a["sport"] in chosen]
    stats = db.cache_entries("stream:")
    hard = volume.hard_ids(activities, workouts, today, settings)
    before = insights.previous(start, end)
    fitness = _fitness(today, settings, activities, workouts)
    until = lambda rows: [x for x in rows if x["date"] <= end.isoformat()]  # noqa: E731
    return {
        "window": {"period": period, "start": start.isoformat(), "end": end.isoformat(), "days": (end - start).days + 1,
                   "unit": unit, "units": units, "previous": {"start": before[0].isoformat(), "end": before[1].isoformat()}},
        "sports": {"available": available, "selected": chosen},
        "duration": insights.duration(items, start, end, unit),
        "consistency": insights.consistency(items, start, end, year or end.year, today),
        "fitness": fitness,
        "performance": insights.performance(mine, stats, settings, start, end),
        "intensity": insights.intensity(mine, start, end, unit, hard),
        "bests": {"preloads": zones.PRELOADS, "preload": preload,
                  "period": insights.bests(mine, stats, start.isoformat(), end.isoformat(), preload),
                  "fresh": insights.bests(mine, stats, start.isoformat(), end.isoformat()) if preload else None,
                  "ever": insights.bests(mine, stats, "0000", "9999", preload)},
        "records": reports.records(until(mine), until(items), until(fitness["series"]), start.isoformat()),
        "body": insights.body(db.list_wellness(), start, end, unit),
        "lifts": lifts(today),
    }


SEASON_BACK = (42, 120)  # so viele Tage zurück zeigt das Saisonprofil mindestens bzw. höchstens
SEASON_AHEAD = 56        # ohne Wettkampf so viele Tage voraus


def season() -> dict:
    """Saisonprofil: Fitness und Ermüdung der letzten Wochen, fortgeschrieben bis zum Wettkampf – mit den geplanten
    Workouts, wo nichts geplant ist mit den Wochenstunden der Saisonplanung (periodization.TSS_PER_HOUR)."""
    today, settings = date.today(), db.get_settings()
    race = periodization.race_date(settings)
    ahead = min((race - today).days, reports.FORECAST_MAX_DAYS) if race and race >= today else SEASON_AHEAD
    start = today - timedelta(days=min(max(ahead // 2, SEASON_BACK[0]), SEASON_BACK[1]))
    end = today + timedelta(days=ahead)
    _, tss = load_context(today)
    activities = db.list_activities(today.isoformat(), today.isoformat())
    planned = reports.planned_tss(compliance.mark_matched(db.list_workouts(today.isoformat(), end.isoformat()), activities, today,
                                                          settings), today)
    assumed = _season_tss(settings, planned, today, end.isoformat())
    days = {**tss, **assumed}
    for iso, value in planned.items():
        days[iso] = days.get(iso, 0.0) + value
    blocks: list[dict] = []
    for week in periodization.calendar_weeks(settings, start, end):
        if not blocks or blocks[-1]["key"] != week["block"]:
            blocks.append({"key": week["block"], "name": week["block_name"], "start": max(week["week_start"], start.isoformat())})
        blocks[-1]["end"] = min((date.fromisoformat(week["week_start"]) + timedelta(days=6)).isoformat(), end.isoformat())
    return {
        "start": start.isoformat(), "today": today.isoformat(), "end": end.isoformat(),
        "assumed_from": min(assumed, default=None),  # ab hier fließt die Saisonplanung ein
        "points": [[p["ctl"], p["atl"]] for p in compute_series(days, start, end)] if tss else [],
        "blocks": blocks if race else [], "races": [{k: r.get(k) for k in ("name", "date", "priority")}
                                                    for r in conflicts.race_list(settings, db.list_races())
                                                    if start.isoformat() <= r["date"] <= end.isoformat()],
    }


DRIFT_FETCH_SECONDS = 10  # so lange darf das Öffnen der Analyse Verläufe von Garmin nachladen, der Rest folgt später


def _drifts(activities: list[dict]) -> dict:
    """Puls-Drift (analysis.decoupling) je Aktivität für lange Einheiten und Koppelläufe.

    Der Verlauf kommt einmal von Garmin, gespeichert wird nur das Ergebnis (drift:<id>, None = kein Verlauf).
    Fehlt Garmin oder die Zeit, entscheidet in ef_series der Vergleich mit den Nachbar-Einheiten."""
    out, missing = {}, []
    stats = db.cache_entries("stream:")
    for a in analysis.drift_candidates(activities):
        entry = stats.get(f"stream:{a['id']}") or {}
        if "decoupling" in entry:  # steht seit der Zusammenfassung des Verlaufs mit drin
            out[a["id"]] = entry["decoupling"]
        elif (cached := db.get_cache(f"drift:{a['id']}")):  # ältere Einzelwerte
            out[a["id"]] = cached[1].get("drift")
        elif a["id"].startswith("garmin:"):
            missing.append(a)
    if not missing or not TARGETS["garmin"].is_connected():
        return out
    deadline = time.monotonic() + DRIFT_FETCH_SECONDS
    for a in missing:  # neueste zuerst
        if time.monotonic() > deadline:
            break
        try:
            out[a["id"]] = _load_stream_stats(a).get("decoupling")
        except Exception:  # noqa: BLE001 – dann beim nächsten Mal
            continue
    return out


def analysis_data(refresh: bool | None) -> dict:
    """Efficiency Factor, Zonen, Leistungskurve (aus importierten Aktivitäten) und Garmin-Kennzahlen (refresh: siehe
    _garmin_metrics), dazu die Langzeit-Auswertungen (long_term)."""
    today = date.today()
    all_activities = db.list_activities("0000-01-01", today.isoformat())
    activities = [a for a in all_activities if a["date"] >= (today - timedelta(days=365)).isoformat()]
    garmin_metrics, garmin_error, fetched_at, due = _garmin_metrics(today, refresh)
    settings = db.get_settings()
    ftp = settings["ftp"] or 0
    # FTP am Tag der Einheit (Garmin-Verlauf), heute = Einstellung
    ftp_history = [{"date": e["date"], "watts": e["value"]} for e in (garmin_metrics or {}).get("ftp_series") or []]
    ftp_history.append({"date": today.isoformat(), "watts": ftp})
    # nicht gemessene FTP (Standardwert, geschätzt) filtert nicht nach NP/FTP – Garmin-Verlauf zählt als gemessen
    confirmed = len(ftp_history) > 1 or (settings["threshold_meta"].get("ftp") or {}).get("source", "standard") \
        not in zones.UNCONFIRMED
    return {
        "efficiency": analysis.ef_series(activities, today, ftp_history if len(ftp_history) > 1 else ftp,
                                         settings.get("threshold_pace") or 0, _drifts(activities), confirmed),
        "zones": analysis.zone_weeks(activities, today, volume.hard_ids(
            activities, db.list_workouts("0000-01-01", today.isoformat()), today, settings)),
        "power_curve": analysis.power_curve(activities, today, ftp),
        "garmin": garmin_metrics, "garmin_at": fetched_at, "garmin_error": garmin_error, "garmin_due": due,
        **long_term(today, settings, all_activities),
    }
