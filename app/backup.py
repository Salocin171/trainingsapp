"""Datensicherung: alle Daten als eine JSON-Datei herunterladen und wiederherstellen.

Format: {"format": "trainingsapp-backup", "version": 1, "created": ISO-Zeit,
         "tables": {Tabelle: {"columns": [...], "rows": [[...], ...]}}}

- Gesichert werden alle Tabellen der Datenbank (auch solche, die spätere Versionen ergänzen) – so geht beim
  Umzug auf einen neuen Computer nichts verloren.
- Zugangsdaten bleiben draußen (SECRET_SETTINGS); beim Wiederherstellen behält die App die aktuellen. Die
  Garmin-Anmeldung liegt ohnehin nicht in der Datenbank (~/.trainingsapp).
- Wiederherstellen prüft die Datei vollständig, legt eine Kopie der aktuellen Datenbank an (data/backups/) und
  ersetzt dann in einer Transaktion jede Tabelle, die in der Sicherung steht. Schlägt etwas fehl, bleibt alles, wie
  es war. Tabellen, die die Sicherung nicht kennt (ältere Version), bleiben unverändert.
"""
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from . import config, db

FORMAT = "trainingsapp-backup"
VERSION = 1
MAX_BYTES = 300 * 1024 * 1024
KEEP_SAFETY_COPIES = 5
# Geheim: nicht in die Datei schreiben, beim Wiederherstellen den Wert dieses Computers behalten
SECRET_SETTINGS = ("intervals_api_key", "calendar_ics")
# Spalten mit JSON-Text – werden beim Prüfen gelesen, damit eine beschädigte Datei gar nicht erst eingespielt wird
JSON_COLUMNS = {"workouts": "data", "activities": "metrics", "races": "data", "goals": "data", "feedback": "data",
                "wellness": "data", "cache": "data", "library": "data", "illnesses": "data", "settings": "value"}
# Was in der Rückfrage gezählt wird
LABELS = {"workouts": "Workouts", "activities": "Aktivitäten", "races": "Wettkämpfe", "goals": "Ziele",
          "feedback": "Rückmeldungen", "wellness": "Wellness-Tage", "library": "Bibliothek"}


class BackupError(ValueError):
    """Die Datei ist keine (passende) Sicherung."""


def _tables(conn) -> list[str]:
    return [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
                                       "ORDER BY name")]


def _columns(conn, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]


def export(now: datetime | None = None) -> dict:
    """Alle Tabellen als JSON-fähiges dict (ohne Zugangsdaten)."""
    tables = {}
    with db.connect() as conn:
        for table in _tables(conn):
            columns = _columns(conn, table)
            rows = [list(r) for r in conn.execute(f'SELECT * FROM "{table}"')]
            if table == "settings":
                rows = [r for r in rows if r[columns.index("key")] not in SECRET_SETTINGS]
            tables[table] = {"columns": columns, "rows": rows}
    return {"format": FORMAT, "version": VERSION, "created": (now or datetime.now()).isoformat(timespec="seconds"),
            "tables": tables}


def parse(raw: bytes) -> dict:
    """Datei lesen und prüfen → Sicherung als dict. Wirft BackupError mit verständlicher Meldung."""
    if len(raw) > MAX_BYTES:
        raise BackupError("Die Datei ist zu groß für eine Sicherung der Trainingsapp.")
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise BackupError("Die Datei ist keine Sicherung der Trainingsapp (kein lesbares JSON).") from None
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise BackupError("Die Datei ist keine Sicherung der Trainingsapp. Erwartet wird eine Datei, die unter "
                          "Einstellungen → Daten & Datenschutz heruntergeladen wurde.")
    version = data.get("version")
    if not isinstance(version, int) or version < 1:
        raise BackupError("Die Sicherung hat keine gültige Versionsnummer.")
    if version > VERSION:
        raise BackupError("Die Sicherung stammt aus einer neueren Version der App. Erst die App aktualisieren "
                          "(oben „Update“), dann erneut wiederherstellen.")
    tables = data.get("tables")
    if not isinstance(tables, dict) or not tables:
        raise BackupError("Die Sicherung enthält keine Tabellen.")
    for name, table in tables.items():
        if not isinstance(table, dict) or not isinstance(table.get("columns"), list) or not isinstance(table.get("rows"), list):
            raise BackupError(f"Tabelle „{name}“ ist unvollständig.")
        columns = table["columns"]
        if not columns or not all(isinstance(c, str) for c in columns):
            raise BackupError(f"Tabelle „{name}“ hat keine gültigen Spalten.")
        for i, row in enumerate(table["rows"], 1):
            if not isinstance(row, list) or len(row) != len(columns):
                raise BackupError(f"Tabelle „{name}“, Zeile {i}: falsche Anzahl Werte.")
            if any(isinstance(v, (dict, list)) for v in row):
                raise BackupError(f"Tabelle „{name}“, Zeile {i}: unerwarteter Wert.")
        json_col = JSON_COLUMNS.get(name)
        if json_col in columns:
            k = columns.index(json_col)
            for i, row in enumerate(table["rows"], 1):
                if row[k] is not None:
                    try:
                        json.loads(row[k])
                    except (TypeError, json.JSONDecodeError):
                        raise BackupError(f"Tabelle „{name}“, Zeile {i}: Inhalt beschädigt.") from None
    return data


