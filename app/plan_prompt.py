"""KI-Auftrag für einen Trainingsblock: alles, was eine beliebige KI (ChatGPT, Gemini, Claude ohne MCP …) braucht,
um einen Plan als JSON für den Import zu schreiben – Athletenwerte, Soll-Stunden je Woche aus der Periodisierung,
Wochenmuster, Wettkämpfe und ein kompaktes Format (Kurzform für Schritte, Ernährung rechnet die App selbst).

Bewusst knapp gehalten: Je kürzer Auftrag und Antwort, desto weniger Tokens.
"""
from datetime import date, timedelta

from . import exercises, periodization, races as race_effects
from .templates import TEMPLATES, ZONES

SPORT_DE = {"swim": "Schwimmen", "ride": "Rad", "run": "Laufen", "row": "Rudern", "strength": "Kraft/Stabi",
            "mobility": "Mobility/Yoga"}
TYPE_DE = {"recovery": "Regeneration", "easy": "locker", "hard": "hart", "long": "lang"}
WEEKDAYS = [("mon", "Mo"), ("tue", "Di"), ("wed", "Mi"), ("thu", "Do"), ("fri", "Fr"), ("sat", "Sa"), ("sun", "So")]
# Je Schwerpunkt (Einstellung main_sport): Rolle der KI, Ausdauersportarten, typische Woche ohne festes Muster
COACH = {"triathlon": "Triathlon-Trainer*in", "run": "Lauftrainer*in", "ride": "Radsport-Trainer*in",
         "row": "Rudertrainer*in"}
SPORTS_FOR = {"triathlon": ("swim", "ride", "run"), "run": ("run",), "ride": ("ride",), "row": ("row",)}
TYPICAL_WEEK = {
    "triathlon": "typisch 2–3× Schwimmen, 2–3× Rad, 3–4× Laufen, 1–2× Kraft/Stabi",
    "run": "typisch 4–6× Laufen (davon 1–2 hart und ein langer Lauf), 1–2× Kraft/Stabi",
    "ride": "typisch 4–5× Rad (davon 1–2 hart und eine lange Ausfahrt), 1–2× Kraft/Stabi",
    "row": "typisch 4–6× Rudern (davon 1–2 hart und eine lange Einheit), 2× Kraft/Stabi",
}


def _pace(sec: float) -> str:
    sec = round(sec)
    return f"{sec // 60}:{sec % 60:02d}"


def _hours(h: float) -> str:
    return f"{h:.1f}".replace(".", ",") + " h"


def _num(value) -> str:
    return f"{float(value):g}".replace(".", ",") if value else ""


PERCENT_OF = {"ride": "Rad % FTP", "run": "Laufen % der Schwellengeschwindigkeit",
              "swim": "Schwimmen % der CSS-Geschwindigkeit", "row": "Rudern % der Schwellengeschwindigkeit (500-m-Split)"}


def _thresholds(s: dict, sports: tuple[str, ...]) -> str:
    """Schwellen nur für die Sportarten, die trainiert werden."""
    parts = []
    if "ride" in sports:
        parts += [f"FTP {s['ftp']} W", f"LTHR Rad {s['lthr_ride']}"]
    if "run" in sports:
        parts += [f"Schwelle Laufen {_pace(s['threshold_pace'])}/km", f"LTHR Laufen {s['lthr_run']}"]
    if "swim" in sports:
        parts.append(f"CSS {_pace(s['css'])}/100 m")
    if "row" in sports:
        parts += [f"Schwelle Rudern {_pace(s['row_pace'])}/500 m", f"LTHR Rudern {s['lthr_row']}"]
    return " · ".join(parts + [f"Max-Puls {s['max_hr']}"])


def _example_steps(sport: str) -> str:
    """Beispiel für die Kurzform mit den Zonen der Sportart (Einwärmen, 4 × 8 min Schwelle, Ausfahren)."""
    z = ZONES[sport]
    return (f"w15@{z['rec'][0]}-{z['endu'][1]}, 4x(i8@{z['thr'][0]}-{z['thr'][1]}, r4@{z['off'][0]}-{z['off'][1]}), "
            f"c10@{z['rec'][0]}-{z['endu'][0]}")


def _zones(sport: str) -> str:
    z = ZONES[sport]
    names = [("rec", "Reg"), ("endu", "locker"), ("race", "Renntempo"), ("tempo", "Tempo"), ("ss", "SweetSpot"),
             ("thr", "Schwelle"), ("vo2", "VO2max")]
    return ", ".join(f"{label} {z[k][0]}-{z[k][1]}" for k, label in names)


