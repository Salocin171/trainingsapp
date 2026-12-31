"""Zonenrechner: Schwellen und Trainingszonen aus Wettkampf- und Testergebnissen schätzen.

Reine Funktionen ohne Datenbank. Jede Schätzung nennt ihr Modell; wo es mehrere gibt, zeigt der Rechner alle und als
„wahrscheinliche Zone 2“ den Bereich, in dem sie übereinstimmen (Schnittmenge). Die Modelle:

Laufen
    Daniels-VDOT (Daniels & Gilbert, „Oxygen Power“ 1979; Daniels' Running Formula): Sauerstoffkosten
    VO2 = −4,60 + 0,182258·v + 0,000104·v² (v in m/min) und Ausnutzung
    %VO2max = 0,8 + 0,1894393·e^(−0,012778·t) + 0,2989558·e^(−0,1932605·t) (t in min); VDOT = VO2 / %VO2max.
    Trainingsbereiche in % des VDOT: Easy 59–74, Marathon 75–84, Threshold 83–88, Interval 95–100.
    Riegel (American Scientist 1981): t2 = t1·(d2/d1)^1,06 – mit mehreren Ergebnissen wird der persönliche Exponent
    per Regression (log t gegen log d) bestimmt.
    Schwellentempo = Tempo, das man ca. 60 min halten kann (wie die FTP beim Rad).
    Friel-Tempozonen in % des Schwellentempos (Zeit pro km): Z2 114–129 %.
Rad
    FTP = 95 % der 20-min-Leistung (Allen & Coggan), 75 % der besten Minute im Rampentest (TrainerRoad, Zwift),
    Critical Power aus zwei Ausbelastungen (2-Parameter-Modell). Coggan-Zonen in % FTP: Grundlage 56–75.
Schwimmen
    CSS = (400 m − 200 m) / (Zeit 400 − Zeit 200) (Swim Smooth, nach Wakayoshi 1992); allgemein die kritische
    Geschwindigkeit aus zwei Strecken.
Rudern
    „Paul's Law“: Split pro 500 m steigt je Verdopplung der Strecke um ca. 5 s (S = 16,6·log10(d2/d1)); mit
    mehreren Ergebnissen der persönliche Anstieg.
Puls
    Aus dem Zonenmodell der Sportart (ZONE_MODEL, % LTHR): Rad Z2 69–83 % (Coggan), Laufen Z2 82–89 % (Friel, Untergrenze
    eigene Ableitung), Rudern wie Rad; ohne LTHR die Garmin-Standardzonen in % des Maximalpulses: Z2 60–70 %. Zonen
    ohne Lücken: jede beginnt bei ihrer Prozentgrenze (kaufmännisch gerundet) und endet 1 bpm vor der nächsten – so
    gehört jeder Pulswert zu genau einer Zone.
Schwimmen: CSS nur aus Belastungen bis 30 min (kritische Geschwindigkeit gilt für Belastungen von wenigen bis ca.
    30 Minuten); längere zeigt der Rechner nur zum Vergleich.
VO2max (ml/kg/min), je Sportart mehrere Schätzungen; Vorschlag = Bereich, in dem sich die meisten überlappen
    Laufen: Daniels-VDOT (aus den Laufzeiten; „effektive“ VO2max inkl. Laufökonomie), Cooper-Test
    (Cooper 1968: VO2max = (Strecke in 12 min − 504,9) / 44,73), Herzfrequenz-Verhältnis (Uth et al. 2004:
    15,3 · HFmax / HFRuhe, abgeleitet an trainierten Männern), Garmin/Firstbeat zum Vergleich.
    Rad: FRIEND-Gleichung (Kokkinos et al. 2018: 1,74 · Watt·6,12 / kg + 3,5 aus der Spitzenleistung im Rampentest),
    5-min-Test (Sitko et al. 2022: 16,6 + 8,87 · W/kg; unterschätzt Trainierte laut Kreuzvalidierung 2024),
    Garmin. Rudern: Concept2/Hagerman aus der 2000-m-Zeit (Y = a − b · Zeit in min, L/min → ÷ kg).
Zonen der App (templates.ZONES) stehen immer mit dabei – danach richten sich die Workouts.
"""
import re
from bisect import bisect_left
from datetime import date
from functools import lru_cache
from itertools import accumulate
from math import exp, log, log10, sqrt
from statistics import median, pstdev


def _goals() -> dict:
    """Trainingsziele der Vorlagen (templates.ZONES) – spät importiert: templates → workouts → zones."""
    from .templates import ZONES
    return ZONES

# --- Laufen: Daniels-VDOT --------------------------------------------------------------------------------------------

DANIELS = {  # Trainingsbereiche in % des VDOT
    "E": ("Easy (locker)", 0.59, 0.74),
    "M": ("Marathon", 0.75, 0.84),
    "T": ("Threshold (Schwelle)", 0.83, 0.88),
    "I": ("Interval", 0.95, 1.00),
}
RACES = {"5k": 5000, "10k": 10000, "half": 21097.5, "marathon": 42195}
RACE_LABEL = {"5k": "5 km", "10k": "10 km", "half": "Halbmarathon", "marathon": "Marathon"}
VDOT_MINUTES = (3.5, 300)  # Gültigkeitsbereich der Formeln (Renndauer)
VDOT_TABLE_MIN = 30        # Daniels' Tabellen beginnen bei VDOT 30 – darunter rechnet die Formel weiter (Schätzung)
RIEGEL_EXPONENT = 1.06
RIEGEL_RANGE = (1.0, 1.25)  # plausible persönliche Exponenten; außerhalb passen die Ergebnisse nicht zusammen
FRIEL_PACE = [("Z1", 1.29, None), ("Z2", 1.14, 1.29), ("Z3", 1.06, 1.13), ("Z4", 0.99, 1.05), ("Z5", None, 0.99)]
THRESHOLD_MINUTES = 60


def vo2_cost(v: float) -> float:
    """Sauerstoffkosten (ml/kg/min) bei v m/min."""
    return -4.60 + 0.182258 * v + 0.000104 * v * v


def vo2_fraction(minutes: float) -> float:
    """Anteil der VO2max, den man über `minutes` halten kann."""
    return 0.8 + 0.1894393 * exp(-0.012778 * minutes) + 0.2989558 * exp(-0.1932605 * minutes)


def vdot(meters: float, seconds: float) -> float:
    minutes = seconds / 60
    return vo2_cost(meters / minutes) / vo2_fraction(minutes)


def velocity_for(vo2: float) -> float:
    """m/min, bei der die Sauerstoffkosten `vo2` betragen (Umkehrung von vo2_cost)."""
    a, b, c = 0.000104, 0.182258, -4.60 - vo2
    return (-b + sqrt(b * b - 4 * a * c)) / (2 * a)


def predict_seconds(vdot_value: float, meters: float) -> float:
    """Wettkampfzeit über `meters` für einen VDOT (Bisektion: je länger, desto kleiner der benötigte VDOT)."""
    lo, hi = 1.0, 1500.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if vdot(meters, mid * 60) > vdot_value:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2 * 60


def pace_per_km(m_per_min: float) -> float:
    return 60000 / m_per_min


def _fit_loglog(points: list[tuple[float, float]]) -> tuple[float, float] | None:
    """Regression log y = a + b·log x → (a, b); braucht zwei verschiedene x."""
    if len({x for x, _ in points}) < 2:
        return None
    xs, ys = [log(x) for x, _ in points], [log(y) for _, y in points]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
    return my - b * mx, b


def intersect(ranges: list[tuple[float, float]], min_width: float = 0) -> tuple[float, float] | None:
    """Schnittmenge von (unten, oben)-Bereichen, None wenn leer bzw. schmaler als min_width."""
    lo, hi = max(r[0] for r in ranges), min(r[1] for r in ranges)
    return (lo, hi) if hi - lo >= min_width else None


def consensus(ranges: list[tuple[float, float]], min_width: float = 0) -> dict:
    """Wahrscheinlicher Bereich: Schnittmenge aller Modelle, sonst der Median der Grenzen."""
    both = intersect(ranges, min_width)
    if both:
        return {"low": both[0], "high": both[1], "method": "Schnittmenge aller Modelle"}
    return {"low": median(r[0] for r in ranges), "high": median(r[1] for r in ranges),
            "method": "Modelle widersprechen sich – Mittelwert der Grenzen"}


def _confidence(n: int, spread: float | None, tight: float, loose: float) -> dict:
    if n == 0:
        return {"level": "none", "text": "Keine Ergebnisse eingegeben."}
    if n == 1:
        return {"level": "medium", "text": "Ein Ergebnis – mit einem zweiten über eine andere Strecke wird die Schätzung genauer."}
    if spread is not None and spread <= tight:
        return {"level": "high", "text": "Deine Ergebnisse passen gut zusammen."}
    if spread is not None and spread <= loose:
        return {"level": "medium", "text": "Deine Ergebnisse streuen etwas."}
    return {"level": "low", "text": "Deine Ergebnisse passen schlecht zusammen – älter, anderer Formstand oder anderes Gelände?"}


def run(results: list[dict], settings: dict) -> dict | None:
    """results: [{"meters", "seconds", "label"?}] → Schwellentempo, VDOT, Prognosen, Zonen."""
    entered = [r for r in results if not r.get("off") and (r.get("meters") or 0) > 0 and (r.get("seconds") or 0) > 0]
    valid = [r for r in entered if VDOT_MINUTES[0] * 60 <= r["seconds"] <= VDOT_MINUTES[1] * 60]
    dropped = [{"meters": r["meters"], "seconds": r["seconds"],
                "reason": "kürzer als 3,5 min" if r["seconds"] < VDOT_MINUTES[0] * 60 else "länger als 5 h"}
               for r in entered if r not in valid]  # außerhalb der Daniels-Formeln: zeigen statt still weglassen
    if not valid:
        return {"dropped": dropped, "vdot": None} if dropped else None
    for r in valid:
        r["vdot"] = round(vdot(r["meters"], r["seconds"]), 1)
    fit = _fit_loglog([(r["meters"], r["seconds"]) for r in valid])
    b = fit[1] if fit else None
    if fit and RIEGEL_RANGE[0] <= b <= RIEGEL_RANGE[1]:  # persönliche Ausdauerkurve: Strecke für 60 min
        d60 = exp((log(THRESHOLD_MINUTES * 60) - fit[0]) / b)
        basis = f"persönliche Kurve aus {len(valid)} Ergebnissen (60 min ≈ {d60 / 1000:.1f} km)".replace(".", ",")
        value = vdot(d60, THRESHOLD_MINUTES * 60)
    elif fit:  # Ergebnisse widersprechen sich (z. B. lange Strecke schneller als kurze)
        value = median(vdot(r["meters"], r["seconds"]) for r in valid)
        basis, b = "Median der Ergebnisse (die Zeiten ergeben keine plausible Kurve)", None
    else:
        value, basis = vdot(valid[0]["meters"], valid[0]["seconds"]), "ein Ergebnis"
    threshold = pace_per_km(velocity_for(value * vo2_fraction(THRESHOLD_MINUTES)))
    spread = pstdev([r["vdot"] for r in valid]) if len(valid) > 1 else None

    paces = {k: {"label": label, "fast": pace_per_km(velocity_for(value * hi)), "slow": pace_per_km(velocity_for(value * lo))}
             for k, (label, lo, hi) in DANIELS.items()}
    endu = _goals()["run"]["endu"]
    models = [
        {"name": "Daniels Easy", "detail": "59–74 % des VDOT", "fast": paces["E"]["fast"], "slow": paces["E"]["slow"]},
        {"name": "Friel Zone 2", "detail": "114–129 % des Schwellentempos", "fast": threshold * 1.14, "slow": threshold * 1.29},
        {"name": "Grundlage der App", "detail": f"{endu[0]}–{endu[1]} % der Schwellengeschwindigkeit",
         "fast": threshold / (endu[1] / 100), "slow": threshold / (endu[0] / 100)},
    ]
    low, high = zone_range("run", 2)
    zone2 = {"fast": threshold / (high / 100), "slow": threshold / (low / 100),
             "method": f"Zonenmodell der App: {low:g}–{high:g} % der Schwellengeschwindigkeit (wie Vorlagen, Puls-Zone 2 "
                       f"und Analyse)"}

    riegel = None
    if b is not None:
        text = ("wie üblich" if abs(b - RIEGEL_EXPONENT) <= 0.01 else
                "du verlierst auf längeren Strecken weniger Tempo als üblich – eher ausdauerstark" if b < RIEGEL_EXPONENT else
                "du verlierst auf längeren Strecken mehr Tempo als üblich – entweder ist die Ausdauer dein Engpass oder ein "
                "langes Rennen lief nicht nach Plan (Einbruch, Pacing); zum Prüfen das Ergebnis abwählen")
        riegel = {"exponent": round(b, 3), "usual": RIEGEL_EXPONENT, "text": text}
    return {
        "vdot": round(value, 1), "basis": basis, "results": valid, "threshold_pace": round(threshold),
        "predictions": {k: round(predict_seconds(value, m)) for k, m in RACES.items()},
        "daniels": {k: {**p, "fast": round(p["fast"]), "slow": round(p["slow"])} for k, p in paces.items()},
        "friel": [{"zone": z, "fast": round(threshold * lo) if lo else None, "slow": round(threshold * hi) if hi else None}
                  for z, lo, hi in FRIEL_PACE],
        "models": [{**m, "fast": round(m["fast"]), "slow": round(m["slow"])} for m in models],
        "zone2": {**zone2, "fast": round(zone2["fast"]), "slow": round(zone2["slow"])},
        "riegel": riegel,
        "confidence": _confidence(len(valid), spread, 1.5, 3.0),
        "current": settings.get("threshold_pace"),
        "dropped": dropped,
        **({"note": f"VDOT unter {VDOT_TABLE_MIN} liegt unter Daniels' Tabellen – die Formel rechnet weiter, die Werte "
                    "sind eine Schätzung."} if value < VDOT_TABLE_MIN else {}),
    }


