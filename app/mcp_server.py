r"""MCP-Server für die Trainingsapp – damit Claude (Claude Code, Claude Desktop) die App bedienen kann.

Dünne Schicht über die HTTP-API der laufenden App (http://127.0.0.1:<PORT>), keine eigene Logik.
In der Online-Version bindet main.py dieselben Werkzeuge unter /mcp ein (docs/online.md).
Die App muss laufen (Trainingsapp.command bzw. Trainingsapp.bat, Autostart oder F5 in VS Code).

Einmalig registrieren (für alle Claude-Code-Sitzungen), im Ordner der App ausführen:
    claude mcp add trainingsapp --scope user -- "$PWD/.venv/bin/python" "$PWD/app/mcp_server.py"
Windows (PowerShell):
    claude mcp add trainingsapp --scope user -- "$PWD\.venv\Scripts\python.exe" "$PWD\app\mcp_server.py"
"""
import sys
from datetime import date as Date
from pathlib import Path
from urllib.parse import quote

if __package__ in (None, ""):  # als Skript gestartet → Projektordner importierbar machen
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import logging

import anyio.from_thread
import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from app import config, exercises, plan_import
from app.templates import circuit_block
from app.workouts import FLAT_TSS_PER_HOUR, total_duration

BASE = f"http://127.0.0.1:{config.PORT}"
logging.getLogger("httpx").setLevel(logging.WARNING)  # keine Zeile pro Anfrage im MCP-Log
READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
DELETE = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)

server = MCPServer(
    name="trainingsapp",
    title="Trainingsapp",
    instructions=(
        "Persönliche Trainingsapp für Triathlon, Laufen, Rad, Schwimmen, Rudern und Kraft/Fitness (Schwerpunkt: main_sport in den Einstellungen; "
        "Vorbereitung auf das Saisonziel oder allgemeine Fitness ohne Wettkampf). Daten: geplante Workouts, importierte "
        "Aktivitäten (Garmin, intervals.icu, Dateien, von Hand), Belastung (CTL/ATL/TSB), Periodisierung bis zum "
        "Wettkampf, Vorschläge mit Begründung. Sportarten: swim, bike, run, row (Rudern), strength (Stabi), mobility "
        "(Dehnen/Yoga). Intensitäten in % von FTP (Rad), der Schwellengeschwindigkeit (Laufen, Rudern – mehr % = schneller) "
        "bzw. der CSS-Geschwindigkeit (Schwimmen); Puls in % der LTHR der Sportart. Ein Zonenmodell je Sportart: Zone 2 nach "
        "Watt/Tempo ist Zone 2 nach Puls (Zonen: get_plan_brief). Vor Änderungen am Plan zuerst get_status und get_calendar lesen. "
        "Workouts nur an Geräte senden (send_to), wenn der Nutzer das möchte."
    ),
)


# ToolError-Meldungen sieht Claude im Klartext; andere Exceptions blendet das MCP-SDK aus.
class AppNotRunning(ToolError):
    pass


USER_DIR = "trainingsapp.user_dir"  # Schlüssel im ASGI-Scope; HTTP-Anfragen von außen können ihn nicht setzen


async def _online_request(method: str, path: str, folder: Path, kwargs: dict) -> httpx.Response:
    """Online läuft der MCP-Server in der App: Anfrage direkt an sie geben, mit dem Ordner des Nutzers."""
    from app import main  # erst hier: main bindet dieses Modul ein

    async def app(scope, receive, send):
        await main.app({**scope, USER_DIR: folder}, receive, send)

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url=f"https://{config.ONLINE_HOST}") as client:
        return await client.request(method, path, **kwargs)


def _rename_sport(data, old: str, new: str):
    """Radfahren heißt in der App "ride", für Claude "bike": als Wert von sport/main_sport und als Schlüssel je Sport."""
    if isinstance(data, list):
        return [_rename_sport(x, old, new) for x in data]
    if not isinstance(data, dict):
        return data
    return {new if k == old else k: new if k in ("sport", "main_sport") and v == old else _rename_sport(v, old, new)
            for k, v in data.items()}


def _api(method: str, path: str, text: bool = False, **kwargs):
    if "json" in kwargs:
        kwargs["json"] = _rename_sport(kwargs["json"], "bike", "ride")
    try:
        if config.ONLINE_HOST:  # Werkzeuge laufen in einem Thread, die App in der Ereignisschleife
            r = anyio.from_thread.run(_online_request, method, path, config.current_user_dir(), kwargs)
        else:
            r = httpx.request(method, BASE + path, timeout=120, **kwargs)
    except httpx.ConnectError:
        raise AppNotRunning(f"Die Trainingsapp läuft nicht ({BASE}). Bitte {config.START_SCRIPT} starten.") from None
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        raise ToolError(f"{method} {path} → {r.status_code}: {detail}")
    return r.text if text else _rename_sport(r.json(), "ride", "bike")


def _minutes(seconds) -> int:
    return round((seconds or 0) / 60)


