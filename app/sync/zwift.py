"""Zwift: Workouts als .zwo-Datei in den lokalen Zwift-Ordner schreiben.

Zwift liest beim Start alle Dateien aus ~/Documents/Zwift/Workouts/<Zwift-ID>/
(Windows: oft unter OneDrive umgeleitet) und zeigt sie unter "Custom Workouts". Einen Kalender hat Zwift dafür nicht,
deshalb steht das Datum vorne im Dateinamen.
"""
import re
from pathlib import Path
from xml.sax.saxutils import quoteattr, escape

from ..workouts import flatten, step_target
from .maccal import target_text

def zwift_roots(home: Path | None = None) -> list[Path]:
    """Mögliche Zwift-Workout-Ordner: Dokumente lokal oder (Windows) per OneDrive umgeleitet, auch „Dokumente“."""
    home = home or Path.home()
    docs = [home / "Documents"]
    for onedrive in sorted(home.glob("OneDrive*")):  # „OneDrive“ bzw. „OneDrive - Firma“
        docs += [onedrive / "Documents", onedrive / "Dokumente"]
    return [d / "Zwift" / "Workouts" for d in docs]


def workouts_dir(configured: str = "", home: Path | None = None) -> Path:
    if configured:
        return Path(configured).expanduser()
    for root in zwift_roots(home):
        if root.is_dir():
            ids = sorted(p for p in root.iterdir() if p.is_dir() and p.name.isdigit())
            if ids:
                return ids[0]
    raise RuntimeError("Zwift-Workout-Ordner nicht gefunden. Bitte in den Einstellungen setzen.")


def _pct(value: float) -> str:
    return f"{float(value) / 100:.3f}"


NATIVE = {"ride": "power", "run": "pace"}  # Zwift steuert nur Watt (Rad) bzw. % der Schwellenpace (Laufen)


def _native(workout: dict, s: dict) -> bool:
    return bool(s.get("low")) and step_target(workout, s) == NATIVE.get(workout.get("sport"))


def _cadence(s: dict, attr: str = "Cadence") -> str:
    return f' {attr}="{round(sum(s["cadence"]) / 2)}"' if s.get("cadence") else ""


def _segment(workout: dict, s: dict, settings: dict) -> str:
    dur = int(s["duration"])
    if not _native(workout, s):
        # Puls o. Ä. kann Zwift nicht vorgeben → freier Abschnitt, das Ziel erscheint als Text im Workout
        text = target_text(workout, s, settings)
        event = f'<textevent timeoffset="0" message={quoteattr(text)}/>' if text else ""
        return f'<FreeRide Duration="{dur}"{_cadence(s)}>{event}</FreeRide>'
    low, high = s["low"], s.get("high") or s["low"]
    if s["kind"] == "warmup":
        return f'<Warmup Duration="{dur}" PowerLow="{_pct(low)}" PowerHigh="{_pct(high)}"{_cadence(s)}/>'
    if s["kind"] == "cooldown":
        # Abwärmen läuft von hoch nach niedrig
        return f'<Cooldown Duration="{dur}" PowerLow="{_pct(high)}" PowerHigh="{_pct(low)}"{_cadence(s)}/>'
    return f'<SteadyState Duration="{dur}" Power="{_pct((low + high) / 2)}"{_cadence(s)}/>'


def _segments(workout: dict, steps: list[dict], settings: dict) -> list[str]:
    out = []
    for s in steps:
        children = s.get("steps", [])
        if (s.get("kind") == "repeat" and len(children) == 2
                and all(c.get("kind") != "repeat" and _native(workout, c) for c in children)):
            on, off = children
            out.append(
                f'<IntervalsT Repeat="{int(s["count"])}" OnDuration="{int(on["duration"])}" '
                f'OffDuration="{int(off["duration"])}" '
                f'OnPower="{_pct((on["low"] + on["high"]) / 2)}" OffPower="{_pct((off["low"] + off["high"]) / 2)}"'
                f'{_cadence(on)}{_cadence(off, "CadenceResting")}/>'
            )
        elif s.get("kind") == "repeat":
            out.extend(_segment(workout, c, settings) for c in flatten([s]))
        else:
            out.append(_segment(workout, s, settings))
    return out


def to_zwo(workout: dict, settings: dict) -> str:
    sport = "run" if workout.get("sport") == "run" else "bike"
    body = "\n        ".join(_segments(workout, workout.get("steps", []), settings))
    return f"""<workout_file>
    <author>Trainingsapp</author>
    <name>{escape(workout.get("date", "") + " " + workout.get("name", "Workout"))}</name>
    <description>{escape(workout.get("description", ""))}</description>
    <sportType>{sport}</sportType>
    <tags><tag name={quoteattr("Trainingsapp")}/></tags>
    <workout>
        {body}
    </workout>
</workout_file>
"""


def _filename(workout: dict) -> str:
    slug = re.sub(r"[^A-Za-z0-9äöüÄÖÜß_-]+", "_", workout.get("name", "workout")).strip("_")
    return f"{workout['date']}_{slug}_{workout.get('id', 'neu')}.zwo"


def push(workout: dict, settings: dict) -> dict:
    if workout.get("sport") not in ("ride", "run"):
        raise RuntimeError("Zwift unterstützt nur Rad- und Lauf-Workouts.")
    # Hinweis: Beim Laufen interpretiert Zwift die Prozentwerte als % des Schwellentempos.
    target = workouts_dir(settings.get("zwift_dir", "")) / _filename(workout)
    target.write_text(to_zwo(workout, settings), encoding="utf-8")
    if (workout.get("sync") or {}).get("zwift", {}).get("path") != str(target):
        remove(workout)  # alte Datei erst weg, wenn die neue steht (bei gleichem Namen ist sie schon überschrieben)
    return {"path": str(target)}


def remove(workout: dict) -> None:
    path = (workout.get("sync") or {}).get("zwift", {}).get("path")
    if path and Path(path).exists():
        Path(path).unlink()