# --- Rad --------------------------------------------------------------------------------------------------------------

COGGAN = [("Z1 Regeneration", 0, 55), ("Z2 Grundlage", 56, 75), ("Z3 Tempo", 76, 90), ("Z4 Schwelle", 91, 105),
          ("Z5 VO2max", 106, 120), ("Z6 Anaerob", 121, 150), ("Z7 Neuromuskulär", 151, None)]


def critical_power(p1: float, t1: float, p2: float, t2: float) -> float:
    """2-Parameter-Modell: Arbeit = CP·t + W′ → CP aus zwei Ausbelastungen (Leistung in W, Dauer in s)."""
    return (p2 * t2 - p1 * t1) / (t2 - t1)


def ride(inputs: dict, settings: dict, own_estimates: list[dict] | None = None) -> dict | None:
    """inputs: ftp (bekannt), p20 (20-min-Test), ramp (beste Minute im Rampentest), p12 + p1 (12-min-Test nach
    1 min Sprint und 20 min locker), cp_short/cp_short_min,
    cp_long/cp_long_min (zwei Ausbelastungen). own_estimates: FTP-Schätzungen aus der eigenen Leistungskurve."""
    candidates = []
    if inputs.get("ftp"):
        candidates.append({"method": "Bekannte FTP", "watts": float(inputs["ftp"])})
    if inputs.get("p20"):
        candidates.append({"method": "95 % des 20-min-Tests", "watts": 0.95 * inputs["p20"]})
    if inputs.get("ramp"):
        candidates.append({"method": "75 % der besten Minute im Rampentest", "watts": 0.75 * inputs["ramp"]})
    if inputs.get("p12") and inputs.get("p1"):
        candidates.append({"method": "12-min-Test − 5 % der Sprint-Minute", "watts": inputs["p12"] - 0.05 * inputs["p1"]})
    s, l = inputs.get("cp_short"), inputs.get("cp_long")
    ts, tl = (inputs.get("cp_short_min") or 3) * 60, (inputs.get("cp_long_min") or 12) * 60
    if s and l and tl > ts:
        candidates.append({"method": f"Critical Power ({ts / 60:g} + {tl / 60:g} min)", "watts": critical_power(s, ts, l, tl)})
    for e in own_estimates or []:
        candidates.append({"method": f"Deine Daten: {e['method']}", "watts": float(e["watts"]), "own": True})
    candidates = [c for c in candidates if c["watts"] > 0]
    if not candidates:
        return None
    ftp = median(c["watts"] for c in candidates)
    spread = pstdev([c["watts"] for c in candidates]) / ftp * 100 if len(candidates) > 1 else None
    endu = _goals()["ride"]["endu"]
    models = [
        {"name": "Coggan Grundlage", "detail": "56–75 % FTP", "low": 0.56 * ftp, "high": 0.75 * ftp},
        {"name": "Grundlage der App", "detail": f"{endu[0]}–{endu[1]} % FTP", "low": endu[0] / 100 * ftp, "high": endu[1] / 100 * ftp},
    ]
    low, high = zone_range("ride", 2)  # Coggan zählt in ganzen Prozent: Z2 endet bei 75 %, Z3 beginnt bei 76 %
    zone2 = {"low": low / 100 * ftp, "high": (high - 1) / 100 * ftp,
             "method": f"Zonenmodell der App: Coggan {low:g}–{high - 1:g} % FTP"}
    return {
        "ftp": round(ftp), "candidates": [{**c, "watts": round(c["watts"])} for c in candidates],
        "basis": "Median aller Schätzungen" if len(candidates) > 1 else candidates[0]["method"],
        "zones": [{"zone": z, "low": round(lo / 100 * ftp), "high": round(hi / 100 * ftp) if hi else None} for z, lo, hi in COGGAN],
        "models": [{**m, "low": round(m["low"]), "high": round(m["high"])} for m in models],
        "zone2": {"low": round(zone2["low"]), "high": round(zone2["high"]), "method": zone2["method"]},
        "confidence": _confidence(len(candidates), spread, 3.0, 6.0),
        "current": settings.get("ftp"),
    }


# --- Schwimmen --------------------------------------------------------------------------------------------------------

CSS_MAX_SECONDS = 30 * 60  # kritische Geschwindigkeit gilt für Belastungen bis ≈ 30 min (Swim Smooth: CSS ≈ 1500-m-Tempo);
# nach Dauer statt Strecke: für langsamere Schwimmer dauern 1500 m 40 min und mehr


def critical_speed(results: list[dict]) -> float | None:
    """m/s aus mindestens zwei Strecken: Steigung der Geraden Strecke = CS·Zeit + D′ (Regression)."""
    pts = [(r["seconds"], r["meters"]) for r in results if (r.get("meters") or 0) > 0
           and 0 < (r.get("seconds") or 0) <= CSS_MAX_SECONDS and not r.get("off")]
    if len({t for t, _ in pts}) < 2:
        return None
    mt, md = sum(t for t, _ in pts) / len(pts), sum(d for _, d in pts) / len(pts)
    cs = sum((t - mt) * (d - md) for t, d in pts) / sum((t - mt) ** 2 for t, _ in pts)
    return cs if cs > 0 else None


def _pace_zones(threshold: float, sport: str, unit: float) -> list[dict]:
    """Zonen Z1–Z5 des Zonenmodells als Tempo (Sekunden pro `unit` m) aus dem Schwellentempo; Z1 ohne untere, Z5 ohne
    obere Grenze (None)."""
    out = []
    for i in range(1, 6):
        low, high = zone_range(sport, i)
        out.append({"zone": f"Z{i} {ZONE_NAMES[i - 1]}", "fast": round(threshold / (high / 100)) if high else None,
                    "slow": round(threshold / (low / 100)) if low else None})
    return out


def swim(results: list[dict], settings: dict) -> dict | None:
    results = [r for r in results if not r.get("off") and (r.get("meters") or 0) > 0 and (r.get("seconds") or 0) > 0]
    used = [r for r in results if r["seconds"] <= CSS_MAX_SECONDS]
    cs = critical_speed(used)
    if not cs:
        return None
    css = 100 / cs  # Sekunden pro 100 m
    low, high = zone_range("swim", 2)
    zone2 = {"fast": round(css / (high / 100)), "slow": round(css / (low / 100)),
             "method": f"Zonenmodell der App: Coquelin {low:g}–{high:g} % der CSS-Geschwindigkeit"}
    long = [{"meters": r["meters"], "seconds": r["seconds"], "pace": round(r["seconds"] / r["meters"] * 100)}
            for r in results if r["seconds"] > CSS_MAX_SECONDS]
    return {"css": round(css), "basis": "kritische Geschwindigkeit aus " + " und ".join(f"{r['meters']:g} m" for r in used),
            "zones": _pace_zones(css, "swim", 100), "zone2": zone2, "current": settings.get("css"), "long": long,
            "confidence": {"level": "high", "text": "Gerade durch alle Strecken."} if len(used) > 2 else
            {"level": "medium", "text": "Zwei Strecken – wie der klassische CSS-Test (400 m und 200 m)."}}


# --- Rudern -----------------------------------------------------------------------------------------------------------

PAULS_LAW = 5 / log10(2)  # ≈ 16,6 s Split-Anstieg pro Zehnfachen der Strecke = 5 s je Verdopplung


def row(results: list[dict], settings: dict) -> dict | None:
    valid = [r for r in results if not r.get("off") and (r.get("meters") or 0) > 0 and (r.get("seconds") or 0) > 0]
    if not valid:
        return None
    splits = [(r["meters"], r["seconds"] / r["meters"] * 500) for r in valid]
    k, basis = PAULS_LAW, "Paul's Law (+5 s je Verdopplung)"
    if len({d for d, _ in splits}) >= 2:  # persönlicher Anstieg: Split = a + k·log10(Strecke)
        xs, ys = [log10(d) for d, _ in splits], [s for _, s in splits]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        k = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
        basis = f"persönlicher Anstieg {k * log10(2):.1f} s je Verdopplung".replace(".", ",")
    ref_d, ref_split = max(splits, key=lambda s: s[0])  # längste Strecke liegt am nächsten an 60 min
    split_at = lambda d: ref_split + k * log10(d / ref_d)  # noqa: E731
    lo, hi = 100.0, 100000.0
    for _ in range(80):  # Strecke, die man 60 min lang rudert
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if mid / 500 * split_at(mid) < THRESHOLD_MINUTES * 60 else (lo, mid)
    threshold = split_at(lo)
    low, high = zone_range("row", 2)
    return {"threshold_pace": round(threshold), "basis": basis, "zones": _pace_zones(threshold, "row", 500),
            "zone2": {"fast": round(threshold / (high / 100)), "slow": round(threshold / (low / 100)),
                      "method": f"Zonenmodell der App: {low:.0f}–{high:.0f} % der Schwellengeschwindigkeit (= 56–75 % "
                                "der Schwellenleistung, Leistung ~ Tempo³)"},
            "k_per_doubling": round(k * log10(2), 1), "current": settings.get("row_pace"),
            "confidence": {"level": "medium", "text": "Persönlicher Anstieg aus deinen Strecken."} if len(valid) > 1 else
            {"level": "medium", "text": "Ein Ergebnis – mit einer zweiten Strecke rechnet die App mit deinem persönlichen Anstieg."}}


# --- Ein Zonenmodell je Sportart --------------------------------------------------------------------------------------

# Die einzige Quelle für Zonen Z1–Z5, die Einordnung locker/mittel/hart und die Umrechnung zwischen Leistung bzw. Tempo
# und Puls. Je Sportart die Untergrenzen von Z2…Z5 – lückenlos, jeder Wert gehört zu genau einer Zone:
#   signal    Rad: % FTP. Rudern: % der Schwellenleistung – Tempo-% vorher umrechnen (Leistung ~ v³, Concept2:
#             Watt = 2,80 / Tempo³). Laufen: % der Schwellengeschwindigkeit (mehr % = schneller). Schwimmen: % der
#             CSS-Geschwindigkeit.
#   hr        % der LTHR dieser Sportart. Schwimmen ohne Puls (am Handgelenk unter Wasser ungenau).
#   moderate  ab hier „mittel“ = Untergrenze von Z3.
#   hard      ab hier „hart“ = Untergrenze des Sweet Spots der Vorlagen (templates.ZONES[sport]["ss"], Rudern als
#             Leistung): Tempo zählt als mittel, Sweet Spot, Schwelle und VO2max als hart.
# Quellen:
#   Rad       Allen & Coggan, „Power Training Levels“ (TrainingPeaks): Leistung ab 56/76/91/106 % FTP, dazu ihre
#             Pulsspalte ab 69/84/95/106 % der Schwellen-Herzfrequenz.
#   Rudern    dieselben Stufen auf die Schwellenleistung – Three Rivers Rowing ordnet UT2/UT1/AT/TR genau so zu
#             (56–75/76–90/91–105/106–120 % der kritischen Leistung). Die Pulsspalte von Coggan ist eigene Ableitung:
#             British Rowing rechnet in % der Herzfrequenzreserve, Concept2 nennt keine festen Pulszonen.
#   Laufen    Tempo nach Friel: Z3 ab 113 %, Z4 ab 105 %, Z5 ab 99 % der Schwellenzeit = 88/95/101 % der
#             Geschwindigkeit; Z2 ab 72 % = Grundlage der Vorlagen (Friel: ab 77,5 %). Puls nach Friel ab 90/95/100 %
#             LTHR für Z3–Z5. Z2 ab 82 % LTHR ist eigene Ableitung: Friel koppelt Tempo-Z2 (ab 77,5 %) mit Puls-Z2 (ab
#             85 %) und Tempo-Z3 (ab 88,5 %) mit 90 % – linear bis 72 % verlängert ergibt 82,5 %. Gegenprobe Daniels:
#             Easy-Tempo ≈ 65–79 % HFmax, bei LTHR ≈ 90 % HFmax also bis ≈ 88 % LTHR.
#   Schwimmen Coquelin (TrainingPeaks, „How to Best Calculate Swim Zones“): Grundlage 92–94 %, Tempo 95–98 %,
#             Schwelle 99–106 %, darüber Supra-Schwelle – in % der Schwellengeschwindigkeit.
ZONE_MODEL = {
    "ride": {"signal": (56, 76, 91, 106), "hr": (69, 84, 95, 106), "moderate": 76, "hard": 88},
    "row": {"signal": (56, 76, 91, 106), "hr": (69, 84, 95, 106), "moderate": 76, "hard": 80},
    "run": {"signal": (72, 88, 95, 101), "hr": (82, 90, 95, 100), "moderate": 88, "hard": 90},
    "swim": {"signal": (92, 95, 99, 106), "hr": None, "moderate": 95, "hard": 97},
}
ZONE_NAMES = ("Erholung", "Grundlage", "Tempo", "Schwelle", "VO2max")  # Z1–Z5 – Trainingsziele heißen eigens (GOALS)
GOALS = {"rec": "Regeneration", "endu": "Grundlage", "race": "Wettkampftempo", "tempo": "Tempo", "ss": "Sweet Spot",
         "thr": "Schwelle", "vo2": "VO2max", "open": "Aktivierung", "off": "Pause"}
