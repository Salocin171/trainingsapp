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
Schwimmen: CSS nur aus Strecken bis 1500 m (kritische Geschwindigkeit gilt für Belastungen von wenigen bis ca.
    30 Minuten); längere Strecken zeigt der Rechner nur zum Vergleich.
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
from datetime import date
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
    valid = [r for r in results if not r.get("off") and (r.get("meters") or 0) > 0
             and VDOT_MINUTES[0] * 60 <= (r.get("seconds") or 0) <= VDOT_MINUTES[1] * 60]
    if not valid:
        return None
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

CSS_MAX_METERS = 1500  # längere Strecken bestimmen die Regression sonst fast allein (Tempo ≈ 1 h statt ≈ 30 min)


def critical_speed(results: list[dict]) -> float | None:
    """m/s aus mindestens zwei Strecken: Steigung der Geraden Strecke = CS·Zeit + D′ (Regression)."""
    pts = [(r["seconds"], r["meters"]) for r in results if 0 < (r.get("meters") or 0) <= CSS_MAX_METERS
           and (r.get("seconds") or 0) > 0 and not r.get("off")]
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
    used = [r for r in results if r["meters"] <= CSS_MAX_METERS]
    cs = critical_speed(used)
    if not cs:
        return None
    css = 100 / cs  # Sekunden pro 100 m
    low, high = zone_range("swim", 2)
    zone2 = {"fast": round(css / (high / 100)), "slow": round(css / (low / 100)),
             "method": f"Zonenmodell der App: Coquelin {low:g}–{high:g} % der CSS-Geschwindigkeit"}
    long = [{"meters": r["meters"], "seconds": r["seconds"], "pace": round(r["seconds"] / r["meters"] * 100)}
            for r in results if r["meters"] > CSS_MAX_METERS]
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


def intensity(sport: str, pct: float, target: str = "pace") -> float:
    """Intensitätsfaktor eines Ziels für den TSS: Anteil der Schwellenleistung (Rad, Rudern über v³) bzw. der
    Schwellengeschwindigkeit (Laufen, Schwimmen); Pulsziele über die Pulsspalte des Modells."""
    return max(0.0, signal(_basis(sport, target), pct, target)) / 100


# Geplante Abschnitte „so hart wie möglich“ (Ziel 0 %, nur in FTP-Tests): geschätzte Leistung in % FTP je Dauer für den
# geplanten TSS – aus den Testformeln der App: 20 min ≈ FTP / 0,95, beste Minute ≈ FTP / 0,75 (Rampentest); 3 und 12 min
# dazwischen, angelehnt an Coggans Stufen (VO2max 106–120 %, anaerob 121–150 %) – eigene Zuordnung.
ALL_OUT = ((60, 133), (180, 120), (720, 110), (1200, 105))


