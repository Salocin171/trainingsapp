"""SQLite-Speicher: geplante Workouts, importierte Aktivitäten, Wellness-Daten, Einstellungen."""
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import date
from functools import lru_cache
from pathlib import Path

from . import config, periodization
from .zones import THRESHOLD_KEYS, UNCONFIRMED

# Schwellen: null = unbekannt. Standardwerte = Schätzung der Einrichtung für Freizeitsportler (Niveau „Fortgeschritten“,
# 40 Jahre, ohne Geschlecht, 70 kg; zones.estimate_thresholds) – eher zu locker als zu hart, falls jemand nichts einträgt.
# Woher ein Wert stammt, steht in threshold_meta (Standard, geschätzt, Test, Garmin, intervals.icu, eigene Angabe).
DEFAULT_SETTINGS = {
    "ftp": 180,                  # Watt (Rad)
    "lthr_run": 158,             # Laktatschwellen-Puls Laufen (bpm)
    "lthr_ride": 153,            # Laktatschwellen-Puls Rad (bpm)
    "max_hr": 180,
    "threshold_pace": 303,       # Laufen: Sekunden pro km an der Schwelle (5:03/km)
    "css": 120,                  # Schwimmen: Critical Swim Speed in Sekunden pro 100 m (2:00)
    "row_pace": 135,             # Rudern: Schwellentempo in Sekunden pro 500 m (2:15)
    "lthr_row": 153,             # Laktatschwellen-Puls Rudern (bpm)
    "threshold_meta": {},        # {Schwelle: {"source": zones.SOURCES, "date": JJJJ-MM-TT}} – fehlt = Standardwert
    "threshold_history": {},     # {Schwelle: [{"date": "" | JJJJ-MM-TT, "value"}]} – Wert ab Datum, "" = von Anfang an
    "birth_year": 0,             # Einrichtung (optional): Startwerte schätzen – 0 / "" = keine Angabe
    "sex": "",                   # m | f
    "level": "",                 # zones.LEVELS
    "main_sport": "triathlon",   # Schwerpunkt: MAIN_SPORTS → Wochenmuster, Felder, Texte
    "watch_platform": "",        # Uhr/Radcomputer: garmin | polar | suunto | coros | wahoo | other | none ("" = nie gewählt)
    "intervals_api_key": "",     # intervals.icu (Polar, Suunto, Coros, Wahoo …); leer = Wert aus .env
    "intervals_athlete_id": "",  # z. B. i12345; leer = Wert aus .env
    "suggestions": True,         # Trainingsvorschläge in Seitenleiste und Kalender anzeigen
    "heat_training": False,      # Hitzetraining ~6 Wochen vor dem Rennen vorschlagen (ältere Datenbanken: an)
    "zwift_dir": "",             # leer = automatisch ~/Documents/Zwift/Workouts/<id>
    "race_type": "ironman",      # Schlüssel aus races.DISTANCES → Blocklängen (periodization.RACE_PLANS)
    "goal_name": "",             # wird im Einrichtungsdialog beim ersten Start abgefragt
    "goal_date": "",             # YYYY-MM-DD
    "week_hours": 10,            # Stunden in einer normalen Belastungswoche (gilt ab der aktuellen Woche)
    "week_hours_history": [],    # [{"start": Montag | "" (= von Anfang an), "hours": h}] – Soll früherer Wochen
    "recovery_every": 4,         # jede n-te Woche Entlastung (0 = aus)
    "cycle_start": "",           # Montag der 1. Belastungswoche; leer = Rhythmus rückwärts vom Wettkampf
    "taper_weeks": 0,            # Taper inkl. Rennwoche; 0 = Standard der Wettkampfart (Ironman 3)
    "auto_sync": [],             # z.B. ["garmin", "zwift", "intervals", "calendar"]
    "mac_calendar": "",          # Name des Kalenders in der Kalender-App des Macs für geplante Workouts
    "garmin_profile": True,      # FTP, LTHR, Schwellentempo, Max-Puls beim Öffnen von Garmin holen
    "garmin_profile_at": "",     # Zeitpunkt der letzten Übernahme
    "css_garmin_seen": "",       # Zeitpunkt der zuletzt gesehenen Garmin-CSS-Messung (nur neuere werden übernommen)
    "garmin_seen": {},           # zuletzt gesehene Garmin-Werte: übernommen wird nur, was sich bei Garmin geändert hat
    "intervals_seen": {},        # dasselbe für das Profil von intervals.icu
    "notice_seen": "",           # zuletzt gelesener Hinweis nach einem Update (NOTICE_VERSION)
    "tour_seen": "",             # bis zu diesem Tag kennt der Nutzer die Neuerungen (Einführung, static/js/tour.js)
    "target_ctl": 0,             # Ziel-Fitness (CTL) zu Beginn des Taperings, 0 = aus
    "weight": 0,                 # kg, für Verpflegungsplan (von Garmin, falls vorhanden)
    "sweat_rate": 0,             # l/h Schweißverlust (vorher/nachher wiegen), 0 = unbekannt → Trinken nach Durst
    "plant_based": False,        # vegetarisch/vegan → Ernährungshinweise mit pflanzlichem Protein
    "own_spacing_rules": False,  # True = Abstände harter Einheiten regelt der Nutzer selbst (z. B. eigene KI-Skills):
                                 # kein 48-h-/eine-pro-Tag-Check in Vorschlägen und KI-Auftrag
    "setup_done": False,         # Einrichtungsdialog abgeschlossen (neue Datenbanken starten mit False)
    "calendar_ics": [],          # private iCal-Links (Uni, Arbeit …) → belegte Zeiten im KI-Auftrag; bleibt lokal
    "availability": "",          # eigene Angaben, wann trainiert werden kann (wird im KI-Auftrag mitgeschickt)
    "race_plan": {},             # Eingaben der Renntag-Planung (Analyse → Renntag)
    "zone_inputs": {},           # Eingaben des Zonenrechners (Wettkampf- und Testergebnisse je Sport)
    "analysis_filter": {},       # gespeicherter Filter der Analyse (Zeitraum, Auflösung, Sportarten)
    "background": "",            # Hintergrund oben: "" = Himmel nach Tageszeit, sonst ein Foto aus static/bg
    # Wochenmuster: Einheiten je Wochentag (leere Liste = Ruhetag).
    # type: recovery | easy | hard | long; sport: swim | ride | run | strength | mobility
    "week_pattern": {
        "mon": [{"type": "easy", "sport": "mobility"}],
        "tue": [{"type": "hard", "sport": "ride"}, {"type": "easy", "sport": "strength"}],
        "wed": [{"type": "hard", "sport": "swim"}, {"type": "easy", "sport": "run"}],
        "thu": [{"type": "hard", "sport": "run"}, {"type": "easy", "sport": "ride"}],
        "fri": [{"type": "easy", "sport": "swim"}, {"type": "easy", "sport": "strength"}],
        "sat": [{"type": "easy", "sport": "swim"}, {"type": "long", "sport": "ride"}],
        "sun": [{"type": "long", "sport": "run"}, {"type": "easy", "sport": "mobility"}],
    },
}