SIGNAL_UNIT = {"ride": "% FTP", "row": "% der Schwellenleistung (Tempo³)", "run": "% der Schwellengeschwindigkeit",
               "swim": "% der CSS-Geschwindigkeit"}
# Schwellenpuls je Sportart – die einzige Zuordnung (workouts.lthr_for); Schwimmen und Sonstiges: der vom Laufen
LTHR_KEY = {"ride": "lthr_ride", "run": "lthr_run", "row": "lthr_row", "swim": "lthr_run"}
HRMAX_ZONES = [("Z1", 50), ("Z2", 60), ("Z3", 70), ("Z4", 80), ("Z5", 90)]  # Garmin-Standard: % des Maximalpulses


def _basis(sport: str, target: str = "pace") -> str:
    """Sportart, deren Modell gilt: Schwimmen mit Pulsziel (selten) und Sonstiges wie Laufen."""
    return sport if sport in ZONE_MODEL and not (sport == "swim" and target == "hr") else "run"


def _interp(x: float, xs: tuple, ys: tuple) -> float:
    """Stückweise linear durch die Zonengrenzen, außerhalb mit der Steigung des ersten bzw. letzten Abschnitts."""
    i = max(0, min(len(xs) - 2, sum(x >= v for v in xs) - 1))
    return ys[i] + (x - xs[i]) * (ys[i + 1] - ys[i]) / (xs[i + 1] - xs[i])


def zone_range(sport: str, zone: int) -> tuple[float | None, float | None]:
    """Grenzen der Zone 1–5 im Eingabemaß der Sportart (% FTP, % der Schwellengeschwindigkeit bzw. CSS-Geschwindigkeit;
    Rudern als Tempo – aus der Leistung zurückgerechnet). Z1 ohne Unter-, Z5 ohne Obergrenze."""
    lows = (None, *ZONE_MODEL[sport]["signal"], None)
    to_input = (lambda v: 100 * (v / 100) ** (1 / 3)) if sport == "row" else (lambda v: v)
    return tuple(to_input(v) if v else None for v in (lows[zone - 1], lows[zone]))


def hr_for_signal(sport: str, value: float) -> float:
    """% LTHR, der zu `value` (% im Maß des Modells) gehört."""
    m = ZONE_MODEL[_basis(sport, "hr")]
    return _interp(value, m["signal"], m["hr"])


@lru_cache(maxsize=4096)  # für jede Trainingsminute gebraucht, aber nur ein paar hundert verschiedene Pulswerte
def signal_for_hr(sport: str, hr_pct: float) -> float:
    m = ZONE_MODEL[_basis(sport, "hr")]
    return _interp(hr_pct, m["hr"], m["signal"])


def signal(sport: str, pct: float, target: str = "pace") -> float:
    """Ziel-% im Maß des Modells: Puls über die Pulsspalte, Rudertempo als Leistung (P ~ v³)."""
    if target == "hr":
        return signal_for_hr(sport, pct)
    if sport == "row" and target != "power":
        return 100 * (pct / 100) ** 3
    return pct


def zone_of(sport: str, pct: float, target: str = "pace") -> int:
    """Zone 1–5 eines Ziels (% von FTP, Schwellengeschwindigkeit, CSS bzw. LTHR – je nach target)."""
    basis = _basis(sport, target)
    return 1 + sum(signal(basis, pct, target) >= low for low in ZONE_MODEL[basis]["signal"])


def level(sport: str, pct: float, target: str = "pace") -> str:
    """easy | moderate | hard – die eine Einordnung für Plan, Aktivität, Wochenübersicht und Härteprüfung."""
    basis = _basis(sport, target)
    value, m = signal(basis, pct, target), ZONE_MODEL[basis]
    return "hard" if value >= m["hard"] else "moderate" if value >= m["moderate"] else "easy"


HARD_MIN_SECONDS = 600  # so viel Zeit über der Hart-Grenze (ohne Ein-/Ausfahren, Pausen) macht eine Einheit hart
EASY_SHARE = 0.8        # erledigte Einheit locker, wenn so viel der Zeit in Z1–2 liegt


def five(zone_seconds) -> list:
    """Zonenzeiten auf Z1–Z5: mehr Zonen (intervals.icu nach Friel: Z1–Z4, Z5a–c) ab Z5 zusammengefasst, weniger
    mit 0 aufgefüllt – nie einfach abschneiden."""
    z = [s or 0 for s in zone_seconds or []]
    return z[:4] + [sum(z[4:])] if len(z) > 5 else z + [0] * (5 - len(z))


def activity_level(sport: str, metrics: dict) -> tuple[bool, bool]:
    """(locker?, hart?) einer erledigten Einheit – dieselben Grenzen wie für Pläne: Intensitätsfaktor (Rad, NP/FTP)
    über ZONE_MODEL, Pulszonen (eigene, aus dem Zonenmodell): hart ab HARD_MIN_SECONDS in Z4–5, locker bei mindestens
    80 % in Z1–2. Ohne IF und Zonen lässt sich nichts sagen."""
    m = metrics or {}
    by_if = level("ride", m["if"] * 100, "power") if sport == "ride" and m.get("if") else None
    zs = five(m.get("hr_zones")) if m.get("hr_zones") and sum(m["hr_zones"]) else None
    hard = by_if == "hard" or bool(zs and zs[3] + zs[4] >= HARD_MIN_SECONDS)
    easy = not hard and (by_if == "easy" if by_if else bool(zs and (zs[0] + zs[1]) >= EASY_SHARE * sum(zs)))
    return easy, hard


def activity_hard(a: dict) -> bool:
    """Erledigte Einheit hart? Nach activity_level; ohne Zonen und IF (z. B. von Hand eingetragen) grob über den TSS je
    Stunde: aus dem Ø-Puls ab Z4 der Sportart, sonst wie ein IF ab der Hart-Grenze des Rads (88 %, RPE 8)."""
    m = a.get("metrics") or {}
    if m.get("hr_zones") or m.get("if"):
        return activity_level(a.get("sport"), m)[1]
    hours = (a.get("duration") or 0) / 3600
    factor = (a["tss"] / (hours * 100)) ** 0.5 if hours and a.get("tss") else 0.0
    if a.get("sport") not in ZONE_MODEL:
        return False
    limit = ZONE_MODEL[a["sport"]]["signal"][2] if m.get("tss_source") == "hr" else ZONE_MODEL["ride"]["hard"]
    return factor >= limit / 100


def intensity(sport: str, pct: float, target: str = "pace") -> float:
    """Intensitätsfaktor eines Ziels für den TSS: Anteil der Schwellenleistung (Rad, Rudern über v³) bzw. der
    Schwellengeschwindigkeit (Laufen, Schwimmen); Pulsziele über die Pulsspalte des Modells."""
    return max(0.0, signal(_basis(sport, target), pct, target)) / 100


# Geplante Abschnitte „so hart wie möglich“ (Ziel 0 %, nur in FTP-Tests): geschätzte Leistung in % FTP je Dauer für den
# geplanten TSS – aus den Testformeln der App: 20 min ≈ FTP / 0,95, beste Minute ≈ FTP / 0,75 (Rampentest); 3 und 12 min
# dazwischen, angelehnt an Coggans Stufen (VO2max 106–120 %, anaerob 121–150 %) – eigene Zuordnung.
ALL_OUT = ((60, 133), (180, 120), (720, 110), (1200, 105))


# Wettkampftempo je Wettkampfart (Vorlage „Wettkampftempo“, Koppellauf) statt fest für die Langdistanz:
#   Laufen    Daniels: Prognose für die Strecke aus dem VDOT der eigenen Schwelle, ± 2,5 % (Zeiten schwanken).
#   Triathlon-Laufen dieselbe Strecke × 0,92 – eigene Annahme für die Vorermüdung (die alte Langdistanz-Vorgabe der App,
#             82–87 %, liegt bei ≈ 0,9 der Marathonprognose).
#   Rudern    Paul's Law: Split der Strecke aus dem Schwellensplit (+5 s je Verdopplung der Strecke), ± 1,5 %.
#   Rad       nach Renndauer in % FTP: Zeitfahren ≈ 1 h = FTP. Triathlon unterhalb der Profiwerte nach Friel (IF Sprint
#             > 1,00, Olympisch 1,00, 70.3 0,90, Ironman 0,80; zitiert bei tri247) – für Altersklassen 8–12 Punkte
#             darunter, Mitteldistanz nahe Allen/Coggan (0,83–0,87). Radmarathon eigene Annahme.
#   Schwimmen CSS ≈ Tempo über 1500 m (Swim Smooth), 400 m ≈ 5 % schneller (kritische Geschwindigkeit mit etwa 20 m
#             Reserve), längere Strecken etwas langsamer – eigene Abstufung.
# Strecken (m). Zeitfahren und Ruder-Langstrecke haben keine feste Länge – hier 40 km (≈ 1 h) und 6 km; Ultralauf,
# Radmarathon und „anderer Wettkampf“ fehlen, weil ihre Länge zu verschieden ist.
RACE_METERS = {
    "run_5k": {"run": 5000}, "run_10k": {"run": 10000}, "run_half": {"run": 21097.5}, "run_marathon": {"run": 42195},
    "tri_sprint": {"swim": 750, "ride": 20000, "run": 5000}, "tri_olympic": {"swim": 1500, "ride": 40000, "run": 10000},
    "half": {"swim": 1900, "ride": 90000, "run": 21097.5}, "ironman": {"swim": 3800, "ride": 180000, "run": 42195},
    "ride": {"ride": 40000}, "row_2k": {"row": 2000}, "row_long": {"row": 6000},
    "swim_400": {"swim": 400}, "swim_1500": {"swim": 1500}, "swim_5k": {"swim": 5000}, "swim_10k": {"swim": 10000},
}
TRI_RUN_FACTOR = 0.92
RACE_RIDE = {"ride": (95, 100), "ride_granfondo": (65, 75), "tri_sprint": (88, 95), "tri_olympic": (83, 90),
             "half": (78, 85), "ironman": (68, 76)}
RACE_SWIM = {"swim_400": (103, 107), "swim_1500": (99, 102), "swim_5k": (93, 96), "swim_10k": (90, 94),
             "tri_sprint": (99, 103), "tri_olympic": (97, 100), "half": (95, 99), "ironman": (93, 97)}


def race_range(sport: str, race_type: str | None, s: dict | None = None) -> tuple[float, float] | None:
    """Wettkampftempo in % (FTP, Schwellengeschwindigkeit bzw. CSS-Geschwindigkeit) für die Wettkampfart, None = keine
    passende Strecke (dann gilt der Bereich der Vorlage)."""
    r = resolve(s or {}) if s else {}
    meters = RACE_METERS.get(race_type, {}).get(sport)
    if sport == "run" and meters:
        pace = r.get("threshold_pace") or 300  # nur für die leichte Abhängigkeit vom Niveau
        lo, hi = 20.0, 90.0
        for _ in range(40):  # VDOT dieser Schwelle
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if threshold_pace_for_vdot(mid) > pace else (lo, mid)
        ratio = threshold_pace_for_vdot(lo) / (predict_seconds(lo, meters) / meters * 1000)
        ratio *= TRI_RUN_FACTOR if race_type.startswith(("tri_", "half", "ironman")) else 1
        return round(ratio * 97.5), round(ratio * 102.5)
    if sport == "row" and meters:
        split = r.get("row_pace") or 135
        d60 = THRESHOLD_MINUTES * 60 / split * 500
        race_split = split - 5 * log10(d60 / meters) / log10(2)
        ratio = split / race_split
        return round(ratio * 98.5), round(ratio * 101.5)
    if sport == "ride":
        return RACE_RIDE.get(race_type)
    if sport == "swim":
        return RACE_SWIM.get(race_type)
    return None