def _dates(rows: list[list], columns: list[str]) -> tuple[str | None, str | None]:
    if "date" not in columns:
        return None, None
    k = columns.index("date")
    days = sorted(str(r[k]) for r in rows if r[k])
    return (days[0], days[-1]) if days else (None, None)


def summary(data: dict) -> dict:
    """Kurzfassung für die Rückfrage: Datum der Sicherung, Anzahl je Bereich, Zeitraum der Aktivitäten."""
    tables = data["tables"]
    counts = {key: len(tables[key]["rows"]) for key in LABELS if key in tables}
    acts = tables.get("activities")
    first, last = _dates(acts["rows"], acts["columns"]) if acts else (None, None)
    settings = tables.get("settings")
    goal = None
    if settings and {"key", "value"} <= set(settings["columns"]):
        k, v = settings["columns"].index("key"), settings["columns"].index("value")
        stored = {r[k]: r[v] for r in settings["rows"]}
        try:
            goal = json.loads(stored["goal_name"]) if stored.get("goal_name") else None
        except json.JSONDecodeError:
            goal = None
    return {"created": data.get("created"), "counts": counts, "labels": LABELS, "first_activity": first,
            "last_activity": last, "goal_name": goal or None}


def current_summary() -> dict:
    return summary(export())


def info() -> dict:
    """Wo die Daten liegen und wie viel es ist (Einstellungen → Daten & Datenschutz)."""
    path = db.db_path()
    folder = "" if config.ONLINE_HOST else str(path.parent)  # Pfade auf dem Server gehen Nutzer nichts an
    return {"db_path": folder and str(path), "data_dir": folder, "size": path.stat().st_size if path.exists() else 0,
            **current_summary()}


def _safety_copy(now: datetime) -> Path:
    """Kopie der aktuellen Datenbank (sqlite-Backup, auch bei laufendem Server konsistent); alte Kopien aufräumen."""
    folder = db.db_path().parent / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"vor-wiederherstellung-{now:%Y%m%d-%H%M%S}.db"
    with db.connect() as _:  # stellt sicher, dass die Datei existiert
        pass
    with closing(sqlite3.connect(db.db_path())) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
    for old in sorted(folder.glob("vor-wiederherstellung-*.db"))[:-KEEP_SAFETY_COPIES]:
        old.unlink(missing_ok=True)
    return target


def restore(data: dict, now: datetime | None = None) -> dict:
    """Geprüfte Sicherung (parse) einspielen. → {safety_copy, restored: [Tabellen], skipped: [Tabellen], summary}"""
    now = now or datetime.now()
    copy = _safety_copy(now)
    restored, skipped = [], []
    conn = sqlite3.connect(db.db_path())
    try:
        conn.execute("BEGIN")
        existing = set(_tables(conn))
        secrets = dict(conn.execute(f"SELECT key, value FROM settings WHERE key IN ({','.join('?' * len(SECRET_SETTINGS))})",
                                    SECRET_SETTINGS).fetchall()) if "settings" in existing else {}
        for name, table in data["tables"].items():
            if name not in existing:
                skipped.append(name)
                continue
            have = _columns(conn, name)
            keep = [i for i, c in enumerate(table["columns"]) if c in have]
            cols = [table["columns"][i] for i in keep]
            conn.execute(f'DELETE FROM "{name}"')
            if name == "settings":
                rows = [[r[i] for i in keep] for r in table["rows"]
                        if r[table["columns"].index("key")] not in SECRET_SETTINGS]
            else:
                rows = [[r[i] for i in keep] for r in table["rows"]]
            if rows:
                marks = ", ".join("?" * len(cols))
                names = ", ".join(f'"{c}"' for c in cols)
                conn.executemany(f'INSERT INTO "{name}" ({names}) VALUES ({marks})', rows)
            restored.append(name)
        if "settings" in data["tables"]:
            conn.executemany("REPLACE INTO settings(key, value) VALUES (?, ?)", secrets.items())
        conn.commit()
    except sqlite3.Error as e:
        conn.rollback()
        raise BackupError(f"Die Sicherung ließ sich nicht einspielen ({e}). Deine Daten sind unverändert.") from None
    finally:
        conn.close()
    db.init_db()  # ältere Sicherungen auf den aktuellen Stand bringen (fehlende Spalten, neue Einstellungen)
    return {"safety_copy": copy.name if config.ONLINE_HOST else str(copy),
            "restored": restored, "skipped": skipped, "summary": current_summary()}