# Standard-Wochenmuster je Schwerpunkt (Einrichtung bzw. „Standard für … laden“ in den Einstellungen).
# Triathlon = DEFAULT_SETTINGS["week_pattern"].
def _slot(type_: str, sport: str) -> dict:
    return {"type": type_, "sport": sport}


DEFAULT_PATTERNS = {
    "triathlon": DEFAULT_SETTINGS["week_pattern"],
    "run": {
        "mon": [_slot("easy", "mobility")],
        "tue": [_slot("hard", "run"), _slot("easy", "strength")],
        "wed": [_slot("easy", "run")],
        "thu": [_slot("hard", "run")],
        "fri": [_slot("easy", "strength")],
        "sat": [_slot("easy", "run")],
        "sun": [_slot("long", "run"), _slot("easy", "mobility")],
    },
    "ride": {
        "mon": [_slot("easy", "mobility")],
        "tue": [_slot("hard", "ride"), _slot("easy", "strength")],
        "wed": [_slot("easy", "ride")],
        "thu": [_slot("hard", "ride")],
        "fri": [_slot("easy", "strength")],
        "sat": [_slot("long", "ride")],
        "sun": [_slot("easy", "ride"), _slot("easy", "mobility")],
    },
    "row": {
        "mon": [_slot("easy", "mobility")],
        "tue": [_slot("hard", "row"), _slot("easy", "strength")],
        "wed": [_slot("easy", "row")],
        "thu": [_slot("hard", "row")],
        "fri": [_slot("easy", "strength")],
        "sat": [_slot("long", "row")],
        "sun": [_slot("easy", "row"), _slot("easy", "mobility")],
    },
    "swim": {
        "mon": [_slot("easy", "mobility")],
        "tue": [_slot("hard", "swim"), _slot("easy", "strength")],
        "wed": [_slot("easy", "swim")],
        "thu": [_slot("hard", "swim")],
        "fri": [_slot("easy", "strength")],
        "sat": [_slot("long", "swim")],
        "sun": [_slot("easy", "mobility")],
    },
    "strength": {  # ganzer Körper an 3 Tagen mit Pause dazwischen (ACSM 2009: Einsteiger 2–3 Tage pro Woche)
        "mon": [_slot("hard", "strength")],
        "tue": [_slot("easy", "mobility")],
        "wed": [_slot("hard", "strength")],
        "thu": [],
        "fri": [_slot("hard", "strength")],
        "sat": [_slot("easy", "mobility")],
        "sun": [],
    },
}
MAIN_SPORTS = {"triathlon": "Triathlon", "run": "Laufen", "ride": "Radfahren", "swim": "Schwimmen", "row": "Rudern",
               "strength": "Kraft & Fitness"}