# Radgeschwindigkeit in der Ebene aus Luft- und Rollwiderstand wie in der Renntag-Planung (static/js/raceday.js, dort
# einstellbar). CdA 0,30 m² (zwischen Oberlenker und Aeroposition) ist eine eigene Annahme – für „kurz oder lang?“ genau genug.
RIDE_CDA, RIDE_CRR, BIKE_KG, DRIVETRAIN, AIR_DENSITY, GRAVITY = 0.30, 0.004, 9, 0.976, 1.2, 9.81


def ride_speed(watts: float, weight: float) -> float:
    """m/s in der Ebene für eine Leistung."""
    lo, hi = 1.0, 25.0
    for _ in range(40):
        v = (lo + hi) / 2
        need = (0.5 * AIR_DENSITY * RIDE_CDA * v ** 3 + RIDE_CRR * (weight + BIKE_KG) * GRAVITY * v) / DRIVETRAIN
        lo, hi = (lo, v) if need > watts else (v, hi)
    return lo


# Zwischen Strecke und Zeit rechnen: ohne Ziel wie Grundlage (Intervall: Schwelle), ohne Schwelle ein ruhiges Tempo in m/s
DEFAULT_SPEED = {"ride": 7.8, "run": 2.8, "swim": 0.9, "row": 3.7}


def step_speed(sport: str, pct: float, target: str, s: dict, kind: str = "") -> float:
    """Erwartetes Tempo eines geplanten Schritts in m/s (Rad: aus den Watt in der Ebene) – wie workout.js stepSpeed."""
    base = signal_base(sport, resolve(s))
    if not base:
        return DEFAULT_SPEED[sport]
    pct = convert(sport, pct, target, "power" if sport == "ride" else "pace") if pct else None
    effort = base * (pct or (100 if kind == "interval" else sum(_goals()[sport]["endu"]) / 2)) / 100
    return ride_speed(effort, s.get("weight") or DEFAULT_WEIGHT) if sport == "ride" else effort


def race_seconds(race_type: str | None, s: dict) -> dict[str, float] | None:
    """Erwartete Dauer je Disziplin (s, ohne Wechsel) aus den eigenen Schwellen und dem Wettkampftempo (Mitte von
    race_range). None = Strecke oder eine Schwelle unbekannt."""
    r, out = resolve(s), {}
    for sport, meters in RACE_METERS.get(race_type, {}).items():
        base = signal_base(sport, r)
        if not base:
            return None
        effort = base * sum(race_range(sport, race_type, s)) / 200
        out[sport] = meters / (ride_speed(effort, s.get("weight") or DEFAULT_WEIGHT) if sport == "ride" else effort)
    return out or None


def all_out_pct(seconds: float) -> float:
    return next((pct for limit, pct in ALL_OUT if seconds <= limit), 100)


# TSS erledigter Einheiten ohne Wert von Garmin/intervals.icu/Datei (Quelle steht in metrics.tss_source):
#   np     Rad: Stunden × (NP / FTP)² × 100 (Coggan)
#   hr     Puls über die Pulsspalte des Zonenmodells in Watt/Tempo-% umgerechnet (wie geplante Pulsziele) – zonenbasiert
#          wie das hrTSS von TrainingPeaks (dort an TRIMP angelehnt; die genaue Tabelle ist nicht veröffentlicht), mit
#          Puls-Histogramm je Schlag, sonst aus dem Ø-Puls
#   rpe    von Hand: Anstrengung 0–10 → IF 0,5–1,0 (RPE_IF)
#             Kraft: proportional zur Anstrengung (session-RPE: Anstrengung × Dauer, Foster 2001), der geplante Wert gilt
#             für STRENGTH_RPE. Eine offizielle Umrechnung in TSS gibt es nicht; ≈ 50 für eine normale Einheit wie bei Friel
#   pauschal  ohne alles: Kraft/Stabi und Dehnen wie geplant (workouts.FLAT_TSS_PER_HOUR), sonst 50 je Stunde
RPE_IF = {0: 0.5, 1: 0.55, 2: 0.6, 3: 0.65, 4: 0.7, 5: 0.75, 6: 0.8, 7: 0.85, 8: 0.9, 9: 0.95, 10: 1.0}
FLAT_TSS = {"strength": 40, "mobility": 10}  # wie workouts.FLAT_TSS_PER_HOUR (zones darf workouts nicht laden)
STRENGTH_RPE = 6
FALLBACK_TSS_PER_HOUR = 50
RECOMPUTED_SOURCES = ("np", "hr")  # hängen von den Schwellen ab → mit der Schwelle vom Tag der Einheit neu rechnen


def flat_tss(sport: str, rpe: float | None = None) -> float:
    """TSS je Stunde für Kraft (nach Anstrengung, falls bekannt) und Dehnen."""
    effort = max(1, min(10, rpe)) / STRENGTH_RPE if sport == "strength" and rpe is not None else 1
    return FLAT_TSS[sport] * effort


def activity_tss(sport: str, seconds: float, s: dict, np: float | None = None, avg_hr: float | None = None,
                 hr_hist: dict | None = None, rpe: float | None = None) -> tuple[float, str]:
    """TSS einer erledigten Einheit → (TSS, Quelle)."""
    hours, r = seconds / 3600, resolve(s)
    if sport == "ride" and np and r.get("ftp"):
        return round(hours * (np / r["ftp"]) ** 2 * 100, 1), "np"
    lthr = r.get(LTHR_KEY.get(sport, "")) if sport in ZONE_MODEL else None
    if lthr and (hr_hist or avg_hr) and sport not in FLAT_TSS:
        if hr_hist:
            total = sum(hr_hist.values())
            load = sum(sec * intensity(sport, 100 * int(bpm) / lthr, "hr") ** 2 for bpm, sec in hr_hist.items())
            return round(hours * load / total * 100, 1), "hr"
        return round(hours * intensity(sport, 100 * avg_hr / lthr, "hr") ** 2 * 100, 1), "hr"
    if rpe is not None and sport not in FLAT_TSS:
        return round(hours * RPE_IF[max(0, min(10, round(rpe)))] ** 2 * 100, 1), "rpe"
    if sport in FLAT_TSS:
        return round(hours * flat_tss(sport, rpe), 1), "rpe" if sport == "strength" and rpe is not None else "pauschal"
    return round(hours * FALLBACK_TSS_PER_HOUR, 1), "pauschal"


def thresholds_on(s: dict, day: str) -> dict:
    """Einstellungen mit den Schwellen, die am Tag `day` galten (threshold_history), sonst den aktuellen."""
    out = dict(s)
    for key, entries in (s.get("threshold_history") or {}).items():
        valid = [e for e in sorted(entries, key=lambda e: e["date"]) if e["date"] <= day]
        if valid:
            out[key] = valid[-1]["value"]
    return out


def tss_exponent(sport: str) -> int:
    """TSS = Stunden × IF^n × 100: Schwimmen n = 3 (TrainingPeaks „Calculating Swimming TSS Score“: IF³), sonst 2."""
    return 3 if sport == "swim" else 2


def convert(sport: str, pct: float, source: str, target: str) -> float | None:
    """Ziel-% beim Wechsel des Zieltyps (z. B. Watt → Puls) über das Maß des Modells; None = keine Umrechnung
    (Schwimmen hat keine Pulsspalte)."""
    if source == target:
        return pct
    if sport == "swim" and "hr" in (source, target):
        return None
    value = signal(sport, pct, source)
    if target == "hr":
        return hr_for_signal(sport, value)
    return 100 * (value / 100) ** (1 / 3) if sport == "row" and target != "power" else value


def bpm(ref: float, pct: float) -> int:
    """Prozent eines Pulswerts, kaufmännisch gerundet (round() rundet .5 zur geraden Zahl)."""
    return int(ref * pct / 100 + 0.5)


def hr_table(ref: float, lows: list[tuple[str, float | None]], top: float | None = None) -> list[dict]:
    """Zonen ohne Lücken: Zone i reicht von ihrer Untergrenze bis 1 bpm unter die Untergrenze von Zone i+1."""
    out = []
    for i, (zone, pct) in enumerate(lows):
        nxt = lows[i + 1][1] if i + 1 < len(lows) else None
        out.append({"zone": zone, "low": bpm(ref, pct) if pct is not None else None,
                    "high": bpm(ref, nxt) - 1 if nxt is not None else (round(top) if top else None)})
    return out


def hr_zones(sport: str, lthr: float, max_hr: float | None = None) -> list[dict]:
    """Pulszonen Z1–Z5 der Sportart in bpm aus ihrer LTHR (Z5 endet am Maximalpuls, falls bekannt)."""
    lows = [("Z1", None)] + [(f"Z{i + 2}", pct) for i, pct in enumerate(ZONE_MODEL[_basis(sport, "hr")]["hr"])]
    return hr_table(lthr, lows, top=max_hr)


def zone_table() -> dict:
    """Für Oberfläche, KI-Auftrag und MCP: je Sportart die Zonen (Untergrenzen Signal und Puls), die Grenzen für
    mittel/hart und die Zone jedes Trainingsziels der Vorlagen (Mitte des Bereichs)."""
    goals, out = _goals(), {}
    for sport, m in ZONE_MODEL.items():
        signal_from, hr_from = (None, *m["signal"]), (None, *(m["hr"] or (None,) * 4))
        target = "power" if sport == "ride" else "pace"
        out[sport] = {
            "unit": SIGNAL_UNIT[sport], "moderate": m["moderate"], "hard": m["hard"],
            "zones": [{"zone": f"Z{i + 1}", "name": ZONE_NAMES[i], "from": signal_from[i], "hr_from": hr_from[i]}
                      for i in range(5)],
            "goals": {k: {"name": GOALS[k], "low": lo, "high": hi,
                          "zone": zone_of(sport, (lo + hi) / 2, target) if hi else None}
                      for k, (lo, hi) in goals[sport].items()},
        }
    return out


def heart(inputs: dict) -> dict | None:
    """inputs: max_hr, lthr_run, lthr_ride, lthr_row → Pulszonen je Sportart aus dem Zonenmodell und nach
    % Maximalpuls (Garmin-Standard); Zone 2 je Sport."""
    out = {}
    for sport in ("run", "ride", "row"):
        if inputs.get(LTHR_KEY[sport]):
            out[sport] = hr_zones(sport, inputs[LTHR_KEY[sport]], inputs.get("max_hr"))
    if inputs.get("max_hr"):
        out["max"] = hr_table(inputs["max_hr"], HRMAX_ZONES, top=inputs["max_hr"])
    if not out:
        return None
    # Zone 2 je Sport: die Schwellen-Herzfrequenz ist individueller als der Maximalpuls (dessen Zonen liegen oft
    # deutlich tiefer) – ein Mittelwert aus beiden wäre keine sinnvolle Schätzung
    zone2 = {}
    for sport, label in (("run", "Laufen"), ("ride", "Rad"), ("row", "Rudern")):
        if sport in out:
            low, high = ZONE_MODEL[sport]["hr"][:2]
            zone2[sport] = {"low": out[sport][1]["low"], "high": out[sport][1]["high"],
                            "method": f"Zonenmodell: {low}–{high - 1} % LTHR {label}"}
        elif "max" in out:
            zone2[sport] = {"low": out["max"][1]["low"], "high": out["max"][1]["high"],
                            "method": "60–70 % des Maximalpulses (ungenauer – mit LTHR wird es individueller)"}
    return {**out, "zone2": zone2}


# --- Schwellen: Grenzen, Plausibilität, Startwerte --------------------------------------------------------------------

THRESHOLD_KEYS = ("ftp", "lthr_run", "lthr_ride", "lthr_row", "max_hr", "threshold_pace", "css", "row_pace")
# Harte Grenzen – außerhalb ist es ein Tippfehler, kein Messwert (z. B. Tempo „300“ statt „5:00“ = 5 h/km). Weit genug
# für Einsteiger bis Weltklasse; Puls wie bisher im Zonenrechner.
THRESHOLD_LIMITS = {"ftp": (30, 700), "lthr_run": (80, 230), "lthr_ride": (80, 230), "lthr_row": (80, 230),
                    "max_hr": (100, 240), "threshold_pace": (150, 900), "css": (55, 330), "row_pace": (80, 330)}
THRESHOLD_LABELS = {"ftp": "FTP", "lthr_run": "LTHR Laufen", "lthr_ride": "LTHR Rad", "lthr_row": "LTHR Rudern",
                    "max_hr": "Maximalpuls", "threshold_pace": "Schwellentempo Laufen", "css": "CSS",
                    "row_pace": "Schwellentempo Rudern"}
PACE_UNIT = {"threshold_pace": "/km", "css": "/100 m", "row_pace": "/500 m"}
# Herkunft je Schwelle (Einstellung threshold_meta: {Schlüssel: {"source", "date"}})
SOURCES = {"standard": "Standardwert", "vermutlich_standard": "vermutlich Standardwert", "geschätzt": "geschätzt",
           "test": "Test", "garmin": "Garmin", "intervals": "intervals.icu", "manuell": "eigene Angabe"}