def _workout_brief(w: dict) -> dict:
    return {
        "id": w["id"], "date": w["date"], "sport": w.get("sport"), "name": w.get("name"),
        "minutes": _minutes(w.get("duration")), "tss": round(w.get("tss") or 0), "status": w.get("status"),
        "compliance": w.get("compliance"), "synced_to": sorted((w.get("sync") or {}).keys()),
        **{k: w[k] for k in ("rpe", "feel", "note") if w.get(k) not in (None, "")},
    }


def _activity_brief(a: dict) -> dict:
    m = a.get("metrics") or {}
    out = {
        "id": a["id"], "date": a["date"], "sport": a["sport"], "name": a["name"],
        "minutes": _minutes(a.get("duration")), "km": round((a.get("distance") or 0) / 1000, 2),
        "tss": round(a.get("tss") or 0), "unplanned": a.get("unplanned", False), "plan": a.get("plan"),
    }
    for key in ("avg_hr", "np", "if", "avg_power", "decoupling"):
        if m.get(key) is not None:
            out[key] = round(m[key], 2)
    if a["sport"] in ("run", "row", "swim") and (m.get("gap") or m.get("speed")):  # Tempo je km bzw. 500 m / 100 m
        meters = {"row": 500, "swim": 100}.get(a["sport"], 1000)
        sec = round(meters / (m.get("gap") or m["speed"]))
        out["pace" if not m.get("gap") else "gap_pace"] = f"{sec // 60}:{sec % 60:02d}/{meters if meters != 1000 else 'km'}"
    if m.get("hr_zones"):
        out["hr_zone_minutes"] = [_minutes(z) for z in m["hr_zones"]]
        out["zones_source"] = m.get("zones_source")
    if m.get("signal_zones"):  # Zonen nach Watt bzw. Tempo – gleiche Zonen wie der Puls (Zonenmodell)
        out["signal_zone_minutes"] = [_minutes(z) for z in m["signal_zones"]]
    if m.get("zone_check"):  # passt der Puls zu Watt/Tempo?
        out["zone_check"] = {k: m["zone_check"][k] for k in ("fits", "expected", "measured", "bpm", "text")}
    if a.get("feedback"):
        out["feedback"] = a["feedback"]
    return out


# --- Lesen -------------------------------------------------------------------

@server.tool(annotations=READ)
def get_status() -> dict:
    """Aktueller Stand: Block der Periodisierung, Belastungs-/Entlastungswoche, Soll-Wochenstunden,
    Hitzetraining, Fitness/Ermüdung/Form (CTL/ATL/TSB), Ziel-CTL-Plan, Warnungen und Hinweise,
    dazu die Wochenstunden (Soll/erledigt/geplant) der letzten 3 und nächsten 2 Wochen. status.illness: krankgemeldet
    (current: kein Training planen, die Geräte sind pausiert) oder Wiedereinstieg danach (easy: locker, Minuten für heute)."""
    rec = _api("GET", "/api/recommendations")
    status = rec["status"]
    status.pop("timeline", None)
    weeks = _api("GET", "/api/weeks")
    return {"status": status, "weeks": weeks, "today": Date.today().isoformat()}


@server.tool(annotations=READ)
def get_calendar(start: str, end: str) -> dict:
    """Geplante Workouts (mit Compliance-Farbe, Feedback) und erledigte Aktivitäten (mit Puls, NP, Zonen,
    Feedback) sowie Wettkämpfe zwischen start und end (JJJJ-MM-TT, inklusive). Für die einzelnen Schritte
    eines Workouts get_workout verwenden."""
    data = _api("GET", "/api/calendar", params={"start": start, "end": end})
    return {
        "workouts": [_workout_brief(w) for w in data["workouts"]],
        "activities": [_activity_brief(a) for a in data["activities"]],
        "races": data.get("races", []),
    }


@server.tool(annotations=READ)
def get_workout(workout_id: int) -> dict:
    """Ein Workout mit allen Schritten (Dauer in Sekunden, low/high in %), Beschreibung, Sync-Zielen und
    'nutrition': Verpflegung vorher/während/danach (KH, Flüssigkeit, Protein) für das Gewicht aus den Einstellungen,
    je Phase eine Zeile; "(Plan)" = Zahl aus dem KH-Block der Beschreibung, sonst von der App berechnet."""
    w = _api("GET", f"/api/workouts/{workout_id}")
    w["sync"] = sorted((w.get("sync") or {}).keys())  # IDs und Pfade braucht Claude nicht
    if w.get("nutrition"):
        w["nutrition"] = _nutrition_brief(w["nutrition"])
    return w


def _qty(q: dict | None) -> str:
    if not q:
        return ""
    return f"{q['low']}{'' if q['low'] == q['high'] else '–' + str(q['high'])} {q['unit']}"


