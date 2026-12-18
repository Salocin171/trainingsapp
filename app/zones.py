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
    Friel in % der Laktatschwellen-Herzfrequenz (LTHR): Laufen Z2 85–89 %, Rad Z2 81–89 %; ohne LTHR die verbreitete
    Faustregel in % des Maximalpulses: Z2 60–70 %. Zonen ohne Lücken: jede beginnt bei ihrer Prozentgrenze
    (kaufmännisch gerundet) und endet 1 bpm vor der nächsten – so gehört jeder Pulswert zu genau einer Zone.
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
from math import exp, log, log10, sqrt
from statistics import median, pstdev

from .templates import ZONES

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
    endu = ZONES["run"]["endu"]
    models = [
        {"name": "Daniels Easy", "detail": "59–74 % des VDOT", "fast": paces["E"]["fast"], "slow": paces["E"]["slow"]},
        {"name": "Friel Zone 2", "detail": "114–129 % des Schwellentempos", "fast": threshold * 1.14, "slow": threshold * 1.29},
        {"name": "Grundlage der App", "detail": f"{endu[0]}–{endu[1]} % der Schwellengeschwindigkeit",
         "fast": threshold / (endu[1] / 100), "slow": threshold / (endu[0] / 100)},
    ]
    zone2 = consensus([(m["fast"], m["slow"]) for m in models], min_width=5)
    zone2 = {"fast": zone2["low"], "slow": zone2["high"], "method": zone2["method"]}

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
    endu = ZONES["ride"]["endu"]
    models = [
        {"name": "Coggan Grundlage", "detail": "56–75 % FTP", "low": 0.56 * ftp, "high": 0.75 * ftp},
        {"name": "Grundlage der App", "detail": f"{endu[0]}–{endu[1]} % FTP", "low": endu[0] / 100 * ftp, "high": endu[1] / 100 * ftp},
    ]
    zone2 = consensus([(m["low"], m["high"]) for m in models], min_width=5)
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
    """Zonen der App als Tempo (Sekunden pro `unit` m) aus dem Schwellentempo."""
    names = [("rec", "Regeneration"), ("endu", "Grundlage"), ("tempo", "Tempo"), ("ss", "Sweet Spot"), ("thr", "Schwelle"),
             ("vo2", "VO2max")]
    z = ZONES[sport]
    return [{"zone": label, "fast": round(threshold / (z[k][1] / 100)), "slow": round(threshold / (z[k][0] / 100))}
            for k, label in names]


def swim(results: list[dict], settings: dict) -> dict | None:
    results = [r for r in results if not r.get("off") and (r.get("meters") or 0) > 0 and (r.get("seconds") or 0) > 0]
    used = [r for r in results if r["meters"] <= CSS_MAX_METERS]
    cs = critical_speed(used)
    if not cs:
        return None
    css = 100 / cs  # Sekunden pro 100 m
    endu = ZONES["swim"]["endu"]
    zone2 = {"fast": round(css / (endu[1] / 100)), "slow": round(css / (endu[0] / 100)),
             "method": f"Grundlage der App: {endu[0]}–{endu[1]} % der CSS-Geschwindigkeit"}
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
    endu = ZONES["row"]["endu"]
    return {"threshold_pace": round(threshold), "basis": basis, "zones": _pace_zones(threshold, "row", 500),
            "zone2": {"fast": round(threshold / (endu[1] / 100)), "slow": round(threshold / (endu[0] / 100)),
                      "method": f"Grundlage der App: {endu[0]}–{endu[1]} % der Schwellengeschwindigkeit"},
            "k_per_doubling": round(k * log10(2), 1), "current": settings.get("row_pace"),
            "confidence": {"level": "medium", "text": "Persönlicher Anstieg aus deinen Strecken."} if len(valid) > 1 else
            {"level": "medium", "text": "Ein Ergebnis – mit einer zweiten Strecke rechnet die App mit deinem persönlichen Anstieg."}}


# --- Puls -------------------------------------------------------------------------------------------------------------