UNCONFIRMED = ("standard", "vermutlich_standard", "geschätzt")  # nicht gemessen → Test vorschlagen
# LTHR in % des Maximalpulses: üblich 75–90 % (Garmin: bei Erfahrenen ≈ 90 %); außerhalb ein Hinweis
LTHR_SHARE = (0.75, 0.95)
# FTP-Bewertung nach Allen/Coggan (Garmin „FTP Ratings“), W/kg ab Fair/Good/Excellent/Superior
FTP_RATINGS = {"m": (2.23, 2.79, 3.93, 5.05), "f": (1.90, 2.36, 3.33, 4.30)}
WKG_LOW = 1.0  # eigene Grenze: darunter fast sicher ein Tippfehler bei FTP oder Gewicht
LEVELS = {"einsteiger": "Einsteiger", "fortgeschritten": "Fortgeschritten", "leistung": "Leistung"}
# Startwerte je Niveau (Einrichtung, „geschätzt“):
#   LTHR in % HFmax 85/88/90 – eigene Zuordnung (Garmin: bei Erfahrenen ≈ 90 %, bei Durchschnittsläufern darunter)
#   FTP in W/kg: Untergrenzen von Fair/Good/Excellent der Allen/Coggan-Bewertung
#   Laufen VDOT 30/40/50 (Daniels: 5 km in 30:40 / 24:08 / 19:57)
#   CSS und Rudern: grobe eigene Annahme ohne Quelle – ein Test ersetzt sie schnell
#   Laufen, CSS und Rudern gelten für Männer; Frauen SEX_SPEED langsamer (Sandbakk 2018: in den meisten Sportarten stabil
#   8–12 % Abstand, Schwimmen ≈ 7 %), ohne Angabe die Mitte – wie bei der FTP
SEX_SPEED = {"threshold_pace": 0.90, "css": 0.93, "row_pace": 0.90}
LEVEL_START = {
    "einsteiger": {"lthr": 0.85, "rating": 0, "vdot": 30, "css": 150, "row_pace": 155},
    "fortgeschritten": {"lthr": 0.88, "rating": 1, "vdot": 40, "css": 120, "row_pace": 135},
    "leistung": {"lthr": 0.90, "rating": 2, "vdot": 50, "css": 95, "row_pace": 115},
}
DEFAULT_AGE = 40          # ohne Geburtsjahr
DEFAULT_WEIGHT = 70       # kg, ohne Gewicht (nur für die FTP-Schätzung)
BIKE_LTHR_OFFSET = 5      # bpm unter LTHR Laufen – Erfahrungswert (eine Studie fand im Mittel 3 bpm, einzeln ±12)


def fmt_threshold(key: str, value: float) -> str:
    if key in PACE_UNIT:
        return "{}:{:02d}".format(*divmod(round(value), 60)) + PACE_UNIT[key]
    return f"{value:g} {'W' if key == 'ftp' else 'bpm'}"


def _wkg_rating(wkg: float, sex: str) -> float:
    """Stufe 0 (unter Fair) … 4 (Superior) der Allen/Coggan-Bewertung, ohne Geschlecht das Mittel beider Tabellen."""
    sexes = (sex,) if sex in FTP_RATINGS else ("m", "f")
    return sum(sum(wkg >= x for x in FTP_RATINGS[s]) for s in sexes) / len(sexes)


def check_thresholds(s: dict, changed=None) -> list[dict]:
    """Plausibilität der Schwellen → [{"keys", "level": "error" | "hint", "text"}]. Fehler werden nicht gespeichert,
    Hinweise schon. changed: nur Probleme melden, an denen einer dieser Schlüssel beteiligt ist – ein alter Wert soll
    nicht das Speichern anderer Felder blockieren."""
    out = []

    def add(keys: tuple, level_: str, text: str) -> None:
        if changed is None or set(keys) & set(changed):
            out.append({"keys": list(keys), "level": level_, "text": text})

    value = {k: s.get(k) for k in THRESHOLD_KEYS}
    for key, (lo, hi) in THRESHOLD_LIMITS.items():
        if value[key] is not None and not lo <= value[key] <= hi:
            add((key,), "error", f"{THRESHOLD_LABELS[key]} {fmt_threshold(key, value[key])} ist kein plausibler Wert "
                                 f"(erlaubt {fmt_threshold(key, lo)} bis {fmt_threshold(key, hi)}).")
    max_hr = value["max_hr"]
    for key in ("lthr_run", "lthr_ride", "lthr_row"):
        lthr = value[key]
        if not lthr or not max_hr:
            continue
        if lthr >= max_hr:
            add((key, "max_hr"), "error", f"{THRESHOLD_LABELS[key]} {lthr:g} bpm liegt nicht unter dem Maximalpuls "
                                          f"{max_hr:g} bpm – einer der beiden Werte stimmt nicht.")
        elif not LTHR_SHARE[0] <= lthr / max_hr <= LTHR_SHARE[1]:
            add((key, "max_hr"), "hint", f"{THRESHOLD_LABELS[key]} {lthr:g} bpm sind {lthr / max_hr * 100:.0f} % des "
                                         f"Maximalpulses {max_hr:g} bpm – üblich sind 75–90 %. Beide Werte prüfen.")
    if value["lthr_ride"] and value["lthr_run"] and value["lthr_ride"] > value["lthr_run"]:
        add(("lthr_ride", "lthr_run"), "hint", f"LTHR Rad ({value['lthr_ride']:g}) liegt über LTHR Laufen "
                                               f"({value['lthr_run']:g}) – meist ist es umgekehrt. Test machen?")
    weight, ftp = s.get("weight") or 0, value["ftp"]
    if ftp and weight:
        wkg, sex = ftp / weight, s.get("sex") or ""
        text = f"FTP {ftp:g} W bei {weight:g} kg sind {{}}{wkg:.1f} W/kg".replace(".", ",")
        if wkg < WKG_LOW:
            add(("ftp", "weight"), "hint", text.format("nur ") + " – FTP oder Gewicht prüfen.")
        elif _wkg_rating(wkg, sex) >= 4 and wkg >= FTP_RATINGS["m" if sex != "f" else "f"][3]:
            add(("ftp", "weight"), "hint", text.format("") + " – das ist die höchste Stufe der Allen/Coggan-Tabelle "
                                                             "(Profiniveau). FTP und Gewicht prüfen.")
    pace = value["threshold_pace"]
    if pace and ftp and weight and THRESHOLD_LIMITS["threshold_pace"][0] <= pace <= THRESHOLD_LIMITS["threshold_pace"][1]:
        run_level = _vdot_level(pace)
        ride_level = _wkg_rating(ftp / weight, s.get("sex") or "")
        if abs(run_level - ride_level) >= 2.5:
            add(("threshold_pace", "ftp"), "hint", "Schwellentempo Laufen und FTP passen nicht zueinander (sehr "
                                                   "unterschiedliches Niveau) – einer der Werte ist vermutlich veraltet "
                                                   "oder ein Standardwert.")
    results = ((s.get("zone_inputs") or {}).get("run") or {}).get("results") or []
    if pace and results:
        r = run([dict(x) for x in results], {})
        if r and r["vdot"] and abs(r["threshold_pace"] - pace) / pace > 0.08:  # vdot None = alle Zeiten außerhalb der Formeln
            add(("threshold_pace",), "hint", f"Deine Laufzeiten im Zonenrechner ergeben eine Schwelle von "
                                             f"{fmt_threshold('threshold_pace', r['threshold_pace'])} (VDOT "
                                             + f"{r['vdot']:g}".replace(".", ",")
                                             + f") – eingestellt ist {fmt_threshold('threshold_pace', pace)}.")
    return out


def threshold_pace_for_vdot(value: float) -> float:
    """Schwellentempo (s/km) = Tempo, das man mit diesem VDOT 60 min hält."""
    return pace_per_km(velocity_for(value * vo2_fraction(THRESHOLD_MINUTES)))


def _vdot_level(pace: float) -> float:
    """Niveau des Schwellentempos auf derselben Skala wie _wkg_rating (VDOT 30/40/50/60/70 ≈ Stufe 0–4, eigene
    Zuordnung zu den Startwerten der Einrichtung)."""
    lo, hi = 20.0, 90.0
    for _ in range(40):  # VDOT, dessen Schwellentempo `pace` ist (schneller = höherer VDOT)
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if threshold_pace_for_vdot(mid) > pace else (lo, mid)
    return max(0.0, min(4.0, (lo - 30) / 10))


def estimate_thresholds(birth_year: int | None, sex: str, level_: str, weight: float | None, year: int) -> dict:
    """Startwerte aus Alter, Geschlecht und Niveau (Einrichtung) → {Schlüssel: Wert, "basis":
    [{"text", "keys": Schlüssel, für die er gilt}]}. Alles optional.
    Maximalpuls: Tanaka 208 − 0,7·Alter (Männer und ohne Angabe; Tanaka fand keinen Unterschied der Geschlechter),
    Frauen Gulati 206 − 0,88·Alter. Übrige Quellen bei LEVEL_START."""
    age = year - birth_year if birth_year else DEFAULT_AGE
    start = LEVEL_START.get(level_) or LEVEL_START["fortgeschritten"]
    max_hr = 206 - 0.88 * age if sex == "f" else 208 - 0.7 * age
    lthr = max_hr * start["lthr"]
    sexes = (sex,) if sex in FTP_RATINGS else ("m", "f")
    wkg = sum(FTP_RATINGS[x][start["rating"]] for x in sexes) / len(sexes)
    out = {"max_hr": round(max_hr), "lthr_run": round(lthr), "lthr_ride": round(lthr - BIKE_LTHR_OFFSET),
           "lthr_row": round(lthr - BIKE_LTHR_OFFSET), "ftp": int(5 * round(wkg * (weight or DEFAULT_WEIGHT) / 5)),
           "threshold_pace": threshold_pace_for_vdot(start["vdot"]), "css": start["css"], "row_pace": start["row_pace"]}
    for key, women in SEX_SPEED.items():
        out[key] = round(out[key] / {"m": 1, "f": women}.get(sex, (1 + women) / 2))
    slower = {"m": "", "f": ", für Frauen {} % langsamer", "": ", Mitte aus Frauen und Männern"}.get(sex, "")
    out["basis"] = [{"text": text, "keys": keys} for text, *keys in [
        (f"Maximalpuls nach {'Gulati (Frauen)' if sex == 'f' else 'Tanaka'} für {age} Jahre"
        + ("" if birth_year else " (ohne Geburtsjahr: 40 Jahre angenommen)"), "max_hr"),
        (f"LTHR ≈ {start['lthr'] * 100:.0f} % des Maximalpulses, Rad und Rudern {BIKE_LTHR_OFFSET} bpm darunter", "lthr_run", "lthr_ride", "lthr_row"),
        (f"FTP ≈ {wkg:.2f} W/kg × {weight or DEFAULT_WEIGHT:g} kg (Allen/Coggan-Bewertung)".replace(".", ","), "ftp"),
        (f"Laufschwelle aus VDOT {start['vdot']} (Daniels){slower.format(10)}", "threshold_pace"),
        (f"Schwimmen: grobe Annahme{slower.format(7)}", "css"), (f"Rudern: grobe Annahme{slower.format(10)}", "row_pace"),
    ]]
    return out


# Schwelle je Zieltyp: (Schlüssel, Meter, auf die sich das Tempo bezieht)
PACE_KEY = {"run": ("threshold_pace", 1000), "swim": ("css", 100), "row": ("row_pace", 500)}


def resolve(s: dict, year: int | None = None) -> dict:
    """Schwellen zum Rechnen → {Schlüssel: Wert | None, "estimated": [Schlüssel]}. Fehlt ein Wert (null = unbekannt),
    wird er abgeleitet – LTHR Rad ↔ Laufen ± 5 bpm, Rudern aus Laufen wie Rad (eigene Ableitung: Sitzsportarten) –
    oder aus den Angaben der Einrichtung geschätzt (Geburtsjahr, Geschlecht, Niveau). Ohne Anhaltspunkt bleibt er None:
    dann gibt es kein absolutes Ziel (absolute_target). Schon aufgelöste Einstellungen ("estimated") bleiben, wie sie sind."""
    if "estimated" in s:
        return s
    out = {k: s.get(k) or None for k in THRESHOLD_KEYS}
    estimated = []

    def fill(key: str, value) -> None:
        if out[key] is None and value:
            out[key] = round(value)
            estimated.append(key)

    run_lthr, ride_lthr = out["lthr_run"], out["lthr_ride"]
    fill("lthr_ride", run_lthr and run_lthr - BIKE_LTHR_OFFSET)
    fill("lthr_run", ride_lthr and ride_lthr + BIKE_LTHR_OFFSET)
    fill("lthr_row", run_lthr and run_lthr - BIKE_LTHR_OFFSET or ride_lthr)
    if s.get("birth_year") or s.get("level") or s.get("sex") or s.get("weight"):
        guess = estimate_thresholds(s.get("birth_year") or None, s.get("sex") or "", s.get("level") or "",
                                    s.get("weight") or None, year or date.today().year)
        # nur mit Gewicht: FTP über W/kg (FTP-Test, Rampe); alles andere braucht Alter, Geschlecht oder Niveau
        for key in THRESHOLD_KEYS if (s.get("birth_year") or s.get("level") or s.get("sex")) else ("ftp",):
            fill(key, guess[key])
    return {**out, "estimated": estimated}