def all_out_pct(seconds: float) -> float:
    return next((pct for limit, pct in ALL_OUT if seconds <= limit), 100)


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
        return f"{int(value // 60)}:{int(round(value % 60)):02d}{PACE_UNIT[key]}"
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
            add((key, "max_hr"), "hint", f"{THRESHOLD_LABELS[key]} {lthr:g} bpm sind {lthr / max_hr:.0%} des "
                                         f"Maximalpulses {max_hr:g} bpm – üblich sind 75–90 %. Beide Werte prüfen.")
    if value["lthr_ride"] and value["lthr_run"] and value["lthr_ride"] > value["lthr_run"]:
        add(("lthr_ride", "lthr_run"), "hint", f"LTHR Rad ({value['lthr_ride']:g}) liegt über LTHR Laufen "
                                               f"({value['lthr_run']:g}) – meist ist es umgekehrt. Test machen?")
    weight, ftp = s.get("weight") or 0, value["ftp"]
    if ftp and weight:
        wkg, sex = ftp / weight, s.get("sex") or ""
        if wkg < WKG_LOW:
            add(("ftp", "weight"), "hint", f"FTP {ftp:g} W bei {weight:g} kg sind nur {wkg:.1f} W/kg – FTP oder Gewicht "
                                           "prüfen.".replace(".", ",", 1))
        elif _wkg_rating(wkg, sex) >= 4 and wkg >= FTP_RATINGS["m" if sex != "f" else "f"][3]:
            add(("ftp", "weight"), "hint", f"FTP {ftp:g} W bei {weight:g} kg sind {wkg:.1f} W/kg – das ist die "
                                           "höchste Stufe der Allen/Coggan-Tabelle (Profiniveau). FTP und Gewicht "
                                           "prüfen.".replace(".", ",", 1))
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
        if r and abs(r["threshold_pace"] - pace) / pace > 0.08:
            add(("threshold_pace",), "hint", f"Deine Laufzeiten im Zonenrechner ergeben eine Schwelle von "
                                             f"{fmt_threshold('threshold_pace', r['threshold_pace'])} (VDOT "
                                             f"{r['vdot']:g}) – eingestellt ist {fmt_threshold('threshold_pace', pace)}."
                                             .replace(".", ","))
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
    """Startwerte aus Alter, Geschlecht und Niveau (Einrichtung) → {Schlüssel: Wert, "basis": Texte}. Alles optional.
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
           "threshold_pace": round(threshold_pace_for_vdot(start["vdot"])), "css": start["css"],
           "row_pace": start["row_pace"]}
    out["basis"] = [
        f"Maximalpuls nach {'Gulati (Frauen)' if sex == 'f' else 'Tanaka'} für {age} Jahre"
        + ("" if birth_year else " (ohne Geburtsjahr: 40 Jahre angenommen)"),
        f"LTHR ≈ {start['lthr']:.0%} des Maximalpulses, Rad und Rudern {BIKE_LTHR_OFFSET} bpm darunter",
        f"FTP ≈ {wkg:.2f} W/kg × {weight or DEFAULT_WEIGHT:g} kg (Allen/Coggan-Bewertung)".replace(".", ","),
        f"Laufschwelle aus VDOT {start['vdot']} (Daniels)", "CSS und Rudern: grobe Annahme",
    ]
    return out


# Schwelle je Zieltyp: (Schlüssel, Meter, auf die sich das Tempo bezieht)
PACE_KEY = {"run": ("threshold_pace", 1000), "swim": ("css", 100), "row": ("row_pace", 500)}


def resolve(s: dict, year: int | None = None) -> dict:
    """Schwellen zum Rechnen → {Schlüssel: Wert | None, "estimated": [Schlüssel]}. Fehlt ein Wert (null = unbekannt),
    wird er abgeleitet – LTHR Rad ↔ Laufen ± 5 bpm, Rudern aus Laufen wie Rad (eigene Ableitung: Sitzsportarten) –
    oder aus den Angaben der Einrichtung geschätzt (Geburtsjahr, Geschlecht, Niveau). Ohne Anhaltspunkt bleibt er None:
    dann gibt es kein absolutes Ziel (absolute_target)."""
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
    if s.get("birth_year") or s.get("level") or s.get("sex"):
        guess = estimate_thresholds(s.get("birth_year") or None, s.get("sex") or "", s.get("level") or "",
                                    s.get("weight") or None, year or date.today().year)
        for key in THRESHOLD_KEYS:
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
    if target == "power" and sport not in ("ride", "row"):
        target = "pace"  # Laufen mit Wattziel gibt es nicht (eigene Laufleistung kennt die App nicht)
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


# --- Eigene Pulszonen und FTP-Tests aus dem Verlauf einer Einheit ---------------------------------------------------

POWER_BESTS = (60, 180, 720, 1200)  # Sekunden: was die FTP-Tests brauchen
MAX_GAP = 30  # s – Garmin liefert höchstens 2000 Punkte; größere Lücken sind keine Bewegungszeit


def stream_stats(stream: dict | None) -> dict:
    """Verlauf → {"hr": {bpm: Sekunden}, "power": {Sekunden: beste Ø Watt}}. Klein genug zum Speichern; aus "hr"
    rechnet die App die Pulszonen mit der jeweils aktuellen LTHR (hr_zone_seconds)."""
    t = (stream or {}).get("t") or []
    gaps = [max(0, min(round(t[i + 1]) - round(t[i]), MAX_GAP)) for i in range(len(t) - 1)] + [0]
    hist: dict[str, int] = {}
    for value, n in zip((stream or {}).get("hr") or [], gaps):
        if value and n:
            hist[str(round(value))] = hist.get(str(round(value)), 0) + n
    per_second = [w or 0 for w, n in zip((stream or {}).get("power") or [], gaps) for _ in range(n)]
    bests = {}
    for d in POWER_BESTS:
        if len(per_second) >= d and any(per_second):
            total = best = sum(per_second[:d])
            for i in range(d, len(per_second)):
                total += per_second[i] - per_second[i - d]
                best = max(best, total)
            bests[str(d)] = round(best / d)
    return {"hr": hist, "power": bests}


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
FTP_RANGE = (50, 600)  # W – außerhalb war es kein echter Test (z. B. abgebrochen)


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


def ftp_from_test(kind: str, power: dict) -> int | None:
    try:
        ftp = FTP_TESTS[kind][1](power)
    except (KeyError, ZeroDivisionError):
        return None
    return round(ftp) if FTP_RANGE[0] <= ftp <= FTP_RANGE[1] else None


# --- VO2max -----------------------------------------------------------------------------------------------------------

# Schätzfehler je Methode (± relativ). Feldtests liegen typischerweise bei 6–8 % (FRIEND bei trainierten Radsportlern
# 6 %, Jurov et al. 2023; Herzfrequenz-Verhältnis 7,8 %, Uth et al. 2004); ohne veröffentlichten Wert 8 %.
VO2_ERROR = {"daniels": 0.08, "cooper": 0.08, "uth": 0.08, "garmin": 0.06, "friend": 0.06, "sitko": 0.08, "concept2": 0.08}
CONCEPT2 = {  # (Geschlecht, leicht?) → (a, b) für Y = a − b · Zeit (L/min), trainiert; untrainiert eigene Werte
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
    row_trained (bool, Standard ja). own: garmin {run, ride}, p5 (beste 5 min aus der Leistungskurve)."""
    own = own or {}
    garmin = own.get("garmin") or {}
    sex, weight, rest = inputs.get("sex"), inputs.get("weight"), inputs.get("rest_hr")
    sports = {"run": [], "ride": [], "row": []}
    missing = {"run": [], "ride": [], "row": []}

    if run_result:
        sports["run"].append(_estimate("daniels", "Daniels-VDOT", "aus deinen Laufzeiten", run_result["vdot"],
                                       "„Effektive“ VO2max – gute Laufökonomie hebt sie, schlechte senkt sie."))
    else:
        missing["run"].append("Laufzeiten (Bereich Laufen)")
    if inputs.get("cooper_m"):
        sports["run"].append(_estimate("cooper", "Cooper-Test", f"{inputs['cooper_m']:g} m in 12 min",
                                       (inputs["cooper_m"] - 504.9) / 44.73))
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
    if two_k and weight and sex in ("m", "f"):
        a, b = (CONCEPT2[(sex, weight <= CONCEPT2_LIGHT[sex])] if inputs.get("row_trained", True)
                else CONCEPT2_UNTRAINED[sex])
        liters = a - b * two_k["seconds"] / 60
        if liters > 0:
            sports["row"].append(_estimate("concept2", "Concept2 (Hagerman)", f"2000 m in {two_k['seconds'] / 60:.1f} min".replace(".", ","),
                                           liters * 1000 / weight))
    elif not two_k:
        missing["row"].append("2000-m-Zeit (Bereich Rudern)")
    elif sex not in ("m", "f"):
        missing["row"].append("Geschlecht")
    if not weight:
        for sport in ("ride", "row"):
            missing[sport].append("Gewicht")
    if max_hr and rest and rest < max_hr:
        uth = 15.3 * max_hr / rest
        for sport in ("run", "ride", "row"):  # nicht sportspezifisch – ergänzt jede Sportart
            sports[sport].append(_estimate("uth", "Herzfrequenz-Verhältnis", f"15,3 × {max_hr:g} / {rest:g} bpm", uth,
                                           "Abgeleitet an trainierten Männern; der Maximalpuls sollte gemessen sein."))
    else:
        for sport in sports:
            missing[sport].append("Ruhepuls und Maximalpuls")

    out = {}
    for sport, estimates in sports.items():
        # nur das Herzfrequenz-Verhältnis ist keine Aussage über diese Sportart
        if not any(e["key"] != "uth" for e in estimates):
            out[sport] = {"estimates": [], "missing": missing[sport], "result": None}
            continue
        result = agreement(estimates)
        for i, e in enumerate(estimates):
            e["agrees"] = i in result["agree"]
        out[sport] = {"estimates": estimates, "missing": missing[sport], "result": result}
    return out if any(v["result"] for v in out.values()) else None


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