def _nutrition_brief(n: dict) -> dict:
    """Ernährung kompakt: je Phase eine Zeile statt des ganzen Objekts der Detailansicht."""
    out = {"kind": n["kind_label"], "weight_kg": n["weight"]}
    for key, p in n["phases"].items():
        carbs = _qty(p.get("carbs"))
        parts = [f"KH {carbs}{' (Plan)' if p.get('source') == 'plan' else ''}" if carbs else "",
                 f"≈{_qty(p['total'])} gesamt" if p.get("total") else "",
                 f"Trinken {_qty(p.get('fluid'))}" if p.get("fluid") else "",
                 f"Protein {_qty(p.get('protein'))}" if p.get("protein") else "",
                 p.get("timing") or p.get("hint") or ""]
        out[key] = " · ".join(x for x in parts if x) or "–"
    day = n["day"]
    out["day"] = f"KH {_qty(day)} ({'–'.join(f'{v:g}' for v in day['per_kg'])} g/kg, {day['label']})"
    return out


@server.tool(annotations=READ)
def get_recommendations() -> list[dict]:
    """Vorschläge der App für die nächsten 7 Tage (mehrere pro Tag möglich) mit Begründungen.
    Jeder Vorschlag mit 'workout' kann per accept_suggestion in den Kalender übernommen werden."""
    days = _api("GET", "/api/recommendations")["days"]
    return [{
        "index": i, "date": d["date"], "weekday": d["weekday"], "kind": d["kind"], "sport": d.get("sport"),
        "name": (d.get("workout") or {}).get("name"), "tss": round(d.get("tss") or 0),
        "minutes": _minutes(total_duration((d.get("workout") or {}).get("steps", []))),
        "reasons": d["reasons"], "heat": d.get("heat", False),
    } for i, d in enumerate(days)]


@server.tool(annotations=READ)
def get_analysis(section: str = "all") -> dict:
    """Auswertungen. section: 'metrics' (Garmin: Trainingsstatus, VO2max, Endurance Score, Hitzeanpassung,
    Renn-Prognosen, FTP-Verlauf), 'power' (Leistungskurve + FTP-Schätzungen), 'efficiency' (Leistung bzw. Tempo bei
    Referenzpuls, Rad/Laufen mit Trend, letzte 10 Werte), 'zones' (pro Woche Zeit je Zone – Schwimmen nach Tempo –
    sowie 'hard' von 'sessions' Einheiten; 80/20 meint den Anteil harter Einheiten),
    'fitness' (CTL/ATL/TSB heute, Rampe, Höchstwert, Prognose für jeden Wettkampf – aus den geplanten Workouts, in Wochen
    ohne Plan aus den Soll-Stunden der Saisonplanung –, Wochenwerte der letzten 26 Wochen und der Prognose),
    'volume' (Stunden/km/TSS je Sport für 12 Wochen, 12 Monate, alle Jahre; dieses Jahr gegen das Vorjahr zum selben
    Datum), 'records' (Bestleistungen aller Zeit je Sport) oder 'all'."""
    d = _api("GET", "/api/analysis")
    out = {
        "metrics": d.get("garmin"),
        "power": d["power_curve"],
        "efficiency": {sport: {"trend_pct_28d": v["trend"], "value": f'{v["at_ref_unit"]} bei {v["ref_hr"]} bpm (at_ref)',
                               "unit_raw_ef": v["unit"], "count": len(v["points"]), "excluded": len(v["excluded"]),
                               "last": v["points"][-10:]} for sport, v in d["efficiency"].items()},
        "zones": [{**w, "zone_minutes": [_minutes(z) for z in w.pop("zones")]} for w in d["zones"]],
    }
    if out["metrics"]:
        out["metrics"].pop("vo2max_series", None)
    out.update(_long_term(d))
    return out if section == "all" else {section: out[section]}


def _long_term(d: dict) -> dict:
    """Fitness-Verlauf, Umfang und Rekorde knapp (ohne Tagesreihen – spart Tokens)."""
    f = d["fitness"]
    series = f["series"]
    today = next((i for i, p in enumerate(series) if p["date"] == f["today"]), len(series) - 1)
    weekly = [{k: p[k] for k in ("date", "ctl", "atl", "tsb", "forecast")}
              for p in series[max(0, today - 26 * 7)::7]] + ([{k: series[-1][k] for k in ("date", "ctl", "atl", "tsb", "forecast")}]
                                                             if series[-1]["forecast"] else [])
    fitness = {k: f[k] for k in ("current", "ramp", "ramp_risk", "peak", "planned_until", "planned_tss", "races")}

    def period(p: dict) -> dict:
        return {"label": p["label"], "start": p["start"], "hours": round(p["total"]["seconds"] / 3600, 1),
                "tss": p["total"]["tss"], "count": p["total"]["count"],
                "by_sport": {s: {"hours": round(v["seconds"] / 3600, 1), "km": round(v["meters"] / 1000, 1), "tss": v["tss"]}
                             for s, v in p["sports"].items()}}

    yc = d["year_compare"]
    compare = {"years": yc["years"], "to_same_day": {k: {"hours": [round(x / 3600, 1) for x in v["seconds"]],
                                                           "km": [round(x / 1000) for x in v["meters"]], "tss": v["tss"]}
                                                       for k, v in yc["to_date"].items()}}

    def best(entries: list, key: str) -> dict | None:
        return {k: entries[0][k] for k in ("date", "name", key)} if entries else None

    records = {}
    for sport, r in d["records"]["all"]["sports"].items():
        records[sport] = {"longest_s": best(r["longest"], "seconds"), "farthest_m": best(r["farthest"], "meters"),
                          "max_tss": best(r["max_tss"], "tss"),
                          "best_by_distance_s": {b["label"]: best(b["entries"], "seconds") for b in r["best_distances"]},
                          "power_w": {p["label"]: best(p["entries"], "watts") for p in r.get("power", [])}}
    return {"fitness": {**fitness, "weekly": weekly},
            "volume": {u: [period(p) for p in d["volume"][u]] for u in ("week", "month", "year")} | {"year_compare": compare},
            "records": {"by_sport": records, "peak_ctl": d["records"]["all"]["peak_ctl"],
                        "best_week": {k: v[0] if v else None for k, v in d["records"]["all"]["best_week"].items()},
                        "note": "best_by_distance: Ø-Tempo ganzer Einheiten bis 10 % länger, auf die Strecke umgerechnet"}}