def absolute_target(sport: str, target: str, low: float, high: float, s: dict) -> dict | None:
    """Ziel eines Schritts in echten Einheiten → {"type": power (W) | hr (bpm) | pace (m/s), "low", "high",
    "estimated"} oder None. Puls endet am Maximalpuls. Fehlt die Schwelle für Watt bzw. Tempo, wird das Ziel über das
    Zonenmodell in Puls umgerechnet ("converted"); fehlt auch die LTHR, gibt es kein Ziel (nach Gefühl/RPE) – nie 0."""
    if not low and not high:
        return None
    r = s if "estimated" in s else resolve(s)
    target = target if target in ("power", "hr") else "pace"
    if target == "power" and sport != "ride":
        target = "pace"  # Watt nur auf dem Rad (Lauf- und Ruderleistung kennt die App nicht)
    key = "ftp" if target == "power" else LTHR_KEY.get(sport, "lthr_run") if target == "hr" else \
        PACE_KEY.get(sport, PACE_KEY["run"])[0]
    base = r.get(key)
    converted = False
    if not base and target != "hr" and sport != "swim":  # Watt/Tempo unbekannt → nach Puls
        low, high = (convert(sport, x, target, "hr") for x in (low, high))
        target, key, converted = "hr", LTHR_KEY.get(sport, "lthr_run"), True
        base = r.get(key)
    if not base:
        return None
    if target == "pace":
        base = PACE_KEY.get(sport, PACE_KEY["run"])[1] / base  # Schwellengeschwindigkeit in m/s
    lo, hi = low / 100 * base, high / 100 * base
    if target == "hr" and r.get("max_hr"):
        lo, hi = min(lo, r["max_hr"]), min(hi, r["max_hr"])
    return {"type": target, "low": round(lo, 3), "high": round(hi, 3),
            "estimated": key in r.get("estimated", []), **({"converted": True} if converted else {})}


# Über mehrere Wochen: passt der Puls in der Grundlage dauerhaft nicht zu Watt/Tempo, stimmt vermutlich eine Schwelle
# nicht. Eigene Festlegung: mindestens 4 Einheiten über mindestens 2 Wochen, 3 von 4 in dieselbe Richtung.
TREND_DAYS, TREND_MIN_SESSIONS, TREND_MIN_SPAN, TREND_SHARE = 42, 4, 14, 0.75
THRESHOLD_OF = {"ride": "ftp", "run": "threshold_pace", "row": "row_pace"}


def _older(meta: dict, a: str, b: str) -> str | None:
    """Welcher der beiden Werte ist eher falsch? Nicht gemessene zuerst, sonst der ältere; None = gleich gut belegt."""
    ma, mb = meta.get(a) or {"source": "standard"}, meta.get(b) or {"source": "standard"}
    ua, ub = ma["source"] in UNCONFIRMED, mb["source"] in UNCONFIRMED
    if ua != ub:
        return a if ua else b
    if ma.get("date") != mb.get("date") and ma.get("date") and mb.get("date"):
        return a if ma["date"] < mb["date"] else b
    return None


def threshold_trend(sport: str, checks: list[dict], s: dict) -> dict | None:
    """checks: zone_agreement-Ergebnisse lockerer Einheiten (erwartete Zone ≤ 2) mit "date", ohne Einheiten mit Wärme,
    Rolle oder Koppellauf. → {"direction", "suspect", "text", "sessions", "bpm", "suggest"} | None (passt oder zu wenig)."""
    checks = [c for c in checks if c and c["expected"] <= 2 and not c.get("confounded")]
    if len(checks) < TREND_MIN_SESSIONS:
        return None
    span = (date.fromisoformat(max(c["date"] for c in checks)) - date.fromisoformat(min(c["date"] for c in checks))).days
    high = [c for c in checks if c["diff"] > HR_TOLERANCE and not c.get("drifted")]
    low = [c for c in checks if c["diff"] < -HR_TOLERANCE]
    side = high if len(high) >= TREND_SHARE * len(checks) else low if len(low) >= TREND_SHARE * len(checks) else None
    if span < TREND_MIN_SPAN or not side:
        return None
    r, meta = resolve(s), s.get("threshold_meta") or {}
    lthr_key, thr_key = LTHR_KEY[sport], THRESHOLD_OF[sport]
    signal_pct_ = sum(c["signal_pct"] for c in side) / len(side)
    hr_pct = sum(c["hr_pct"] for c in side) / len(side)
    expected_hr = hr_for_signal(sport, signal_pct_)
    implied = signal_for_hr(sport, hr_pct)  # Signal, zu dem der gemessene Puls passen würde
    ratio = signal_pct_ / implied if implied > 0 else 1  # > 1: Schwelle wirkt zu hoch angesetzt
    if sport == "row":
        ratio **= 1 / 3  # Leistung → Tempo
    thr, lthr = r.get(thr_key), r.get(lthr_key)
    new_thr = (thr * ratio if thr_key == "ftp" else thr / ratio) if thr else None
    new_lthr = lthr * hr_pct / expected_hr if lthr else None
    up = side is high
    suspect = _older(meta, thr_key, lthr_key) or "both"
    bpm_diff = round(sum(c["bpm"] for c in side) / len(side))
    word = {"ftp": "FTP", "threshold_pace": "Schwellentempo", "row_pace": "Ruder-Schwelle"}[thr_key]
    thr_text = (f"{word} vermutlich zu {'hoch' if up else 'niedrig'} angesetzt (eher ≈ "
                f"{fmt_threshold(thr_key, round(new_thr))} statt {fmt_threshold(thr_key, thr)})") if new_thr else ""
    lthr_text = (f"LTHR vermutlich zu {'niedrig' if up else 'hoch'} (eher ≈ {round(new_lthr)} statt {lthr:g} bpm)"
                 if new_lthr else "")
    first, second = (thr_text, lthr_text) if suspect in (thr_key, "both") else (lthr_text, thr_text)
    label = {"ride": "Rad", "run": "Laufen", "row": "Rudern"}[sport]
    test = {"ftp": "FTP-Test", "threshold_pace": "30-min-Lauf", "row_pace": "2000-m-Test"}[thr_key]
    text = (f"{label}: In {len(side)} von {len(checks)} lockeren Einheiten der letzten Wochen lag der Puls im Schnitt "
            f"{abs(bpm_diff)} bpm {'über' if up else 'unter'} dem, was zu deinen {'Watt' if sport == 'ride' else 'Tempi'} "
            f"passt. {first}" + (f" – oder {second}" if second else "") + "."
            + (f" {test} einplanen." if suspect != lthr_key else " LTHR mit einem 30-min-Test prüfen."))
    return {"direction": "high" if up else "low", "suspect": suspect, "text": text, "sessions": len(side),
            "bpm": bpm_diff, "suggest": {thr_key: round(new_thr) if new_thr else None,
                                          lthr_key: round(new_lthr) if new_lthr else None}}


# --- Eigene Pulszonen und FTP-Tests aus dem Verlauf einer Einheit ---------------------------------------------------

POWER_BESTS = (60, 180, 720, 1200)  # Sekunden: was die FTP-Tests brauchen
MAX_GAP = 30  # s – Garmin liefert höchstens 2000 Punkte; größere Lücken sind keine Bewegungszeit


SIGNAL_STEP = {"power": 5, "gap": 0.05, "speed": 0.05}  # Histogramm in 5 W bzw. 0,05 m/s (≈ 1,5 % der Schwelle)
STATS_VERSION = 3  # ältere Zusammenfassungen (1: ohne Watt-/Tempo-Histogramm, 2: ohne Bestwerte) werden nachgeladen

# Bestwerte: schnellste Zeit über Standardstrecken (Meter) und beste Ø-Leistung je Dauer (Sekunden)
BEST_DISTANCES = {
    "run": [(5000, "5 km"), (10000, "10 km"), (21097, "Halbmarathon"), (42195, "Marathon")],
    "ride": [(20000, "20 km"), (40000, "40 km"), (90000, "90 km"), (180000, "180 km")],
    "swim": [(400, "400 m"), (1500, "1500 m"), (1900, "1,9 km"), (3800, "3,8 km")],
    "row": [(2000, "2000 m"), (5000, "5000 m"), (10000, "10 km"), (21097, "Halbmarathon")],
}
POWER_DURATIONS = [(5, "5 s"), (60, "1 min"), (300, "5 min"), (1200, "20 min"), (3600, "60 min")]
# Vorbelastung in kJ: geleistete Arbeit, bevor der Bestwert beginnt (Ermüdungsresistenz)
PRELOADS = (0, 100, 200, 300, 400, 500, 600, 1000, 1500, 2000)
MAX_BEST_SPEED = {"run": 7, "ride": 20, "swim": 2, "row": 7}  # m/s – schneller ist über diese Strecken ein Messfehler, kein Bestwert
RUN_KJ_PER_KG_KM = 1.0  # Arbeit beim Laufen ohne Leistungsmesser ≈ 1 kJ je kg und km (Größenordnung von Stryd und Garmin)


def signal_kind(sport: str, stream: dict) -> str | None:
    """Messgröße für Watt- bzw. Tempozonen: Rad Leistung, Laufen steigungsbereinigtes Tempo (sonst Tempo), Rudern Tempo."""
    if sport == "ride":
        return "power" if stream.get("power") else None
    if sport == "run":
        return "gap" if stream.get("gap") else "speed" if stream.get("speed") else None
    return "speed" if sport == "row" and stream.get("speed") else None


def _best_power(per_second: list, seconds: int, starts: list[int | None]) -> list[int | None]:
    """Beste Ø-Leistung über `seconds`, die frühestens bei Sekunde starts[k] beginnt (None = nie erreicht)."""
    total, sums = 0.0, [0.0]
    for w in per_second:
        total += w
        sums.append(total)
    last = len(per_second) - seconds
    later, best = [0.0] * (max(last, -1) + 2), 0.0  # beste Summe ab Sekunde i
    for i in range(last, -1, -1):
        best = later[i] = max(best, sums[i + seconds] - sums[i])
    return [round(later[i] / seconds) or None if i is not None and i <= last else None for i in starts]


def _best_times(t: list, meters: list, distance: float, starts: list[float | None]) -> list[int | None]:
    """Schnellste Zeit über `distance`, die frühestens zur Zeit starts[k] beginnt (None = nie erreicht)."""
    n, j, found = len(t), 0, []
    for i in range(n):
        while j < n and meters[j] - meters[i] < distance:
            j += 1
        if j == n:
            break
        step = meters[j] - meters[j - 1]  # > 0, sonst wäre die Strecke schon beim Punkt davor voll gewesen
        found.append(t[j] - t[i] - (t[j] - t[j - 1]) * (meters[j] - meters[i] - distance) / step)
    later = found[:]
    for i in range(len(later) - 2, -1, -1):
        later[i] = min(later[i], later[i + 1])
    out = []
    for start in starts:
        i = bisect_left(t, start) if start is not None else n
        out.append(round(later[i]) if i < len(later) else None)
    return out


def _best_distances(sport: str, clock: list, meters: list, starts: list[float | None]) -> dict[str, list[int | None]]:
    return {str(d): times for d, _ in BEST_DISTANCES[sport]
            if (times := _best_times(clock, meters, d, starts))[0] and d / times[0] <= MAX_BEST_SPEED[sport]}


def swim_bests(laps: list[dict] | None) -> dict:
    """Bestwerte einer Schwimmeinheit aus ihren Runden, Form wie _bests. Pausen am Beckenrand zählen mit. Nur Kraul: Die
    Strecke von Technik-Runden trägt man von Hand ein."""
    clock, meters = [0.0], [0.0]
    for lap in laps or []:
        start = max(clock[-1], lap.get("start") or 0)
        crawl = lap.get("stroke") in (None, "Kraul")
        clock += [start, start + (lap.get("duration") or 0)]
        meters += [meters[-1], meters[-1] + (lap.get("distance") or 0) * crawl]
    starts = [0.0] + [None] * (len(PRELOADS) - 1)  # geleistete Arbeit misst beim Schwimmen niemand
    return {"d": _best_distances("swim", clock, meters, starts)}