# Standard-Wochenmuster der ersten Version (eine Einheit pro Tag, ohne Schwimmen)
_OLD_DEFAULT_PATTERN = {
    "mon": {"type": "rest", "sport": "ride"}, "tue": {"type": "hard", "sport": "ride"},
    "wed": {"type": "easy", "sport": "run"}, "thu": {"type": "hard", "sport": "run"},
    "fri": {"type": "recovery", "sport": "ride"}, "sat": {"type": "long", "sport": "ride"},
    "sun": {"type": "long", "sport": "run"},
}


# Standardwerte bis Ende 2026 (passten zu einem trainierten Mann von 25–35 Jahren). Ältere Datenbanken behalten sie –
# festgeschrieben und als „vermutlich Standardwert“ markiert, damit die App einmal nachfragt.
OLD_DEFAULTS = {"ftp": 250, "lthr_run": 170, "lthr_ride": 165, "max_hr": 190, "threshold_pace": 300, "css": 105,
                "row_pace": 125, "lthr_row": 165}
GARMIN_PROFILE_KEYS = ("ftp", "lthr_run", "lthr_ride", "max_hr", "threshold_pace")  # was Garmin früher überschrieb
NOTICE_VERSION = "zonenmodell-1"  # Hinweis nach dem Update auf ein Zonenmodell je Sportart (services.update_notice)


def _migrate_thresholds(conn, new: bool) -> None:
    """Herkunft der Schwellen einmalig festlegen. Neue Datenbank: Standardwerte. Ältere: eigene Werte bleiben und gelten
    als eigene Angabe (bzw. von Garmin, wenn das Profil übernommen wurde), die alten Standardwerte werden
    festgeschrieben und als „vermutlich Standardwert“ markiert."""
    stored = _migrate_settings({r[0]: json.loads(r[1]) for r in conn.execute("SELECT key, value FROM settings")})
    garmin_at = "" if new or stored.get("garmin_profile") is False else stored.get("garmin_profile_at") or ""
    values, meta = {}, {}
    if new:  # neue Nutzer kennen nur den heutigen Stand – kein Hinweis auf Änderungen davor
        values.update(notice_seen=NOTICE_VERSION, tour_seen=date.today().isoformat())
    for key in THRESHOLD_KEYS:
        if new:
            meta[key] = {"source": "standard", "date": ""}
            continue
        value = values[key] = stored.get(key, OLD_DEFAULTS[key])
        if value == OLD_DEFAULTS[key]:
            meta[key] = {"source": "vermutlich_standard", "date": ""}
        elif garmin_at and key in GARMIN_PROFILE_KEYS:
            meta[key] = {"source": "garmin", "date": garmin_at[:10]}
        else:
            meta[key] = {"source": "manuell", "date": ""}
    if garmin_at:  # zuletzt übernommene Garmin-Werte = heutiger Stand; ändert Garmin etwas, ist das neuer
        values["garmin_seen"] = {k: values[k] for k in GARMIN_PROFILE_KEYS}
    values["threshold_meta"] = meta
    for key, value in values.items():
        conn.execute("REPLACE INTO settings(key, value) VALUES (?, ?)", (key, json.dumps(value)))


def _migrate_circuits(conn) -> None:
    """Bis Dezember 2026 setzte die Vorlage „Stabi / Kraft“ um jeden Zirkel 5 min Aufwärmen und 5 min Abkühlen, auch wenn er
    beides schon enthielt, und die Dauer passte nicht. Kommende Einheiten mit genau diesem Rahmen bekommen die Dauer ihres
    Zirkels. Die Vorlage baut diese Form nicht mehr, deshalb greift das kein zweites Mal."""
    from .templates import circuit_block

    for r in conn.execute("SELECT id, data FROM workouts WHERE date >= ? AND data LIKE '%\"stabi\"%'", (date.today().isoformat(),)).fetchall():
        w = json.loads(r["data"])
        shape = [(s["kind"], s.get("duration"), [x.get("duration") for x in s.get("steps", [])]) for s in w.get("steps", [])]
        old = [("warmup", 300, []), ("repeat", None, [600, 120]), ("cooldown", 300, [])]
        if w.get("template") == "stabi" and w.get("status") != "done" and shape == old and (w.get("circuit") or {}).get("exercises"):
            w["steps"] = circuit_block(w["circuit"])
            conn.execute("UPDATE workouts SET data = ? WHERE id = ?", (json.dumps(w), r["id"]))