@server.tool(annotations=READ)
def estimate_zones(run_results: list[dict] | None = None, swim_results: list[dict] | None = None,
                   row_results: list[dict] | None = None, bike: dict | None = None, hr: dict | None = None,
                   vo2: dict | None = None) -> dict:
    """Schwellen und Zone 2 aus Wettkampf-/Testergebnissen schätzen (ändert nichts).
    *_results: [{"meters": 10000, "seconds": 2580, "off"?: true = nicht mitrechnen}, …] – Laufen (Daniels-VDOT + persönliche Riegel-Kurve → Schwellentempo
    s/km), Schwimmen (CSS s/100 m, z. B. 400 m und 200 m), Rudern (Paul's Law → Schwelle s/500 m).
    bike: {"ftp"?, "p20"? (Ø W 20-min-Test), "ramp"? (beste Minute Rampentest), "p12"+"p1"? (12-min-Test nach 1 min
    Sprint: Ø W beider; FTP = p12 − 5 % p1), "cp_short"/"cp_short_min",
    "cp_long"/"cp_long_min"} – dazu automatisch die eigene Leistungskurve. hr: {"max_hr", "lthr_run", "lthr_ride", "lthr_row"}.
    vo2: {"sex"? (m|f, Rudern und Puls-Methode), "weight"? kg, "rest_hr"?, "cooper_m"? (Strecke 12 min), "p5"? (W 5 min),
    "row_experienced"? (true = seit Jahren mind. 4-mal pro Woche Rudern, false = Fitnessrudern; nötig für die 2000-m-Formel)} →
    VO2max je Sportart (run/bike/row) aus mehreren Formeln; result.value = Wert, bei dem die meisten übereinstimmen.
    Übernehmen in die Einstellungen mit update_settings (threshold_pace, ftp, css, row_pace, lthr_*)."""
    body = {"run": {"results": run_results or []}, "swim": {"results": swim_results or []},
            "row": {"results": row_results or []}, "bike": bike or {}, "hr": hr or {}, "vo2": vo2 or {}, "save": False}
    return _api("POST", "/api/zones", json=body)


@server.tool(annotations=READ)
def get_settings() -> dict:
    """Einstellungen: main_sport (triathlon|run|bike|swim|row|strength), Schwellen (ftp, lthr_run, lthr_ride, lthr_row,
    threshold_pace s/km, css s/100 m, row_pace s/500 m, max_hr, weight; null = unbekannt) mit Herkunft je Schwelle
    (threshold_meta: standard/vermutlich_standard/geschätzt = nicht gemessen, test/garmin/intervals/manuell) und
    threshold_hints (Plausibilität), Wettkampf (goal_name, goal_date, race_type;
    ohne goal_date = allgemeine Fitness), week_hours (+ Verlauf week_hours_history), recovery_every, target_ctl,
    week_pattern, auto_sync, suggestions (Vorschläge an/aus), heat_training."""
    s = _api("GET", "/api/settings")
    s.pop("race_plan", None)
    s.pop("intervals_api_key", None)  # geheim
    s["calendar_ics"] = f"{len(s.get('calendar_ics') or [])} Kalender hinterlegt"  # Links sind geheim
    return {**s, "b_c_races": _api("GET", "/api/races")}


@server.tool(annotations=READ)
def find_exercises(query: str = "", category: str = "", muscle: str = "", limit: int = 20) -> dict:
    """Kraftübungen im Garmin-Katalog suchen (deutsch oder englisch, z. B. "seitstütz", "goblet squat").
    category z. B. PLANK, SQUAT, CORE; muscle z. B. ABS, GLUTES, QUADS, HAMSTRINGS, CALVES, SHOULDERS.
    Liefert je Treffer "garmin" (Kennung KATEGORIE/ÜBUNG) – die gehört in circuit.exercises[].garmin, damit die Uhr
    die Übung sicher kennt. "new": neuer als das FIT-Profil der App, ältere Uhren kennen sie evtl. nicht."""
    hits = exercises.search(query, category, muscle, max(1, min(limit, 100)))
    out = {"exercises": hits}
    if not hits:
        out["categories"] = sorted(exercises.catalog()["categories"])
        out["muscles"] = sorted(exercises.catalog()["muscles"])
    return out