def _bests(stream: dict, sport: str, per_second: list, weight: float) -> dict:
    """Bestwerte einer Einheit je Vorbelastung (PRELOADS): {"d": {Meter: [Sekunden]}, "p": {Sekunden: [Watt]}}.
    Strecken zählen mit der Uhrzeit, also samt Pausen – anhalten macht nicht schneller."""
    t = stream["t"]
    clock = list(accumulate(stream.get("elapsed") or t, max))  # fehlende Zeitpunkte (0) nie rückwärts
    meters = stream.get("distance")
    if not meters and stream.get("speed"):  # Dateien ohne Strecke im Verlauf
        speed, meters = stream["speed"], [0.0]
        for i in range(len(t) - 1):
            meters.append(meters[-1] + (speed[i] or 0) * max(0, min(t[i + 1] - t[i], MAX_GAP)))
    meters = list(accumulate((m or 0 for m in meters or []), max))  # Lücken füllen, nie rückwärts
    powered, starts_p, starts_d = any(per_second), [], []
    work, kj = [], 0.0  # Arbeit je Messpunkt bis dahin
    for i in range(len(t)):
        work.append(kj)
        gap = max(0, min(t[i + 1] - t[i], MAX_GAP)) if i + 1 < len(t) else 0
        if powered:
            kj += ((stream["power"][i] or 0) if i < len(stream["power"]) else 0) * gap / 1000
        elif sport == "run" and meters and i + 1 < len(t):
            kj += (meters[i + 1] - meters[i]) / 1000 * weight * RUN_KJ_PER_KG_KM
    for preload in PRELOADS:
        i = bisect_left(work, preload) if preload else 0
        reached_at = i < len(t)
        starts_d.append(clock[i] if reached_at else None)
        starts_p.append(sum(max(0, min(round(t[k + 1]) - round(t[k]), MAX_GAP)) for k in range(i)) if reached_at else None)
    out: dict = {}
    if meters and sport in BEST_DISTANCES:
        out["d"] = _best_distances(sport, clock, meters, starts_d)
    if powered and sport == "ride":
        out["p"] = {str(d): watts for d, _ in POWER_DURATIONS if (watts := _best_power(per_second, d, starts_p))[0]}
    return {k: v for k, v in out.items() if v}


def _gaps(t: list) -> list[int]:
    """Sekunden bis zum nächsten Punkt, Pausen höchstens MAX_GAP."""
    return [max(0, min(round(t[i + 1]) - round(t[i]), MAX_GAP)) for i in range(len(t) - 1)] + [0]


def best_powers(stream: dict, durations: tuple[int, ...]) -> dict[str, int]:
    """Beste Ø Watt je Dauer aus dem Verlauf, wie sie Garmin für die Leistungskurve mitliefert."""
    per_second = [w or 0 for w, n in zip(stream.get("power") or [], _gaps(stream["t"])) for _ in range(n)]
    return {str(d): w for d in durations if (w := _best_power(per_second, d, [0])[0])}


def stream_stats(stream: dict | None, sport: str = "", weight: float = 0) -> dict:
    """Verlauf → kleine, schwellenunabhängige Zusammenfassung (neue Schwellen gelten so auch rückwirkend):
    "hr" {bpm: Sekunden}, "power" {Sekunden: beste Ø Watt}, "bests" (siehe _bests), "signal" {Watt bzw. m/s: Sekunden}
    mit "signal_kind", "minutes" [[Ø Watt bzw. m/s, Ø Puls], …] je voller Minute Bewegung (für den Abgleich Watt/Tempo
    gegen Puls). weight (kg) braucht nur die Vorbelastung bei Läufen ohne Leistungsmesser."""
    stream = stream or {}
    t = stream.get("t") or []
    gaps = _gaps(t)
    hist: dict[str, int] = {}
    for value, n in zip(stream.get("hr") or [], gaps):
        if value and n:
            hist[str(round(value))] = hist.get(str(round(value)), 0) + n
    per_second = [w or 0 for w, n in zip(stream.get("power") or [], gaps) for _ in range(n)]
    power = {str(d): w for d in POWER_BESTS if (w := _best_power(per_second, d, [0])[0])}
    out = {"hr": hist, "power": power, "version": STATS_VERSION}
    if len(t) > 1 and sport != "swim":
        out["bests"] = _bests(stream, sport, per_second, weight or DEFAULT_WEIGHT)
    kind = signal_kind(sport, stream)
    if not kind:
        return out
    step, values, hrs = SIGNAL_STEP[kind], stream[kind], stream.get("hr") or []
    signal: dict[str, int] = {}
    minutes, block = [], [0, 0.0, 0.0, 0]  # Sekunden, Signal·s, Puls·s, Sekunden ohne Bewegung (0 W / Stehen)
    for i, n in enumerate(gaps):
        value = values[i] if i < len(values) else None
        if not n or value is None:
            continue
        key = f"{round(value / step) * step:g}"
        signal[key] = signal.get(key, 0) + n
        h = hrs[i] if i < len(hrs) else None
        if h:
            block[0] += n
            block[1] += value * n
            block[2] += h * n
            block[3] += n if value <= (0 if kind == "power" else 1.0) else 0
        if block[0] >= 60:
            if block[3] <= 0.3 * block[0]:  # Rollen ohne Treten, Ampel, Gehpause: Puls passt nicht zum Signal
                minutes.append([round(block[1] / block[0], 2), round(block[2] / block[0])])
            else:
                minutes.append([0, round(block[2] / block[0])])
            block = [0, 0.0, 0.0, 0]
    return {**out, "signal": signal, "signal_kind": kind, "minutes": minutes}


def signal_base(sport: str, s: dict) -> float | None:
    """Schwelle in der Einheit des Signals: FTP (W) bzw. Schwellengeschwindigkeit (m/s)."""
    r = s if "estimated" in s else resolve(s)
    if sport == "ride":
        return r.get("ftp")
    key, meters = PACE_KEY.get(sport, (None, 0))
    return meters / r[key] if key and r.get(key) else None


def signal_pct(sport: str, value: float, base: float) -> float:
    """Signal in % im Maß des Modells (Rudern: Leistung ~ Tempo³)."""
    pct = 100 * value / base
    return 100 * (pct / 100) ** 3 if sport == "row" else pct


def signal_zone_seconds(sport: str, hist: dict, s: dict) -> list[int] | None:
    """Sekunden in Zone 1–5 nach Watt bzw. Tempo (Histogramm aus stream_stats) mit den aktuellen Schwellen."""
    base = signal_base(sport, s)
    if not hist or not base or sport not in ("ride", "run", "row"):
        return None
    zs = [0] * 5
    for value, seconds in hist.items():
        zs[zone_of(sport, signal_pct(sport, float(value), base), "power") - 1] += seconds
    return zs


def signal_level_seconds(sport: str, hist: dict, s: dict) -> dict | None:
    """Sekunden locker/mittel/hart nach Watt bzw. Tempo – dieselben Grenzen wie für geplante Schritte (level)."""
    base = signal_base(sport, s)
    if not hist or not base or sport not in ("ride", "run", "row"):
        return None
    out = {"easy": 0, "moderate": 0, "hard": 0}
    for value, seconds in hist.items():
        out[level(sport, signal_pct(sport, float(value), base), "power")] += seconds
    return out


# Abgleich Watt/Tempo gegen Puls (eigene Festlegungen, keine Studie):
WARMUP_MINUTES = 10      # der Puls hängt am Anfang hinterher (wie analysis.EF_DRIFT_SKIP)
STEADY_TOLERANCE = 0.10  # Minute zählt nur, wenn die Nachbarminuten höchstens 10 % abweichen (kein Intervallwechsel)
MIN_STEADY_MINUTES = 10
HR_TOLERANCE = 4         # % LTHR (≈ 6–7 bpm) Abweichung vom erwarteten Puls, die noch passt – unter einer halben Zone
DRIFT_LIMIT = 5          # % LTHR mehr in der zweiten Hälfte = Puls-Drift (vgl. Friel: 5 % Entkopplung)


def section_check(sport: str, value: float, hr: float, s: dict) -> dict | None:
    """Ein Abschnitt (Runde, Schritt): erwartete Pulszone aus Ø Watt bzw. Ø Tempo gegen die gemessene → {"expected",
    "measured", "fits"}. Für kurze Abschnitte nicht aufrufen – der Puls kommt in 2–3 min nicht hinterher."""
    r = resolve(s)
    lthr, base = r.get(LTHR_KEY.get(sport, "")), signal_base(sport, r)
    if sport not in ("ride", "run", "row") or not lthr or not base or not value or not hr:
        return None
    pct, hr_pct = signal_pct(sport, value, base), 100 * hr / lthr
    measured = 1 + sum(hr_pct >= low for low in ZONE_MODEL[sport]["hr"])
    return {"expected": zone_of(sport, pct, "power"), "measured": measured,
            "fits": abs(hr_pct - hr_for_signal(sport, pct)) <= HR_TOLERANCE}


def steady_minutes(minutes: list) -> list:
    """Gleichmäßige Minuten nach dem Einwärmen: kurze Intervalle und der Beginn jedes Abschnitts zählen nicht, dort hinkt
    der Puls hinterher."""
    usable = minutes[WARMUP_MINUTES:]
    return [m for before, m, after in zip(usable, usable[1:], usable[2:])
            if m[0] > 0 and max(abs(before[0] - m[0]), abs(after[0] - m[0])) <= STEADY_TOLERANCE * m[0]]


def zone_agreement(sport: str, minutes: list, s: dict, context: dict | None = None) -> dict | None:
    """Passen Watt bzw. Tempo und Puls in einer Einheit zusammen? Erwarteter Puls aus dem Signal über das Zonenmodell
    (hr_for_signal) gegen den gemessenen, nur in gleichmäßigen Minuten (steady_minutes). Steigt die Abweichung nur in der
    zweiten Hälfte, ist es Puls-Drift, keine falsche Zone. context: {"heat", "indoor", "brick"} – Gründe für höheren Puls.
    → {"expected", "measured" (häufigste Zone), "fits", "diff" (Ø % LTHR), "bpm", "drift", "minutes", "text"} | None"""
    r = resolve(s)
    lthr, base = r.get(LTHR_KEY.get(sport, "")), signal_base(sport, r)
    if sport not in ("ride", "run", "row") or not lthr or not base or not minutes:
        return None
    steady = steady_minutes(minutes)
    if len(steady) < MIN_STEADY_MINUTES:
        return None
    rows = [(signal_pct(sport, v, base), 100 * h / lthr) for v, h in steady]
    diffs = [h - hr_for_signal(sport, p) for p, h in rows]
    half = len(diffs) // 2
    first, second, mean = sum(diffs[:half]) / half, sum(diffs[half:]) / (len(diffs) - half), sum(diffs) / len(diffs)
    hr_lows = ZONE_MODEL[_basis(sport, "hr")]["hr"]
    expected = max(range(1, 6), key=[zone_of(sport, p, "power") for p, _ in rows].count)
    measured = max(range(1, 6), key=[1 + sum(h >= low for low in hr_lows) for _, h in rows].count)
    drift = second - first > DRIFT_LIMIT and abs(first) <= HR_TOLERANCE
    fits = abs(mean) <= HR_TOLERANCE or drift
    bpm_diff = round(mean * lthr / 100)
    reasons = [text for key, text in (("heat", "Wärme"), ("indoor", "Rolle/Laufband ohne Fahrtwind"),
                                      ("brick", "Koppellauf direkt nach dem Rad")) if (context or {}).get(key)]
    signal_word = "diesen Watt" if sport == "ride" else "diesem Tempo"
    if drift:
        text = (f"Passt am Anfang, später Puls-Drift (+{second - first:.0f} % LTHR in der zweiten Hälfte) – Ermüdung, "
                "Wärme oder zu wenig getrunken, keine falsche Zone.")
    elif fits:
        text = f"Puls passt zu {signal_word.split()[1]}" + (f" (Zone {measured})." if measured == expected else ".")
    else:
        direction = "höher" if mean > 0 else "niedriger"
        zone = f"Zone {measured} statt {expected}, " if measured != expected else ""
        text = (f"Puls {direction} als bei {signal_word} erwartet ({zone}Ø {f'{bpm_diff:+d}'.replace('-', '−')} bpm)"
                + (f" – vermutlich wegen {', '.join(reasons)}." if mean > 0 and reasons else "."))
    return {"expected": expected, "measured": measured, "fits": fits, "diff": round(mean, 1), "bpm": bpm_diff,
            "drift": round(second - first, 1), "drifted": drift, "minutes": len(steady), "text": text,
            "signal_pct": round(sum(p for p, _ in rows) / len(rows), 1), "hr_pct": round(sum(h for _, h in rows) / len(rows), 1),
            **({"confounded": reasons} if reasons and mean > 0 and not fits else {})}


def hr_zone_seconds(hist: dict, lthr: float, sport: str) -> list[int]:
    """Sekunden in Zone 1–5 nach der Pulsspalte des Zonenmodells der Sportart (% LTHR)."""
    lows = [bpm(lthr, pct) for pct in ZONE_MODEL[_basis(sport, "hr")]["hr"]]
    zones = [0] * 5
    for value, seconds in hist.items():
        zones[sum(int(value) >= low for low in lows)] += seconds
    return zones


def swim_laps(laps: list[dict] | None) -> list[list]:
    """Runden → [[Sekunden, m/s | None]] ohne Pausen. None = andere Schwimmart oder Technik (Tempo nicht mit der
    Kraul-CSS vergleichbar, zählt als locker)."""
    return [[round(l.get("duration") or 0), l.get("speed") if l.get("stroke") in (None, "Kraul") else None]
            for l in laps or [] if l.get("distance")]