def _migrate_settings(stored: dict) -> dict:
    """Ältere Einstellungen ins aktuelle Format bringen."""
    if "lthr" in stored:  # früher ein Wert für alle Sportarten
        lthr = stored.pop("lthr")
        stored.setdefault("lthr_run", lthr)
        stored.setdefault("lthr_ride", lthr)
    pattern = stored.get("week_pattern")
    if pattern == _OLD_DEFAULT_PATTERN:  # nie angepasst → neues Triathlon-Muster verwenden
        del stored["week_pattern"]
    elif pattern and any(isinstance(v, dict) for v in pattern.values()):  # früher eine Einheit pro Tag
        stored["week_pattern"] = {d: [] if v.get("type") == "rest" else [v] for d, v in pattern.items()}
    return stored


SCHEMA = """
CREATE TABLE IF NOT EXISTS workouts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_workouts_date ON workouts(date);
CREATE TABLE IF NOT EXISTS activities (
    id TEXT PRIMARY KEY,          -- "<quelle>:<id>"
    date TEXT NOT NULL,
    sport TEXT,
    name TEXT,
    duration INTEGER,             -- Sekunden
    tss REAL,
    distance REAL,                -- Meter
    metrics TEXT                  -- JSON: avg_hr, np, speed, gap, if, hr_zones [s], mmp {Sekunden: Watt}
);
CREATE INDEX IF NOT EXISTS idx_activities_date ON activities(date);
CREATE TABLE IF NOT EXISTS deleted_activities (
    id TEXT PRIMARY KEY           -- von Hand gelöscht (z. B. doppelt hochgeladen) → beim Import überspringen
);
CREATE TABLE IF NOT EXISTS wellness (
    date TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback (
    activity_id TEXT PRIMARY KEY, -- Feedback zu importierten Aktivitäten (Workouts speichern es selbst)
    data TEXT NOT NULL            -- JSON: rpe 0–10, feel 1–5, note
);
CREATE TABLE IF NOT EXISTS races (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    data TEXT NOT NULL            -- JSON: name, date, priority (B|C), race_type
);
CREATE TABLE IF NOT EXISTS illnesses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    data TEXT NOT NULL            -- JSON: start, end (null = noch krank), fever, asked, easy_until, removed [Workouts]
);
CREATE TABLE IF NOT EXISTS cache (
    key TEXT PRIMARY KEY,         -- z. B. Garmin-Kennzahlen, damit nicht bei jedem Öffnen abgefragt wird
    fetched_at TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS library (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    data TEXT NOT NULL            -- JSON: eigenes Workout als Vorlage (library.COPY_KEYS), ohne Datum und Sync
);
"""

_db_path: Path = config.DB_PATH


def set_db_path(path: Path) -> None:
    """Für Tests: andere Datenbankdatei verwenden."""
    global _db_path
    _db_path = path


def db_path() -> Path:
    """Datenbank des angemeldeten Nutzers (Online-Version), sonst die dieses Computers."""
    folder = config.current_user_dir()
    return folder / "training.db" if folder else _db_path


_initialized: set[Path] = set()  # Dateien, deren Schema in diesem Prozess schon geprüft wurde


def init_db() -> None:
    """Tabellen anlegen und ältere Datenbanken anpassen – einmal pro Datei und Prozess, nicht bei jeder Abfrage."""
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(activities)")}
        for column, kind in (("distance", "REAL"), ("metrics", "TEXT")):  # Datenbanken aus älteren Versionen
            if column not in columns:
                conn.execute(f"ALTER TABLE activities ADD COLUMN {column} {kind}")
        # Neue Installation: Einrichtungsdialog zeigen. Ältere Datenbanken ohne Eintrag gelten als eingerichtet.
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES ('setup_done', ?)", ("false" if new else "true",))
        # Vor dem Schalter gab es Hitzetraining immer – ältere Datenbanken behalten es, neue starten ohne
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES ('heat_training', ?)", ("false" if new else "true",))
        if not conn.execute("SELECT 1 FROM settings WHERE key = 'threshold_meta'").fetchone():
            _migrate_thresholds(conn, new)
        _migrate_circuits(conn)
    _initialized.add(path)


@contextmanager
def connect():
    path = db_path()
    if path not in _initialized or not path.exists():  # Datei gelöscht → neu anlegen statt leerer DB
        init_db()
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# --- Einstellungen ---------------------------------------------------------

def get_settings() -> dict:
    with connect() as c:
        stored = {r["key"]: json.loads(r["value"]) for r in c.execute("SELECT key, value FROM settings")}
    return {**DEFAULT_SETTINGS, **_migrate_settings(stored)}