# --- Schreiben ---------------------------------------------------------------

@server.tool(annotations=WRITE)
def create_workout(date: str, sport: str, name: str = "", description: str = "", target: str = "",
                   steps: list[dict] | str | None = None, template: str = "", minutes: int = 60,
                   circuit: dict | None = None, time: str = "", fueling: dict | None = None,
                   send_to: list[str] | None = None) -> dict:
    """Workout anlegen. Entweder `steps` oder `template` + `minutes`.

    sport: swim | bike | run | row | strength (Kraft/Stabi) | mobility (Dehnen/Yoga) | other.
    steps – Kurzform (spart Tokens): "w15@50-75, 4x(i8@97-102, r4@50-55), c10@50-65" (w/i/r/s/c = warmup/interval/
            recovery/steady/cooldown, Zahl = Minuten, Suffix s = Sekunden, @von-bis in %) oder als Liste
            [{"kind": "warmup", "minutes": 10, "low": 65, "high": 75}, {"repeat": 4, "steps": [...]}].
            low/high in % – power: % FTP (nur Rad), pace: % der Schwellen- bzw. CSS-Geschwindigkeit (mehr % = schneller),
            hr: % LTHR. Template + anderes target: die App rechnet die Prozente über das Zonenmodell um.
            Eigenes Ziel je Schritt möglich: Kurzform "w15@70-80hr, 4x(i4@103-106pace, r2@60-70hr)" bzw.
            "target": "hr" im Schritt – z. B. Einlaufen nach Puls, Intervalle nach Pace.
            Strecke statt Zeit bei swim, bike, run, row: "5x(i1km@97-101, r2@65-70)", "10x(i100mtr@99-103, r20s)" bzw. "meters": 400
            oder "km": 1 im Schritt; die Dauer schätzt die App aus Ziel und Schwelle.
            Trittfrequenz optional (selten nötig): "i8@90-95 90rpm" bzw. "cadence": [85, 95].
    time: Startzeit "07:30" (kommt vorne in den Namen). fueling: {"before", "during", "after", "day"} als Text →
            KH-Block in der Beschreibung; ohne fueling berechnet die App die Ernährung selbst.
    template: recovery, endurance, long, race_pace, tempo, sweetspot, threshold, vo2max, openers, brick, stabi, kraft_a, kraft_b, mobility;
            FTP-Tests (nur bike, feste Dauer): ftp_20, ftp_ramp, ftp_cp (3 + 12 min), ftp_12 (1 min Sprint, 20 min locker,
            12 min Vollgas) – nach dem Import fragt die App den Nutzer, ob sie die neue FTP übernehmen soll.
    target: power | pace | hr (Standard je Sport) – gilt für alle Schritte ohne eigenes "target".
    circuit (Kraft/Stabi, Zirkel-Timer in der App, geht so auch an Garmin): {"work": 40, "rest": 20, "rounds": 3,
            "round_rest": 60, "exercises": [{"name": "Seitstütz", "garmin": "PLANK/SIDE_PLANK"},
            {"name": "Bulg. Split Squat re, 3 s runter", "garmin": "LUNGE/DUMBBELL_BULGARIAN_SPLIT_SQUAT", "reps": 8,
            "weight": 10}, {"name": "Wandsitz", "seconds": 45}]} – Sekunden, rounds 1–60, eine Runde = alle Übungen einmal.
            Übung ohne Angabe = Dauer "work"; "seconds" = eigene Dauer; "reps" = Wiederholungen, weiter per „Fertig“
            ("reps": 0 = ohne feste Zahl, z. B. bis kurz vor Versagen); "weight" in kg. Hinweise wie Tempo in den Namen.
            "garmin": Kennung aus find_exercises – ohne sie ordnet die App den Namen selbst zu; Übungen, die Garmin
            nicht kennt, stehen auf der Uhr nur als Notiz (siehe "warnings" in der Antwort).
            Mit circuit kein template und keine minutes angeben: Die Dauer kommt aus dem Zirkel. Die App ergänzt weder Aufwärmen
            noch Ausklang – entweder als Übungen im Zirkel oder mit steps "w5, c5", nicht beides.
    send_to: z. B. ["garmin", "intervals", "zwift", "calendar"] (calendar = Kalender-App des Macs) – nur auf Wunsch des Nutzers.
    """
    raw = {"sport": sport, "name": name, "description": description, "minutes": minutes}
    if target:
        raw["target"] = target
    if steps:
        raw["steps"] = steps
    elif template and not circuit:
        raw["template"] = template
    if circuit:
        raw["circuit"] = circuit
    if time:
        raw["time"] = time
    if fueling:
        raw["fueling"] = fueling
    try:
        workout = plan_import.build_workout(raw, Date.fromisoformat(date), _api("GET", "/api/settings"))
    except ValueError as e:  # PlanError oder ungültiges Datum
        raise ToolError(str(e)) from None
    workout.pop("source", None)
    res = _api("POST", "/api/workouts", json=workout)
    return _send(res, send_to)