def _slots(slots: list) -> str:
    return ", ".join(x if isinstance(x, str) else f"{x[0]}–{x[1]}" for x in slots)


def build(settings: dict, start: date, weeks: int, race_list: list[dict], ctl: float | None = None,
          past_hours: list[float] | None = None, busy: dict | None = None, notes: str = "",
          default_pattern: dict | None = None) -> str:
    """Auftragstext für `weeks` Wochen ab dem Montag `start`.

    busy: belegte Zeiten je Tag aus Kalendern (availability.busy), notes: eigene Angaben, wann trainiert werden
    kann. Das Wochenmuster steht nur drin, wenn es vom Standard (default_pattern) abweicht, also bewusst gesetzt ist –
    sonst verteilt die KI die Einheiten selbst nach den Regeln und freien Zeiten."""
    s = settings
    main = s.get("main_sport") if s.get("main_sport") in COACH else "triathlon"
    sports = SPORTS_FOR[main]
    lines = [f"Du bist erfahrene*r {COACH[main]}. Erstelle meinen nächsten Trainingsblock als JSON für meine "
             "Trainingsapp. Antworte NUR mit dem JSON, ohne Erklärungen.", "", "## Ich"]
    lines.append(f"Gewicht {_num(s.get('weight')) or '?'} kg · {_thresholds(s, sports)}")
    if s.get("goal_date"):
        days = (date.fromisoformat(s["goal_date"]) - start).days
        race_label = periodization.RACE_TYPES.get(s.get("race_type"), "Wettkampf")
        lines.append(f"Saisonziel: {s.get('goal_name') or 'Wettkampf'} ({race_label}) "
                     f"am {date.fromisoformat(s['goal_date']):%d.%m.%Y}, {days // 7} Wochen nach Blockbeginn")
    if ctl is not None:
        recent = f", Trainingsstunden der letzten Wochen (alle Einheiten, älteste zuerst): {' / '.join(_hours(h) for h in past_hours)}" if past_hours else ""
        lines.append(f"Fitness (CTL) aktuell {round(ctl)}{recent}")

    example = "ride" if main == "triathlon" else sports[0]  # Sportart der Beispiel-Einheit im Format
    names = ["bike" if x == "ride" else x for x in sports]  # so heißt Radfahren nach außen
    lines += ["", "## Vorgaben der App je Woche (Soll = alle Einheiten zusammen, auch Kraft/Stabi und Mobility)"]
    end = start + timedelta(weeks=weeks, days=-1)
    for i in range(weeks):
        monday = start + timedelta(weeks=i)
        info = periodization.week_info(s, monday)
        kind = "Entlastungswoche" if info["recovery"] else "Rennwoche" if info["race_week"] else \
            f"Belastung {info['cycle_week']}/{info['cycle_len']}" if info["cycle_week"] else "Belastung"
        extra = f" · {info['heat_sessions']} Hitzeeinheiten (locker, warm, ohne Ventilator)" if info["heat"] else ""
        lines.append(f"- Woche {i + 1} (ab {monday:%d.%m.}): {info['block_name']}, {kind}, Soll {_hours(info['target_hours'])}"
                     f" – {info['focus']}{extra}")

    pattern = s.get("week_pattern") or {}
    own_pattern = bool(pattern) and pattern != default_pattern
    if own_pattern:
        lines += ["", "## Mein übliches Wochenmuster (Orientierung; leer = Ruhetag)"]
        lines.append(" · ".join(f"{label}: " + (", ".join(f"{SPORT_DE.get(x['sport'], x['sport'])} {TYPE_DE.get(x['type'], x['type'])}"
                                                          for x in pattern.get(key, [])) or "Ruhe")
                               for key, label in WEEKDAYS))

    if notes.strip() or busy:
        lines += ["", "## Wann ich trainieren kann"]
        if notes.strip():
            lines.append(notes.strip())
        if busy:
            lines.append("Belegt laut Kalender (dort keine Einheiten; ca. 30 min Puffer für Weg und Umziehen):")
            for day, slots in sorted(busy.items()):
                if start <= day <= end:
                    lines.append(f"- {['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So'][day.weekday()]} {day:%d.%m.}: {_slots(slots)}")

    in_range = [r for r in race_list if start.isoformat() <= r["date"] <= (end + timedelta(days=14)).isoformat()]
    if in_range:
        lines += ["", "## Wettkämpfe im Zeitraum"]
        for r in in_range:
            p = race_effects.profile(r)
            note = f" – {p['taper']} Tage locker davor, danach {p['rest']} Tage Ruhe und {p['recovery']} Tage nur locker"
            lines.append(f"- {date.fromisoformat(r['date']):%d.%m.%Y} {r['name']} ({r.get('priority', 'A')}){note}")

    lines += ["", "## Regeln",
              "- Soll-Stunden je Woche ±10 % einhalten; ca. 80 % locker (unter der ersten Schwelle).",
              "- " + ("Mein Wochenmuster als Grundgerüst, an freie Zeiten anpassen." if own_pattern else
                      f"Kein festes Wochenmuster: Einheiten selbst auf die Woche verteilen – {TYPICAL_WEEK[main]}, "
                      "mindestens ein Ruhetag; lange Einheiten dort, wo viel Zeit frei ist (oft am Wochenende)."),
              "- Jede Ausdauereinheit bekommt eine \"time\" in einem freien Zeitfenster; die Dauer muss hineinpassen.",
              *([] if s.get("own_spacing_rules") else  # Abstände regelt der Nutzer selbst (eigene Skills)
                ["- Harte Einheiten derselben Sportart mindestens 48 h auseinander, pro Tag höchstens eine harte "
                 "Einheit."]),
              *(["- Kein harter Lauf am Tag nach der längsten Radeinheit."] if main == "triathlon" else []),
              "- Kraft nicht am Vortag harter Intervalle.",
              "- Entlastungswoche wirklich locker und kürzer.",
              "- Wettkämpfe: Tag davor kurz mit Steigerungen, danach Erholung.",
              "- Ernährung NICHT angeben – die App berechnet Kohlenhydrate, Trinken und Eiweiß selbst.",
              "", "## JSON-Format (genau so)",
              f'{{"name":"Block ab {start:%d.%m.}","start":"{start.isoformat()}","weeks":[{{"week":1,"days":{{'
              '"tue":[W,W],"sat":[W]}}]}',
              f'W = {{"sport":"{"bike" if example == "ride" else example}","name":"Schwelle 4x8","time":"07:00","steps":"{_example_steps(example)}"}}',
              f'  oder {{"sport":"{names[-1]}","template":"endurance","minutes":60,"name":"Grundlage locker"}}',
              '  Kraft: {"sport":"strength","template":"stabi","minutes":40} · Mobility: {"sport":"mobility",'
              '"template":"mobility","minutes":25}',
              '  Kraft mit eigenen Übungen: zusätzlich "circuit":{"work":40,"rest":20,"rounds":3,"round_rest":60,'
              '"exercises":[{"name":"Seitstütz","garmin":"PLANK/SIDE_PLANK"},{"name":"Goblet-Kniebeuge",'
              '"garmin":"SQUAT/GOBLET_SQUAT","reps":10,"weight":12}]} (Sekunden; reps = Wiederholungen, weight in kg)',
              '- "garmin" nur mit diesen Kennungen (sonst weglassen, dann zählt der Name): '
              + ", ".join(exercises.COMMON) + ".",
              f"- sport: {' | '.join(names)} | strength | mobility. Tage: mon…sun. \"description\" (kurz) optional.",
              "- steps (Kurzform): w=Einwärmen, i=Intervall, r=Erholung, s=Konstant, c=Ausfahren; Zahl = Minuten, "
              "mit s = Sekunden (r20s); @von-bis in %; 4x(…) = Wiederholung.",
              "- Schritt mit eigenem Ziel: hr / pace / power hinter die % (w15@70-80hr = Einwärmen nach % LTHR), "
              "sonst gilt das \"target\" des Workouts.",
              "- Trittfrequenz nur wenn nötig: dahinter z. B. 90rpm oder 85-95rpm (i8@90-95 90rpm).",
              "- % bedeutet: " + ", ".join(PERCENT_OF[x] for x in sports) + " (mehr % = schneller)."
              + (" Schwimmpausen ohne %." if "swim" in sports else ""),
              *(f"- Zonen {SPORT_DE[x]}: {_zones(x)}" for x in sports),
              f"- template + minutes statt steps: {', '.join(TEMPLATES)}"]
    return "\n".join(lines)