def save_settings(values: dict, today: date | None = None, source: str = "manuell") -> dict:
    """Mitgeschickte Einstellungen speichern. Neue Wochenstunden gelten ab der laufenden Woche; der Verlauf
    (week_hours_history) hält fest, was davor galt. Geänderte Schwellen bekommen Herkunft `source` und das Datum –
    außer threshold_meta nennt für sie eine andere Herkunft (z. B. „geschätzt“ aus der Einrichtung); ein Eintrag in
    threshold_meta ohne neuen Wert bestätigt den bisherigen (z. B. „vermutlich Standardwert“ → eigene Angabe)."""
    values = dict(values)
    given = values.pop("threshold_meta", None) or {}
    changed = [k for k in THRESHOLD_KEYS if k in values or k in given]
    if changed:
        current = get_settings()
        meta, day = dict(current["threshold_meta"]), (today or date.today()).isoformat()
        history = {k: list(v) for k, v in (current.get("threshold_history") or {}).items()}
        for key in changed:
            old = current["threshold_meta"].get(key) or {}
            if key in given or values[key] != current[key]:
                meta[key] = {"source": (given.get(key) or {}).get("source") or source, "date": day}
            if key in values and values[key] != current[key]:  # Verlauf: TSS älterer Einheiten mit der alten Schwelle
                entries = history.get(key) or [{"date": "", "value": current[key]}]
                if current[key] is None or old.get("source", "standard") in UNCONFIRMED or old.get("date") == day:
                    # nie gemessen (Standard, geschätzt) oder heute schon geändert (Tippfehler): der neue Wert ersetzt den
                    # alten auch rückwirkend – sonst blieben ältere Einheiten für immer auf einem Wert, der nie stimmte
                    history[key] = [*entries[:-1], {**entries[-1], "value": values[key]}]
                else:
                    history[key] = [*entries, {"date": day, "value": values[key]}]
        values["threshold_meta"], values["threshold_history"] = meta, history
    if "week_hours" in values or "week_hours_history" in values:
        current = get_settings()
        with connect() as c:  # noch nie gespeichert (Standardwert) → kein früherer Wert für den Verlauf
            stored = c.execute("SELECT 1 FROM settings WHERE key = 'week_hours'").fetchone()
        week = periodization.monday(today or date.today())
        history = periodization.normalize_hours_history(values.get("week_hours_history", current["week_hours_history"]))
        if "week_hours" in values and (history or stored):
            old = periodization.week_hours_on({**current, "week_hours_history": history}, week)
            history = periodization.set_week_hours(history, old, values["week_hours"], week)
        values["week_hours_history"] = history if len(history) > 1 else []  # ein Wert für alles = kein Verlauf
        if history:
            values["week_hours"] = periodization.week_hours_on({"week_hours_history": history}, week)
    with connect() as c:
        for key, value in values.items():
            if key in DEFAULT_SETTINGS:
                c.execute("REPLACE INTO settings(key, value) VALUES (?, ?)", (key, json.dumps(value)))
    return get_settings()


# --- Workouts --------------------------------------------------------------

def _row_to_workout(row) -> dict:
    return {**json.loads(row["data"]), "id": row["id"], "date": row["date"]}


def list_workouts(start: str, end: str) -> list[dict]:
    with connect() as c:
        rows = c.execute(
            "SELECT * FROM workouts WHERE date >= ? AND date <= ? ORDER BY date", (start, end)
        ).fetchall()
    return [_row_to_workout(r) for r in rows]


def _get_workout(c, workout_id: int) -> dict | None:
    row = c.execute("SELECT * FROM workouts WHERE id = ?", (workout_id,)).fetchone()
    return _row_to_workout(row) if row else None


def get_workout(workout_id: int) -> dict | None:
    with connect() as c:
        return _get_workout(c, workout_id)


def save_workout(workout: dict) -> dict:
    data = {k: v for k, v in workout.items() if k not in ("id", "date")}
    with connect() as c:
        if workout.get("id"):
            c.execute(
                "UPDATE workouts SET date = ?, data = ? WHERE id = ?",
                (workout["date"], json.dumps(data), workout["id"]),
            )
            workout_id = workout["id"]
        else:
            cur = c.execute("INSERT INTO workouts(date, data) VALUES (?, ?)", (workout["date"], json.dumps(data)))
            workout_id = cur.lastrowid
        return _get_workout(c, workout_id)


def delete_workout(workout_id: int) -> None:
    with connect() as c:
        c.execute("DELETE FROM workouts WHERE id = ?", (workout_id,))


# --- Aktivitäten & Wellness ------------------------------------------------

def upsert_activities(items: list[dict]) -> int:
    """Aktivitäten speichern; von Hand gelöschte (deleted_activities) kommen beim nächsten Import nicht wieder, auch nicht
    in Teilen (Triathlon, metrics["multisport"])."""
    with connect() as c:
        deleted = {r["id"] for r in c.execute("SELECT id FROM deleted_activities")}
        items = [a for a in items if not deleted & {a["id"], (a.get("metrics") or {}).get("multisport")}]
        for a in items:
            c.execute(
                "REPLACE INTO activities(id, date, sport, name, duration, tss, distance, metrics) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (a["id"], a["date"], a["sport"], a["name"], a["duration"], a["tss"], a.get("distance"),
                 json.dumps(a.get("metrics") or {})),
            )
    return len(items)