def _send(res: dict, send_to: list[str] | None) -> dict:
    workout, errors, warnings = res["workout"], dict(res.get("errors") or {}), list(res.get("warnings") or [])
    missing = [t for t in (send_to or []) if t not in (workout.get("sync") or {})]
    if missing:
        sent = _api("POST", f"/api/workouts/{workout['id']}/sync", json={"targets": missing})
        workout, errors = sent["workout"], {**errors, **sent["errors"]}
        warnings += [w for w in sent.get("warnings") or [] if w not in warnings]
    return {"workout": _workout_brief(workout), "errors": errors, **({"warnings": warnings} if warnings else {})}


@server.tool(annotations=WRITE)
def update_workout(workout_id: int, date: str = "", name: str = "", description: str = "", target: str = "",
                   steps: list[dict] | str | None = None, status: str = "", rpe: float | None = None,
                   feel: int | None = None, note: str = "", circuit: dict | None = None,
                   send_to: list[str] | None = None) -> dict:
    """Workout ändern (nur angegebene Felder). steps und circuit im selben Format wie bei create_workout; ein neuer circuit
    ohne steps ersetzt auch Dauer, Aufwärmen und Ausklang.
    target: power | pace | hr für alle Schritte ohne eigenes Ziel; eigenes Ziel je Schritt über die steps
    (Kurzform "i20s@95-103pace", Liste "target": "pace").
    status: planned | done. rpe 0–10, feel 1–5. Bereits übertragene Workouts werden auf den Geräten aktualisiert."""
    w = _api("GET", f"/api/workouts/{workout_id}")
    w.pop("nutrition", None)
    if target:
        if target not in plan_import.TARGETS:
            raise ToolError(f"Unbekanntes Ziel {target!r} (erlaubt: {', '.join(plan_import.TARGETS)})")
        w["target"] = target
    if steps:
        try:
            w["steps"] = plan_import.build_workout({"sport": w["sport"], "steps": steps}, Date.today())["steps"]
        except plan_import.PlanError as e:
            raise ToolError(str(e)) from None
    if circuit:
        try:
            w["circuit"] = plan_import.parse_circuit(circuit, "Workout")
            if w["circuit"]["exercises"] and w["sport"] in FLAT_TSS_PER_HOUR and (not steps or all(s["kind"] in ("warmup", "cooldown") for s in w["steps"])):
                w["steps"] = circuit_block(w["circuit"], w["steps"] if steps else [])  # sonst bliebe die alte Dauer stehen
        except plan_import.PlanError as e:
            raise ToolError(str(e)) from None
    for key, value in (("date", date), ("name", name), ("description", description), ("status", status), ("note", note)):
        if value:
            w[key] = value
    if rpe is not None:
        w["rpe"] = rpe
    if feel is not None:
        w["feel"] = feel
    return _send(_api("POST", "/api/workouts", json=w), send_to)


@server.tool(annotations=DELETE)
def delete_workout(workout_id: int) -> dict:
    """Workout löschen – auch auf Garmin/Wahoo/Zwift, falls es dorthin übertragen wurde."""
    return _api("DELETE", f"/api/workouts/{workout_id}")


@server.tool(annotations=WRITE)
def copy_workout(workout_id: int, dates: list[str]) -> dict:
    """Workout auf andere Tage kopieren (dates: ["2027-03-09", …], höchstens 60). Kopiert nur den Inhalt –
    jede Kopie ist ein neues, geplantes Workout (Auto-Sync wie bei neuen Workouts)."""
    res = _api("POST", f"/api/workouts/{workout_id}/copy", json={"dates": dates})
    return {"workouts": [_workout_brief(w) for w in res["workouts"]], "errors": res["errors"]}


@server.tool(annotations=WRITE)
def copy_week(source: str, target: str) -> dict:
    """Alle Workouts der Woche (Mo–So), in der `source` liegt, in die Woche von `target` kopieren – jeweils auf
    denselben Wochentag. Erledigte werden als geplant kopiert. Beide Daten JJJJ-MM-TT, beliebiger Tag der Woche."""
    res = _api("POST", "/api/weeks/copy", json={"source": source, "target": target})
    return {"workouts": [_workout_brief(w) for w in res["workouts"]], "errors": res["errors"]}


@server.tool(annotations=WRITE)
def accept_suggestion(index: int, send_to: list[str] | None = None) -> dict:
    """Einen Vorschlag aus get_recommendations (per index) als Workout in den Kalender übernehmen."""
    days = _api("GET", "/api/recommendations")["days"]
    if not 0 <= index < len(days) or not days[index].get("workout"):
        raise ToolError("Kein Vorschlag mit Workout an dieser Stelle – erst get_recommendations aufrufen.")
    d = days[index]
    return _send(_api("POST", "/api/workouts", json={**d["workout"], "date": d["date"]}), send_to)