# Untergrenzen in %; jede Zone endet 1 bpm unter der nächsten (Friel: Laufen Z2 85–89 %, Rad Z2 81–89 % usw.)
FRIEL_HR = {
    "run": [("Z1", None), ("Z2", 85), ("Z3", 90), ("Z4", 95), ("Z5", 100)],
    "ride": [("Z1", None), ("Z2", 81), ("Z3", 90), ("Z4", 94), ("Z5", 100)],
}
HRMAX_ZONES = [("Z1", 50), ("Z2", 60), ("Z3", 70), ("Z4", 80), ("Z5", 90)]
EASY_RUN_LTHR = 80  # lockere Läufe: oberes Z1 (ca. 80–84 % LTHR) – Friel-Z2 ist schon der obere aerobe Bereich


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


def heart(inputs: dict) -> dict | None:
    """inputs: max_hr, lthr_run, lthr_ride → Zonen nach Friel und nach % Maximalpuls; Zone 2 je Sport."""
    out = {}
    for sport, key in (("run", "lthr_run"), ("ride", "lthr_ride")):
        lthr = inputs.get(key)
        if lthr:
            out[sport] = hr_table(lthr, FRIEL_HR[sport])
    if inputs.get("max_hr"):
        out["max"] = hr_table(inputs["max_hr"], HRMAX_ZONES, top=inputs["max_hr"])
    if not out:
        return None
    # Zone 2 je Sport: die Schwellen-Herzfrequenz ist individueller als der Maximalpuls (dessen Zonen liegen oft
    # deutlich tiefer) – ein Mittelwert aus beiden wäre keine sinnvolle Schätzung
    zone2 = {}
    for sport, label in (("run", "Friel: 85–89 % LTHR Laufen"), ("ride", "Friel: 81–89 % LTHR Rad")):
        if sport in out:
            zone2[sport] = {"low": out[sport][1]["low"], "high": out[sport][1]["high"], "method": label}
            if sport == "run":  # lockere Grundlage: oberes Z1
                zone2[sport]["easy"] = {"low": bpm(inputs["lthr_run"], EASY_RUN_LTHR), "high": out[sport][0]["high"]}
        elif "max" in out:
            zone2[sport] = {"low": out["max"][1]["low"], "high": out["max"][1]["high"],
                            "method": "60–70 % des Maximalpulses (ungenauer – mit LTHR wird es individueller)"}
    return {**out, "zone2": zone2}


# --- Eigene Pulszonen und FTP-Tests aus dem Verlauf einer Einheit ---------------------------------------------------

HR_LTHR_KEY = {"ride": "lthr_ride", "run": "lthr_run", "swim": "lthr_run", "row": "lthr_row"}  # wie lthr_for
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
    """Sekunden in Zone 1–5 nach Friel (% LTHR; Rad eigene Grenzen, sonst die vom Laufen)."""
    lows = [bpm(lthr, pct) for _, pct in FRIEL_HR["ride" if sport == "ride" else "run"][1:]]
    zones = [0] * 5
    for value, seconds in hist.items():
        zones[sum(int(value) >= low for low in lows)] += seconds
    return zones


# Schwimmen nach Tempo statt Puls (am Handgelenk unter Wasser ungenau): % des CSS-Tempos, ab dem Zone 2 … 5 beginnt.
# Zone 3 ab 90 % und Zone 4 ab 98 % wie bei geplanten Schritten (volume.INTENSITY_LIMITS).
SWIM_ZONE_FROM = (80, 90, 98, 103)


def swim_laps(laps: list[dict] | None) -> list[list]:
    """Runden → [[Sekunden, m/s | None]] ohne Pausen. None = andere Schwimmart oder Technik (Tempo nicht mit der
    Kraul-CSS vergleichbar, zählt als locker)."""
    return [[round(l.get("duration") or 0), l.get("speed") if l.get("stroke") in (None, "Kraul") else None]
            for l in laps or [] if l.get("distance")]


def swim_zone_seconds(laps: list[list], css: float) -> list[int]:
    """Sekunden in Zone 1–5 aus Runden-Tempo im Verhältnis zur CSS (Sekunden je 100 m)."""
    zones = [0] * 5
    for seconds, speed in laps:
        # speed * css = Tempo in % der CSS-Geschwindigkeit (100 m / css)
        zones[sum(speed * css >= low for low in SWIM_ZONE_FROM) if speed else 1] += seconds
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