def list_activities(start: str, end: str) -> list[dict]:
    """Aktivitäten mit Kennzahlen (`metrics`) und Feedback (`feedback`, falls vorhanden). Ein eigener Name steht im Feedback,
    damit ihn der nächste Import nicht überschreibt."""
    with connect() as c:
        rows = c.execute(
            "SELECT a.*, f.data AS feedback, s.data AS stream FROM activities a LEFT JOIN feedback f ON f.activity_id = a.id "
            "LEFT JOIN cache s ON s.key = 'stream:' || a.id WHERE a.date >= ? AND a.date <= ? ORDER BY a.date", (start, end)
        ).fetchall()
    out = [{**dict(r), "feedback": json.loads(r["feedback"] or "{}")} for r in rows]
    return _strength_load(_own_hr_zones([{**a, "name": a["feedback"].get("name") or a["name"]} for a in out]))


def _strength_load(activities: list[dict]) -> list[dict]:
    """Kraft ohne gemessene Belastung nach der Anstrengung: RPE aus dem Feedback, sonst aus dem erledigten Kraft-Workout
    desselben Tages, wenn es nur eines gibt (Timer auf dem Handy, Aufzeichnung auf der Uhr)."""
    from .zones import activity_tss

    mine = [a for a in activities if a["sport"] == "strength" and a["metrics"].get("tss_source") in ("pauschal", "rpe")]
    planned: dict[str, list] = {}
    if any(a["feedback"].get("rpe") is None for a in mine):
        for w in list_workouts(min(a["date"] for a in mine), max(a["date"] for a in mine)):
            if w.get("sport") == "strength" and w.get("status") == "done":
                planned.setdefault(w["date"], []).append(w.get("rpe"))
    for a in mine:
        day = planned.get(a["date"], [])
        rpe = a["feedback"].get("rpe")
        rpe = day[0] if rpe is None and len(day) == 1 else rpe
        a["tss"], a["metrics"]["tss_source"] = activity_tss("strength", a.get("duration") or 0, {}, rpe=rpe)
    return activities


def _own_hr_zones(activities: list[dict]) -> list[dict]:
    """Kennzahlen mit eigenen Zonen (_own_metrics) und TSS mit der Schwelle vom Tag der Einheit statt der gespeicherten Texte."""
    from .analysis import _brick_check
    from .zones import resolve

    settings = get_settings()
    # nur, was in die Werte eingeht: andere Einstellungen (z. B. der Zeitpunkt des Garmin-Abgleichs) ändern sich ständig
    own = {k: settings[k] for k in (*THRESHOLD_KEYS, "threshold_history", "birth_year", "sex", "level", "weight")}
    thresholds = json.dumps([own, resolve(own)])
    texts = [(a["metrics"] or "{}", a.pop("stream") or "{}") for a in activities]
    for a, (metrics, _) in zip(activities, texts):
        a["metrics"] = _parsed(metrics)
    after_ride = _brick_check(activities)
    for a, (metrics, stream) in zip(activities, texts):
        m, tss = _own_metrics(metrics, stream, thresholds, a["sport"], a["date"], a.get("duration") or 0, a.get("name") or "",
                              a["sport"] == "run" and after_ride(a))
        a["metrics"] = dict(m)
        if tss is not None:
            a["tss"] = tss
    return activities


@lru_cache(maxsize=4096)
def _parsed(text: str):
    """json.loads, das sich unveränderte Einträge merkt. Das Ergebnis ist geteilt: nur lesen."""
    return json.loads(text)