def swim_zone_seconds(laps: list[list], css: float) -> list[int]:
    """Sekunden in Zone 1–5 aus Runden-Tempo im Verhältnis zur CSS (Sekunden je 100 m) – Schwimmen nach Tempo statt
    Puls (am Handgelenk unter Wasser ungenau), Zonen aus ZONE_MODEL["swim"]."""
    zones = [0] * 5
    for seconds, speed in laps:
        # speed * css = Tempo in % der CSS-Geschwindigkeit (100 m / css)
        zones[zone_of("swim", speed * css) - 1 if speed else 1] += seconds
    return zones


# Vorlage → (Name, FTP aus den besten Ø Watt je Dauer)
FTP_TESTS = {
    "ftp_20": ("20-min-Test", lambda p: 0.95 * p["1200"]),
    "ftp_ramp": ("Rampentest", lambda p: 0.75 * p["60"]),
    "ftp_cp": ("Critical-Power-Test 3 + 12 min", lambda p: critical_power(p["180"], 180, p["720"], 720)),
    "ftp_12": ("12-min-Test mit Sprint", lambda p: p["720"] - 0.05 * p["60"]),
}
FTP_RANGE = (30, 700)    # W ohne Gewicht (wie THRESHOLD_LIMITS)
FTP_WKG_RANGE = (1.0, 7.0)  # W/kg – darunter abgebrochen, darüber kein Mensch (eigene Grenzen um Coggans Tabelle)


def ftp_test_kind(name: str) -> str | None:
    """Test aus dem Namen der Aktivität (z. B. „FTP Test“ in Garmin, „Ramp Test“ in Zwift), sonst None."""
    t = (name or "").lower()
    if re.search(r"ramp\w*\s*-?\s*test|rampentest", t):
        return "ftp_ramp"
    if "ftp" not in t:
        return None
    if re.search(r"\bcp\b|critical", t):
        return "ftp_cp"
    return "ftp_12" if re.search(r"\b12\b", t) else "ftp_20"


def ftp_from_test(kind: str, power: dict, weight: float | None = None) -> int | None:
    """FTP aus einem Test; None, wenn das Ergebnis kein echter Test war (abgebrochen) – mit Gewicht relativ geprüft."""
    try:
        ftp = FTP_TESTS[kind][1](power)
    except (KeyError, ZeroDivisionError):
        return None
    lo, hi = (FTP_WKG_RANGE[0] * weight, FTP_WKG_RANGE[1] * weight) if weight else FTP_RANGE
    return round(ftp) if lo <= ftp <= hi else None


# --- VO2max -----------------------------------------------------------------------------------------------------------

# Schätzfehler je Methode (± relativ). Feldtests liegen typischerweise bei 6–8 % (FRIEND bei trainierten Radsportlern
# 6 %, Jurov et al. 2023; Herzfrequenz-Verhältnis 7,8 %, Uth et al. 2004); ohne veröffentlichten Wert 8 %.
VO2_ERROR = {"daniels": 0.08, "cooper": 0.08, "uth": 0.08, "garmin": 0.06, "friend": 0.06, "sitko": 0.08, "concept2": 0.08}
# Außerhalb davon stimmt eine Eingabe nicht: unter 10 liegt außerhalb der Daten (Concept2-Rechner), der höchste im Labor
# gemessene Wert ist 96,7 (Oskar Svendsen, 2012)
VO2_LIMITS = (10, 97)
UTH_FACTOR = {"m": 15.3, "f": 14.5}  # Uth et al. 2004 (gut trainierte Männer), Uth 2005 (trainierte Frauen)
# Concept2-Rechner (Hagerman): (Geschlecht, leicht?) → (a, b) für Y = a − b · Zeit (L/min). Trainiert heißt dort: seit
# mehreren Jahren regelmäßig, mindestens 4 Tage pro Woche; untrainiert = Fitnessrudern, eigene Werte
CONCEPT2 = {
    ("f", True): (14.6, 1.5), ("f", False): (14.9, 1.5), ("m", True): (15.1, 1.5), ("m", False): (15.7, 1.5),
}
CONCEPT2_UNTRAINED = {"f": (10.26, 0.93), "m": (10.7, 0.9)}
CONCEPT2_LIGHT = {"f": 61.36, "m": 75}  # Leichtgewichtsgrenze (kg)


def agreement(estimates: list[dict]) -> dict | None:
    """Wo stimmen die Schätzungen am ehesten überein? Jede Schätzung ist ein Bereich Wert ± Schätzfehler; gesucht ist
    die Stelle, die die meisten Bereiche überdecken (bei Gleichstand die nächste am Median). Vorschlag = Mittelwert der
    dort übereinstimmenden Schätzungen; Ausreißer zählen nicht mit."""
    if not estimates:
        return None
    ranges = [(e["value"] * (1 - e["error"]), e["value"] * (1 + e["error"])) for e in estimates]
    mid = median(e["value"] for e in estimates)
    best = None
    for p in sorted({lo for lo, _ in ranges} | {hi for _, hi in ranges}):
        members = frozenset(i for i, (lo, hi) in enumerate(ranges) if lo <= p <= hi)
        mean = sum(estimates[i]["value"] for i in members) / len(members)
        key = (len(members), -abs(mean - mid))
        if best is None or key > best[0]:
            best = (key, members)
    members = best[1]
    low = max(ranges[i][0] for i in members)
    high = min(ranges[i][1] for i in members)
    value = min(max(sum(estimates[i]["value"] for i in members) / len(members), low), high)
    n, total = len(members), len(estimates)
    if total == 1:
        conf = {"level": "medium", "text": "Nur eine Methode – mit weiteren Angaben lässt sich die Schätzung prüfen."}
    elif n == total:
        conf = {"level": "high", "text": "Beide Methoden stimmen überein." if total == 2 else f"Alle {total} Methoden stimmen überein."}
    elif n >= 2:
        conf = {"level": "medium", "text": f"{n} von {total} Methoden stimmen überein, der Rest weicht ab."}
    else:
        conf = {"level": "low", "text": "Die Methoden widersprechen sich – der Vorschlag ist der Median."}
        value, low, high = mid, mid * 0.95, mid * 1.05
        members = frozenset()
    return {"value": round(value, 1), "low": round(low, 1), "high": round(high, 1), "agree": sorted(members),
            "confidence": conf}


def _estimate(key: str, name: str, detail: str, value: float, note: str = "") -> dict:
    return {"key": key, "name": name, "detail": detail, "value": round(value, 1), "error": VO2_ERROR[key], "note": note}


def vo2max(inputs: dict, run_result: dict | None, ride_inputs: dict, row_results: list[dict], max_hr: float | None,
           own: dict | None = None) -> dict | None:
    """inputs: sex (m|f), weight (kg), rest_hr, cooper_m (Strecke in 12 min), p5 (5-min-Leistung W),
    row_experienced (bool: seit Jahren mindestens 4-mal pro Woche Rudern, None = unbekannt).
    own: garmin {run, ride}, p5 (beste 5 min aus der Leistungskurve)."""
    own = own or {}
    garmin = own.get("garmin") or {}
    sex, weight, rest = inputs.get("sex"), inputs.get("weight"), inputs.get("rest_hr")
    sports = {"run": [], "ride": [], "row": []}
    missing = {"run": [], "ride": [], "row": []}

    if run_result and run_result.get("vdot"):
        sports["run"].append(_estimate("daniels", "Daniels-VDOT", "aus deinen Laufzeiten", run_result["vdot"],
                                       "„Effektive“ VO2max – gute Laufökonomie hebt sie, schlechte senkt sie."))
    else:
        missing["run"].append("Laufzeiten (Bereich Laufen)")
    if inputs.get("cooper_m"):
        sports["run"].append(_estimate("cooper", "Cooper-Test", f"{inputs['cooper_m']:g} m in 12 min",
                                       (inputs["cooper_m"] - 504.9) / 44.73,
                                       "Abgeleitet an Männern der US Air Force – für andere Gruppen ungenauer."))
    if garmin.get("run"):
        sports["run"].append(_estimate("garmin", "Garmin", "Schätzung deiner Uhr (Laufen)", garmin["run"]))

    peak = ride_inputs.get("ramp")
    if peak and weight:
        sports["ride"].append(_estimate("friend", "FRIEND-Gleichung", f"Rampentest {peak:g} W bei {weight:g} kg",
                                        1.74 * peak * 6.12 / weight + 3.5))
    elif not peak:
        missing["ride"].append("Rampentest (Bereich Rad)")
    p5 = inputs.get("p5") or own.get("p5")
    if p5 and weight:
        src = "eingegeben" if inputs.get("p5") else "beste 5 min der letzten 90 Tage"
        sports["ride"].append(_estimate("sitko", "5-min-Test", f"{p5:g} W ({src})", 16.6 + 8.87 * p5 / weight,
                                        "Unterschätzt gut Trainierte laut Kreuzvalidierung um einige Punkte."))
    elif not p5:
        missing["ride"].append("5-min-Leistung")
    if garmin.get("ride"):
        sports["ride"].append(_estimate("garmin", "Garmin", "Schätzung deiner Uhr (Rad)", garmin["ride"]))

    two_k = next((r for r in row_results if abs((r.get("meters") or 0) - 2000) < 1 and r.get("seconds") and not r.get("off")), None)
    trained = inputs.get("row_experienced")
    if two_k and weight and sex in ("m", "f") and trained is not None:
        a, b = CONCEPT2[(sex, weight <= CONCEPT2_LIGHT[sex])] if trained else CONCEPT2_UNTRAINED[sex]
        sports["row"].append(_estimate("concept2", "Concept2 (Hagerman)",
                                       f"2000 m in {two_k['seconds'] / 60:.1f} min".replace(".", ","),
                                       (a - b * two_k["seconds"] / 60) * 1000 / weight,
                                       "Je nach Trainingsstand eine andere Formel; für ältere Altersgruppen fehlen Concept2 Daten."))
    if not two_k:
        missing["row"].append("2000-m-Zeit (Bereich Rudern)")
    else:
        missing["row"] += ["Geschlecht"] * (sex not in ("m", "f")) + ["Trainingsstand Rudern"] * (trained is None)
    if not weight:
        for sport in ("ride", "row"):
            missing[sport].append("Gewicht")
    if max_hr and rest and rest < max_hr:
        factor = UTH_FACTOR.get(sex, UTH_FACTOR["m"])
        note = {"f": "Abgeleitet an trainierten Frauen", "m": "Abgeleitet an gut trainierten Männern"}.get(
            sex, "Faktor für gut trainierte Männer – für Frauen 14,5 (Geschlecht angeben)")
        for sport in ("run", "ride", "row"):  # nicht sportspezifisch – ergänzt jede Sportart
            sports[sport].append(_estimate("uth", "Herzfrequenz-Verhältnis",
                                           f"{factor} × {max_hr:g} / {rest:g} bpm".replace(".", ","),
                                           factor * max_hr / rest, note + "; der Maximalpuls sollte gemessen sein."))
    else:
        for sport in sports:
            missing[sport].append("Ruhepuls und Maximalpuls")

    out = {}
    for sport, found in sports.items():
        estimates = [e for e in found if VO2_LIMITS[0] <= e["value"] <= VO2_LIMITS[1]]
        dropped = [{"key": e["key"], "name": e["name"], "value": e["value"]} for e in found if e not in estimates]
        # nur das Herzfrequenz-Verhältnis ist keine Aussage über diese Sportart
        if not any(e["key"] != "uth" for e in estimates):
            out[sport] = {"estimates": [], "missing": missing[sport], "result": None, "dropped": dropped}
            continue
        result = agreement(estimates)
        for i, e in enumerate(estimates):
            e["agrees"] = i in result["agree"]
        out[sport] = {"estimates": estimates, "missing": missing[sport], "result": result, "dropped": dropped}
    return out if any(v["result"] or v["dropped"] for v in out.values()) else None


def calculate(inputs: dict, settings: dict, own: dict | None = None) -> dict:
    """Alle Sportarten auf einmal. own = eigene Daten: ride_estimates (FTP aus der Leistungskurve),
    vo2 {garmin: {run, ride}, p5: beste 5 min}."""
    own = own or {}
    ride_in = inputs.get("ride") or {}
    out = {
        "run": run([dict(r) for r in (inputs.get("run") or {}).get("results", [])], settings),
        "ride": ride(ride_in, settings, own.get("ride_estimates") if ride_in.get("use_own", True) else []),
        "swim": swim([dict(r) for r in (inputs.get("swim") or {}).get("results", [])], settings),
        "row": row([dict(r) for r in (inputs.get("row") or {}).get("results", [])], settings),
        "hr": heart(inputs.get("hr") or {}),
    }
    v = inputs.get("vo2") or {}
    out["vo2"] = vo2max({**v, "weight": v.get("weight") or settings.get("weight") or None}, out["run"], ride_in,
                        (inputs.get("row") or {}).get("results", []),
                        (inputs.get("hr") or {}).get("max_hr") or settings.get("max_hr"), own.get("vo2"))
    return out