@server.tool(annotations=WRITE)
def import_plan(plan: dict | None = None, start: str = "", replace: bool = False, dry_run: bool = True,
                preview_id: str = "") -> dict:
    """Trainingsplan (z. B. 4-Wochen-Block) im JSON-Format der App prüfen bzw. importieren.

    Format: {"name": "...", "weeks": [{"week": 1, "days": {"mon": [Workout, ...], ...}}]} – Workouts wie bei
    create_workout (sport, name, time, steps in Kurzform oder template + minutes, optional fueling).
    start = Montag der 1. Woche (sonst nächster Montag). replace=True ersetzt geplante Workouts im Zeitraum.
    Tokens sparen: zuerst mit plan prüfen (dry_run=True, Standard) – die Antwort enthält eine preview_id. Dann nur
    import_plan(preview_id=…) aufrufen, statt den ganzen Plan noch einmal zu senden. Den Auftragstext mit allen
    Vorgaben (Soll-Stunden, Wochenmuster, Schwellen) liefert get_plan_brief.
    """
    if preview_id:
        params = {} if replace is False else {"replace": True}
        return _api("POST", f"/api/plan/import/{preview_id}", params=params)
    if not plan:
        raise ToolError("plan oder preview_id angeben.")
    body = {"plan": plan, "start": start or None, "replace": replace}
    if dry_run:
        res = _api("POST", "/api/plan/preview", json=body)
        weeks: dict[str, dict] = {}
        for w in res["workouts"]:  # kompakte Vorschau: je Woche Stunden und Einheiten statt aller Details
            week = weeks.setdefault(Date.fromisoformat(w["date"]).strftime("KW %V"), {"hours": 0.0, "workouts": []})
            week["hours"] += w["duration"] / 3600
            week["workouts"].append(f"{w['date'][5:]} {w['sport']} {w['name']} {_minutes(w['duration'])}′ "
                                    f"{round(w['tss'])} TSS")
        return {"preview_id": res["preview_id"], "start": res["start"], "end": res["end"],
                "weeks": {k: {**v, "hours": round(v["hours"], 1)} for k, v in weeks.items()},
                "existing_planned_in_range": res["existing"], "warnings": res["warnings"],
                "hint": "Zum Importieren import_plan(preview_id=…) aufrufen (replace=True ersetzt Geplantes)."}
    return _api("POST", "/api/plan/import", json=body)


@server.tool(annotations=READ)
def get_plan_brief(start: str = "", weeks: int = 4, notes: str = "") -> str:
    """Kompakter Auftragstext für einen Trainingsblock: Schwellen, Gewicht, Saisonziel, Soll-Stunden und Blockfokus
    je Woche, eigenes Wochenmuster (falls gesetzt), Verfügbarkeit und belegte Zeiten aus den hinterlegten Kalendern
    (nur Uhrzeiten), Wettkämpfe, Zonen und das Kurzformat. Ersetzt get_status + get_settings (und das Abfragen von
    Kalenderterminen) beim Planen eines Blocks. start = Montag (Standard: nächster Montag), weeks 1–8,
    notes = zusätzliche Angaben zur Verfügbarkeit (sonst die gespeicherten)."""
    params = {"start": start, "weeks": weeks, **({"notes": notes} if notes else {})}
    return _api("GET", "/api/plan/prompt", params=params, text=True)


@server.tool(annotations=WRITE)
def set_activity_feedback(activity_id: str, rpe: float | None = None, feel: int | None = None, note: str = "") -> dict:
    """Feedback zu einer erledigten Aktivität (id aus get_calendar, z. B. 'garmin:123'): rpe 0–10, feel 1–5, Notiz.
    Fließt in die Vorschläge ein. Alle Felder leer = Feedback löschen."""
    return _api("PUT", f"/api/activities/{quote(activity_id, safe='')}/feedback", json={"rpe": rpe, "feel": feel, "note": note})


@server.tool(annotations=DELETE)
def delete_activity(activity_id: str) -> dict:
    """Importierte Aktivität (id aus get_calendar, z. B. 'garmin:123') aus der App löschen, etwa wenn dieselbe Einheit
    doppelt hochgeladen wurde (Zwift und Garmin-Uhr). Bleibt bei Garmin bestehen, wird aber nicht erneut importiert."""
    return _api("DELETE", f"/api/activities/{quote(activity_id, safe='')}")


SETTABLE = {"ftp", "lthr_run", "lthr_ride", "lthr_row", "max_hr", "threshold_pace", "css", "row_pace", "threshold_meta", "main_sport",
            "suggestions", "heat_training", "weight", "sweat_rate", "goal_name", "goal_date",
            "race_type", "week_hours", "week_hours_history", "recovery_every", "cycle_start", "taper_weeks", "target_ctl", "week_pattern",
            "auto_sync", "garmin_profile", "mac_calendar", "availability", "calendar_ics", "own_spacing_rules"}


