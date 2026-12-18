"""Konten der Online-Version (docs/online.md). Lokal unbenutzt.

Keine offene Registrierung – der Betreiber verwaltet die Konten im Terminal:
    .venv/bin/python -m app.accounts link anna     Konto anlegen bzw. Passwort zurücksetzen → Einmal-Link
    .venv/bin/python -m app.accounts list
    .venv/bin/python -m app.accounts remove anna   Konto samt allen Daten löschen

data/accounts.db enthält Namen, Passwörter (scrypt), Sitzungen, Einmal-Links, Claude-Schlüssel und
Kalender-Links (nur als Hash); die Daten jedes
Nutzers liegen in data/users/<id>/.
"""
import argparse
import hashlib
import hmac
import re
import secrets
import shutil
import sqlite3
import sys
import time
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from . import config, db
from .services import ServiceError

SESSION_SECONDS = 30 * 86400
LINK_SECONDS = 7 * 86400
MIN_PASSWORD = 10
MAX_FAILURES = 5
LOCK_SECONDS = 15 * 60

# AUTOINCREMENT: Nummern gelöschter Konten kommen nicht wieder – sonst erbte ein neues Konto einen alten Ordner
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password TEXT                 -- "salz:hash" (scrypt); leer, bis der Einmal-Link benutzt wurde
);
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS keys (  -- Zugangsschlüssel für Claude (nur /mcp), höchstens einer je Konto
    user_id INTEGER PRIMARY KEY, token TEXT NOT NULL UNIQUE, created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS feeds (  -- Link fürs Kalender-Abo (nur lesen), höchstens einer je Konto
    user_id INTEGER PRIMARY KEY, token TEXT NOT NULL UNIQUE, created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS links (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires REAL NOT NULL);
"""

# Name → (Fehlversuche, gezählt bis)
# shortcut: nur im Speicher und je Name, für einen Server-Prozess; bei mehreren in die Datenbank
_failures: dict[str, tuple[int, float]] = {}


@contextmanager
def _connect():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    conn = sqlite3.connect(config.DATA_DIR / "accounts.db")
    try:
        conn.executescript(SCHEMA)
        with conn:
            yield conn
    finally:
        conn.close()


def user_folder(user_id: int) -> Path:
    return config.DATA_DIR / "users" / str(user_id)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=5)


def _issue(conn, table: str, user_id: int, seconds: int) -> str:
    """Zufälliges Token ausstellen; gespeichert wird nur der Hash. Abgelaufene gleich aufräumen."""
    token = secrets.token_urlsafe(32)
    conn.execute(f"DELETE FROM {table} WHERE expires < ?", (time.time(),))
    conn.execute(f"INSERT INTO {table}(token, user_id, expires) VALUES (?, ?, ?)",
                 (_hash_token(token), user_id, time.time() + seconds))
    return token


def create_link(name: str) -> str:
    """Einmal-Token zum Setzen des Passworts; legt das Konto an, falls es den Namen noch nicht gibt."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]{2,30}", name):
        raise ServiceError("Name: 2–30 Buchstaben (ohne Umlaute), Ziffern, Punkt, Binde- oder Unterstrich")
    with _connect() as conn:
        conn.execute("INSERT OR IGNORE INTO users(name) VALUES (?)", (name,))
        user_id = conn.execute("SELECT id FROM users WHERE name = ?", (name,)).fetchone()[0]
        # Datenbank schon hier anlegen: die Oberfläche startet mit mehreren Anfragen gleichzeitig, und nur die
        # allererste darf die Datei als neu ansehen (sonst fehlt der Einrichtungsdialog)
        user_folder(user_id).mkdir(parents=True, exist_ok=True, mode=0o700)
        reset = config.user_dir.set(user_folder(user_id))
        try:
            db.init_db()
        finally:
            config.user_dir.reset(reset)
        conn.execute("DELETE FROM links WHERE user_id = ?", (user_id,))
        return _issue(conn, "links", user_id, LINK_SECONDS)


def set_password(token: str, password: str) -> str:
    """Passwort über den Einmal-Link setzen → neue Sitzung. Alle anderen Zugänge des Kontos enden (Sitzungen,
    Claude-Schlüssel, Kalender-Link) – zurückgesetzt wird auch, wenn jemand Fremdes hineingekommen ist."""
    if len(password) < MIN_PASSWORD:
        raise ServiceError(f"Das Passwort braucht mindestens {MIN_PASSWORD} Zeichen.")
    salt = secrets.token_bytes(16)
    stored = f"{salt.hex()}:{_scrypt(password, salt).hex()}"
    with _connect() as conn:
        row = conn.execute("DELETE FROM links WHERE token = ? AND expires > ? RETURNING user_id",
                           (_hash_token(token), time.time())).fetchone()
        if not row:
            raise ServiceError("Dieser Link ist abgelaufen oder wurde schon benutzt. Bitte um einen neuen.")
        conn.execute("UPDATE users SET password = ? WHERE id = ?", (stored, row[0]))
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (row[0],))
        conn.execute("DELETE FROM keys WHERE user_id = ?", (row[0],))
        conn.execute("DELETE FROM feeds WHERE user_id = ?", (row[0],))
        return _issue(conn, "sessions", row[0], SESSION_SECONDS)