@lru_cache(maxsize=4096)
def _own_metrics(metrics: str, stream: str, thresholds: str, sport: str, day: str, seconds: float, name: str,
                 brick: bool) -> tuple[dict, float | None]:
    """Zonen nach den eigenen Schwellen statt der Zonen der Uhr: Rad/Laufen/Rudern nach Puls (LTHR, Zonenmodell der
    Sportart), Schwimmen nach Runden-Tempo (CSS). Dazu Zonen nach Watt bzw. Tempo, der Abgleich Watt/Tempo gegen Puls
    (zones.zone_agreement) und die Puls-Drift. Alles aus der gespeicherten Zusammenfassung des Verlaufs (stream:<id>,
    siehe services.fill_stream_stats) mit den aktuellen Schwellen – neue Schwellen gelten sofort, auch rückwirkend.
    Zonen der Uhr bzw. von intervals.icu nur, wenn es keinen Verlauf gibt (zones_source = "device"), auf 5 Zonen gebracht.

    → (Kennzahlen, TSS | None = gespeicherter Wert gilt). Gemerkt, weil fast jede Ansicht alle Einheiten der letzten Monate
    braucht. Schlüssel sind die gespeicherten Texte selbst, darum nie veraltet. Das Ergebnis ist geteilt: nur Kopien ändern."""
    from .analysis import EF_MAX_TEMP, INDOOR_WORDS
    from .workouts import lthr_for
    from .zones import (LTHR_KEY, RECOMPUTED_SOURCES, activity_tss, five, hr_zone_seconds, signal_level_seconds,
                        signal_zone_seconds, swim_zone_seconds, thresholds_on, zone_agreement)

    m, entry, tss = json.loads(metrics), _parsed(stream) or {}, None
    settings, estimated = _parsed(thresholds)
    resolved, hist = {**settings, **estimated}, entry.get("hr")
    lthr = lthr_for(sport, settings) if sport in LTHR_KEY else None
    if m.get("hr_zones"):
        m["hr_zones"], m["zones_source"] = five(m["hr_zones"]), "device"
    if sport == "swim" and entry.get("swim") and settings.get("css"):
        m["hr_zones"], m["zones_source"] = swim_zone_seconds(entry["swim"], float(settings["css"])), "pace"
    elif hist and lthr:
        m["hr_zones"], m["zones_source"] = hr_zone_seconds(hist, float(lthr), sport), "own"
    if entry.get("signal"):
        m["signal_zones"] = signal_zone_seconds(sport, entry["signal"], resolved)
        m["signal_levels"] = signal_level_seconds(sport, entry["signal"], resolved)
    if entry.get("decoupling") is not None:
        m["decoupling"] = entry["decoupling"]
    if m.get("tss_source") in RECOMPUTED_SOURCES:  # mit der Schwelle vom Tag der Einheit (threshold_history)
        tss = activity_tss(sport, seconds, thresholds_on(settings, day), m.get("np"), m.get("avg_hr"), hist)[0]
    if entry.get("minutes"):
        indoor = bool(m.get("indoor")) or any(w in name.lower() for w in INDOOR_WORDS)
        context = {"heat": not indoor and (m.get("temp") or 0) > EF_MAX_TEMP, "indoor": indoor, "brick": brick}
        m["zone_check"] = zone_agreement(sport, entry["minutes"], resolved, context)
    return m, tss


def get_activity(activity_id: str) -> dict | None:
    with connect() as c:
        r = c.execute("SELECT date FROM activities WHERE id = ?", (activity_id,)).fetchone()
    # über den ganzen Tag: ob ein Lauf ein Koppellauf ist, zeigt erst die Radeinheit davor
    return next((a for a in list_activities(r["date"], r["date"]) if a["id"] == activity_id), None) if r else None


def delete_activity(activity_id: str) -> bool:
    """Aktivität samt Feedback und Zwischenspeicher (Runden, Verlauf, Strecke) entfernen und merken, damit ein Import sie nicht
    wieder anlegt. Nur in der App – bei Garmin & Co. bleibt sie bestehen."""
    with connect() as c:
        found = c.execute("DELETE FROM activities WHERE id = ?", (activity_id,)).rowcount > 0
        if found:
            c.execute("DELETE FROM feedback WHERE activity_id = ?", (activity_id,))
            c.executemany("DELETE FROM cache WHERE key = ?", [(f"{kind}:{activity_id}",) for kind in ("laps", "stream", "route")])
            c.execute("INSERT OR IGNORE INTO deleted_activities(id) VALUES (?)", (activity_id,))
    return found


def undelete_activity(activity_id: str) -> None:
    """Gelöschte Aktivität wieder zulassen (z. B. dieselbe Datei bewusst erneut hochgeladen)."""
    with connect() as c:
        c.execute("DELETE FROM deleted_activities WHERE id = ?", (activity_id,))


def get_feedback(activity_id: str) -> dict:
    with connect() as c:
        row = c.execute("SELECT data FROM feedback WHERE activity_id = ?", (activity_id,)).fetchone()
    return json.loads(row["data"]) if row else {}


def save_feedback(activity_id: str, data: dict) -> None:
    with connect() as c:
        if data:
            c.execute("REPLACE INTO feedback(activity_id, data) VALUES (?, ?)", (activity_id, json.dumps(data)))
        else:
            c.execute("DELETE FROM feedback WHERE activity_id = ?", (activity_id,))


def upsert_wellness(days: dict[str, dict]) -> None:
    """{Tag: {Wert: …}} ergänzen. Was die Quelle nicht (mehr) liefert, bleibt stehen."""
    with connect() as c:
        for day, data in days.items():
            row = c.execute("SELECT data FROM wellness WHERE date = ?", (day,)).fetchone()
            merged = {**(json.loads(row["data"]) if row else {}), **{k: v for k, v in data.items() if v is not None}}
            c.execute("REPLACE INTO wellness(date, data) VALUES (?, ?)", (day, json.dumps(merged)))


def get_wellness(date: str) -> dict:
    with connect() as c:
        row = c.execute("SELECT data FROM wellness WHERE date = ?", (date,)).fetchone()
    return json.loads(row["data"]) if row else {}