@server.tool(annotations=WRITE)
def update_settings(values: dict) -> dict:
    """Einstellungen ändern, z. B. {"week_hours": 10, "target_ctl": 105} oder {"css": 86}.
    Erlaubt: ftp, lthr_run, lthr_ride, lthr_row, max_hr, threshold_pace (s/km), css (s/100 m), row_pace (s/500 m) –
    null = unbekannt; unplausible Werte (z. B. LTHR über dem Maximalpuls) lehnt die App ab, Auffälliges steht in
    threshold_hints. Werte aus einem Test mit {"threshold_meta": {"ftp": {"source": "test"}}} kennzeichnen.
    main_sport (triathlon|run|bike|swim|row|strength), suggestions (bool), heat_training (bool), weight, sweat_rate (l/h), goal_name,
    goal_date ("" = ohne Wettkampf), race_type (Schlüssel wie bei add_race), week_hours (gilt ab der laufenden Woche, frühere Wochen behalten ihr Soll),
    week_hours_history ([{"start": Montag | "" = von Anfang an, "hours": h}] – Wochenstunden früherer Wochen korrigieren), recovery_every, cycle_start (Montag der 1. Belastungswoche, "" = vom
    Wettkampf rückwärts), taper_weeks (0 = Standard), target_ctl, week_pattern, auto_sync (garmin, intervals, zwift,
    calendar), garmin_profile, mac_calendar (Name des Kalenders in der Kalender-App des Macs für Trainings),
    own_spacing_rules (True = keine 48-h-/eine-harte-pro-Tag-Regel in Vorschlägen und Plan-Brief; Abstände regelt der Nutzer).
    garmin_profile=True: Garmin-Werte werden übernommen, wenn sie sich bei Garmin ändern (neuerer Wert gewinnt)."""
    unknown = set(values) - SETTABLE
    if unknown:
        raise ToolError(f"Nicht änderbar: {', '.join(sorted(unknown))}")
    s = _api("PUT", "/api/settings", json=values)
    return {**{k: s[k] for k in values}, **({"hints": [h["text"] for h in s["threshold_hints"]]} if s.get("threshold_hints") else {})}


@server.tool(annotations=WRITE)
def add_race(name: str, date: str, priority: str = "B", race_type: str = "other") -> dict:
    """Weiteren Wettkampf eintragen. priority: B (Mini-Taper + Erholung) oder C (durchtrainieren, kürzere Erholung).
    race_type: run_5k, run_10k, run_half, run_marathon, run_ultra, tri_sprint, tri_olympic, half (70.3), ironman,
    ride, ride_granfondo, row_2k, row_long, swim_400, swim_1500, swim_5k, swim_10k, other – bestimmt Taper, Erholungstage und Laufpause. Das A-Rennen ist goal_name/goal_date in den Einstellungen."""
    return _api("POST", "/api/races", json={"name": name, "date": date, "priority": priority, "race_type": race_type})


@server.tool(annotations=DELETE)
def delete_race(race_id: int) -> dict:
    """B/C-Wettkampf entfernen (id aus get_settings → b_c_races)."""
    return _api("DELETE", f"/api/races/{race_id}")


@server.tool(annotations=WRITE)
def send_planned_workouts(target: str, days: int = 120, resend: bool = False) -> dict:
    """Alle geplanten, noch nicht übertragenen Workouts der nächsten `days` Tage an ein Ziel senden:
    garmin, intervals (→ Wahoo), zwift oder calendar (Kalender-App des Macs). resend=True sendet auch schon
    übertragene erneut (z. B. Kalendertermine reparieren). Nur auf Wunsch des Nutzers."""
    return _api("POST", "/api/sync/bulk", json={"target": target, "days": days, "resend": resend})


@server.tool(annotations=READ)
def check_race_conflicts() -> list[dict]:
    """Geplante Workouts, die nicht zu einem Wettkampf passen (Taper, Renntag, Regeneration, Erholung, Laufpause –
    Regeln je Distanz und Priorität). Pro Konflikt: Problem, Aktion (update/delete) und konkreter Vorschlag.
    Ändert nichts – zum Übernehmen resolve_race_conflicts verwenden."""
    return [{
        **{k: c[k] for k in ("workout_id", "date", "sport", "name", "minutes", "race", "phase", "problem", "action")},
        "proposal": None if not c["proposal"] else {
            "sport": c["proposal"]["sport"], "name": c["proposal"]["name"], "minutes": _minutes(c["proposal"]["duration"]),
            "template": c["proposal"].get("template"), "tss": round(c["proposal"]["tss"]),
        },
    } for c in _api("GET", "/api/conflicts")]


@server.tool(annotations=DELETE)
def resolve_race_conflicts(workout_ids: list[int]) -> dict:
    """Vorschläge aus check_race_conflicts für die genannten Workouts übernehmen (ändern oder löschen, auch auf
    Garmin/Wahoo/Zwift, falls übertragen). Nur nach Zustimmung des Nutzers aufrufen. Alternativ einzelne Workouts
    mit update_workout individuell anpassen."""
    return _api("POST", "/api/conflicts/apply", json={"workout_ids": workout_ids})


@server.tool(annotations=WRITE)
def import_activities(days: int = 14) -> dict:
    """Erledigte Aktivitäten der letzten `days` Tage von Garmin (und intervals.icu, falls eingerichtet) holen."""
    status = _api("GET", "/api/status")
    result = {}
    for source in ("garmin", "intervals"):
        if status.get(source):
            result[source] = _api("POST", f"/api/import/{source}", params={"days": days})["imported"]
    return result or {"hint": "Weder Garmin noch intervals.icu verbunden."}


if __name__ == "__main__":
    server.run("stdio")