def login(name: str, password: str) -> str:
    """→ neue Sitzung. Unbekannter Name und falsches Passwort sind weder an Meldung noch Dauer zu unterscheiden."""
    key, now = name.strip().lower(), time.time()
    for old in [k for k, (_, until) in list(_failures.items()) if until < now]:
        _failures.pop(old, None)
    count = _failures.get(key, (0, 0))[0]
    if count >= MAX_FAILURES:
        raise ServiceError("Zu viele Fehlversuche. Bitte in 15 Minuten noch einmal versuchen.")
    _failures[key] = count + 1, now + LOCK_SECONDS  # vor der Prüfung zählen: gilt auch für gleichzeitige Versuche
    with _connect() as conn:
        row = conn.execute("SELECT id, password FROM users WHERE name = ?", (key,)).fetchone()
    salt, _, expected = ((row and row[1]) or f"{'00' * 16}:").partition(":")
    if not hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)).hex(), expected):
        raise ServiceError("Name oder Passwort stimmt nicht.")
    _failures.pop(key, None)
    with _connect() as conn:
        return _issue(conn, "sessions", row[0], SESSION_SECONDS)


def user_for(session: str | None) -> int | None:
    if not session:
        return None
    with _connect() as conn:
        row = conn.execute("SELECT user_id FROM sessions WHERE token = ? AND expires > ?",
                           (_hash_token(session), time.time())).fetchone()
    return row[0] if row else None


def logout(session: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM sessions WHERE token = ?", (_hash_token(session),))


# --- Dauerhafte Zugänge ---
# table: "keys" (Schlüssel für Claude, nur /mcp) oder "feeds" (Link fürs Kalender-Abo, nur lesen)

def create_key(user_id: int, table: str = "keys") -> str:
    """Neuer Schlüssel; der bisherige gilt ab sofort nicht mehr."""
    key = secrets.token_urlsafe(32)
    with _connect() as conn:
        conn.execute(f"REPLACE INTO {table}(user_id, token, created) VALUES (?, ?, ?)",
                     (user_id, _hash_token(key), date.today().isoformat()))
    return key


def key_created(user_id: int, table: str = "keys") -> str | None:
    with _connect() as conn:
        row = conn.execute(f"SELECT created FROM {table} WHERE user_id = ?", (user_id,)).fetchone()
    return row[0] if row else None


def delete_key(user_id: int, table: str = "keys") -> None:
    with _connect() as conn:
        conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))


def user_for_key(key: str, table: str = "keys") -> int | None:
    with _connect() as conn:
        row = conn.execute(f"SELECT user_id FROM {table} WHERE token = ?", (_hash_token(key),)).fetchone()
    return row[0] if row else None


def names() -> list[str]:
    with _connect() as conn:
        return [r[0] for r in conn.execute("SELECT name FROM users ORDER BY name")]


def remove(name: str) -> None:
    with _connect() as conn:
        row = conn.execute("DELETE FROM users WHERE name = ? RETURNING id", (name,)).fetchone()
        if not row:
            raise ServiceError(f"Kein Konto „{name}“")
        conn.execute("DELETE FROM sessions WHERE user_id = ?", row)
        conn.execute("DELETE FROM links WHERE user_id = ?", row)
        conn.execute("DELETE FROM keys WHERE user_id = ?", row)
        conn.execute("DELETE FROM feeds WHERE user_id = ?", row)
    if user_folder(row[0]).exists():
        shutil.rmtree(user_folder(row[0]))


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.accounts", description="Konten der Online-Version verwalten")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("link", help="Konto anlegen oder Passwort zurücksetzen").add_argument("name")
    commands.add_parser("remove", help="Konto samt allen Daten löschen").add_argument("name")
    commands.add_parser("list", help="Konten anzeigen")
    args = parser.parse_args()
    if not config.ONLINE_HOST:
        sys.exit("TRAININGSAPP_ONLINE_HOST ist nicht gesetzt (siehe docs/online.md).")
    try:
        if args.command == "link":
            token = create_link(args.name)
            print(f"Einmal-Link für {args.name}, 7 Tage gültig – nur an diese Person schicken:")
            print(f"https://{config.ONLINE_HOST}/login#{token}/{args.name}")
        elif args.command == "remove":
            if input(f"Konto „{args.name}“ und alle Trainingsdaten endgültig löschen? Name zur Bestätigung: ") != args.name:
                sys.exit("Abgebrochen, nichts gelöscht.")
            remove(args.name)
            print("Gelöscht. Kopien in deinen Sicherungen musst du selbst entfernen.")
        else:
            print("\n".join(names()) or "Noch keine Konten")
    except ServiceError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