def list_wellness() -> dict[str, dict]:
    with connect() as c:
        return {r["date"]: json.loads(r["data"]) for r in c.execute("SELECT date, data FROM wellness")}


# --- Ziele -----------------------------------------------------------------

def list_goals() -> list[dict]:
    with connect() as c:
        rows = c.execute("SELECT * FROM goals ORDER BY id").fetchall()
    return [{**json.loads(r["data"]), "id": r["id"]} for r in rows]


def save_goal(goal: dict) -> dict:
    data = json.dumps({k: v for k, v in goal.items() if k != "id"})
    with connect() as c:
        if goal.get("id"):
            c.execute("UPDATE goals SET data = ? WHERE id = ?", (data, goal["id"]))
            goal_id = goal["id"]
        else:
            goal_id = c.execute("INSERT INTO goals(data) VALUES (?)", (data,)).lastrowid
    return next(g for g in list_goals() if g["id"] == goal_id)


def delete_goal(goal_id: int) -> None:
    with connect() as c:
        c.execute("DELETE FROM goals WHERE id = ?", (goal_id,))


# --- Wettkämpfe (B/C; das A-Rennen steht in den Einstellungen) --------------

def list_races() -> list[dict]:
    with connect() as c:
        rows = c.execute("SELECT * FROM races").fetchall()
    return sorted(({**json.loads(r["data"]), "id": r["id"]} for r in rows), key=lambda r: r["date"])


def save_race(race: dict) -> dict:
    data = json.dumps({k: v for k, v in race.items() if k != "id"})
    with connect() as c:
        if race.get("id"):
            c.execute("UPDATE races SET data = ? WHERE id = ?", (data, race["id"]))
            race_id = race["id"]
        else:
            race_id = c.execute("INSERT INTO races(data) VALUES (?)", (data,)).lastrowid
    return next(r for r in list_races() if r["id"] == race_id)


def delete_race(race_id: int) -> None:
    with connect() as c:
        c.execute("DELETE FROM races WHERE id = ?", (race_id,))


# --- Krankheiten --------------------------------------------------------------

def list_illnesses() -> list[dict]:
    with connect() as c:
        rows = c.execute("SELECT * FROM illnesses").fetchall()
    return sorted(({**json.loads(r["data"]), "id": r["id"]} for r in rows), key=lambda i: i["start"])


def save_illness(illness: dict) -> dict:
    data = json.dumps({k: v for k, v in illness.items() if k != "id"})
    with connect() as c:
        if illness.get("id"):
            c.execute("UPDATE illnesses SET data = ? WHERE id = ?", (data, illness["id"]))
            return illness
        return {**illness, "id": c.execute("INSERT INTO illnesses(data) VALUES (?)", (data,)).lastrowid}


def delete_illness(illness_id: int) -> None:
    with connect() as c:
        c.execute("DELETE FROM illnesses WHERE id = ?", (illness_id,))


# --- Zwischenspeicher für externe Abfragen ----------------------------------

def get_cache(key: str) -> tuple[str, object] | None:
    with connect() as c:
        row = c.execute("SELECT fetched_at, data FROM cache WHERE key = ?", (key,)).fetchone()
    return (row["fetched_at"], json.loads(row["data"])) if row else None


def cache_entries(prefix: str) -> dict:
    """Alle Einträge des Zwischenspeichers, deren Schlüssel mit prefix beginnt → {Schlüssel: Daten}, nur zum Lesen."""
    with connect() as c:
        rows = c.execute("SELECT key, data FROM cache WHERE key >= ? AND key < ?", (prefix, prefix + "\uffff")).fetchall()
    return {r["key"]: _parsed(r["data"]) for r in rows}


def set_cache(key: str, fetched_at: str, data) -> None:
    with connect() as c:
        c.execute("REPLACE INTO cache(key, fetched_at, data) VALUES (?, ?, ?)", (key, fetched_at, json.dumps(data)))


# --- Eigene Workout-Bibliothek ------------------------------------------------

def list_library() -> list[dict]:
    with connect() as c:
        rows = c.execute("SELECT id, data FROM library ORDER BY id").fetchall()
    return [{"id": r["id"], **json.loads(r["data"])} for r in rows]


def get_library(item_id: int) -> dict | None:
    return next((x for x in list_library() if x["id"] == item_id), None)


def save_library(item: dict) -> dict:
    data = json.dumps({k: v for k, v in item.items() if k != "id"})
    with connect() as c:
        if item.get("id"):
            c.execute("UPDATE library SET data = ? WHERE id = ?", (data, item["id"]))
            item_id = item["id"]
        else:
            item_id = c.execute("INSERT INTO library(data) VALUES (?)", (data,)).lastrowid
    return get_library(item_id)


def delete_library(item_id: int) -> None:
    with connect() as c:
        c.execute("DELETE FROM library WHERE id = ?", (item_id,))
