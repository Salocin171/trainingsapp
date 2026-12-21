"""Zonenrechner: Schwellen und Zonen aus Wettkampf- und Testergebnissen (app/zones.py)."""
from datetime import date

from fastapi.testclient import TestClient

from app import db, zones
from app.main import app

from helpers import SETTINGS


def test_daniels_vdot_matches_published_values():
    assert round(zones.vdot(5000, 25 * 60), 1) == 38.3  # Beispiel 5 km in 25:00 → VDOT 38,3
    # Daniels-Tabelle VDOT 50: 5 km 19:57, 10 km 41:21, Halbmarathon 1:31:35, Marathon 3:10:49 (± 0,5 %)
    for key, seconds in {"5k": 19 * 60 + 57, "10k": 41 * 60 + 21, "half": 5495, "marathon": 11449}.items():
        assert abs(zones.predict_seconds(50, zones.RACES[key]) - seconds) / seconds < 0.005, key
    v = zones.velocity_for(zones.vo2_cost(250))
    assert abs(v - 250) < 1e-6


def test_run_threshold_and_zone2():
    r = zones.run([{"meters": 10000, "seconds": 45 * 60}], SETTINGS)
    assert r["vdot"] == 45.3 and r["confidence"]["level"] == "medium"
    # Schwelle = 60-min-Tempo: langsamer als 10-km-Tempo (4:30), schneller als Halbmarathon-Prognose
    assert 270 < r["threshold_pace"] < r["predictions"]["half"] / 21.0975
    # Zone 2 = Z2 des Zonenmodells (72–88 % der Schwellengeschwindigkeit) – dieselbe wie in Vorlagen, Puls und Analyse;
    # die Grundlage der Vorlagen liegt darin, Daniels und Friel stehen zum Vergleich daneben
    z2 = r["zone2"]
    assert z2["method"].startswith("Zonenmodell")
    assert abs(z2["fast"] - r["threshold_pace"] / 0.88) <= 1 and abs(z2["slow"] - r["threshold_pace"] / 0.72) <= 1
    app = next(m for m in r["models"] if m["name"] == "Grundlage der App")
    assert z2["fast"] <= app["fast"] < app["slow"] <= z2["slow"]


def test_run_personal_curve_and_inconsistent_results():
    r = zones.run([{"meters": 5000, "seconds": 21 * 60}, {"meters": 42195, "seconds": 3 * 3600 + 35 * 60}], SETTINGS)
    assert r["riegel"]["exponent"] > 1.06 and "Engpass" in r["riegel"]["text"]
    assert r["basis"].startswith("persönliche Kurve")
    # Marathon schneller als 5 km pro km → keine plausible Kurve, Median statt Ausreißer-Extrapolation
    odd = zones.run([{"meters": 5000, "seconds": 30 * 60}, {"meters": 42195, "seconds": 3 * 3600}], SETTINGS)
    assert odd["basis"].startswith("Median") and odd["riegel"] is None
    # außerhalb der Formeln (< 3,5 min): nicht mitgerechnet, aber mit Grund gezeigt statt still weggelassen
    short = zones.run([{"meters": 400, "seconds": 70}], SETTINGS)
    assert short["vdot"] is None and short["dropped"][0]["reason"] == "kürzer als 3,5 min"


def test_ride_candidates_and_coggan():
    r = zones.ride({"p20": 280, "ramp": 360}, SETTINGS, [{"method": "Beste 60 min", "watts": 262}])
    assert [c["watts"] for c in r["candidates"]] == [266, 270, 262] and r["ftp"] == 266
    assert r["zones"][1] == {"zone": "Z2 Grundlage", "low": 149, "high": 200}
    assert r["zone2"] == {"low": 149, "high": 200, "method": "Zonenmodell der App: Coggan 56–75 % FTP"}  # = Coggan-Z2
    cp = zones.critical_power(400, 180, 300, 720)  # 3 und 12 min
    assert round(cp) == 267 and zones.ride({}, SETTINGS) is None


def test_swim_css_and_row_pauls_law():
    s = zones.swim([{"meters": 400, "seconds": 406}, {"meters": 200, "seconds": 192}], SETTINGS)
    assert s["css"] == 107  # Swim-Smooth-Beispiel: 6:46 und 3:12 → 1:47 / 100 m
    assert s["zone2"]["fast"] > s["css"]
    r = zones.row([{"meters": 2000, "seconds": 440}], SETTINGS)  # 2000 m in 7:20 → Split 1:50
    # 60 min ≈ 2000 m × 2³ → drei Verdopplungen à 5 s: ca. 2:05
    assert 122 <= r["threshold_pace"] <= 127 and r["k_per_doubling"] == 5.0
    personal = zones.row([{"meters": 2000, "seconds": 440}, {"meters": 6000, "seconds": 1440}], SETTINGS)
    assert personal["k_per_doubling"] != 5.0 and "persönlicher" in personal["basis"]


def test_heart_rate_prefers_lthr():
    h = zones.heart({"max_hr": 190, "lthr_run": 170, "lthr_row": 160})
    # Laufen: Z2 ab 82 % von 170 = 139,4 → 139; Z2 endet 1 bpm vor Z3 (90 % = 153)
    assert h["zone2"]["run"] == {"low": 139, "high": 152, "method": "Zonenmodell: 82–89 % LTHR Laufen"}
    # Rudern mit eigener LTHR nach der Coggan-Pulsspalte: 69 % von 160 = 110,4 → 110 bis 84 % = 134,4 → 133
    assert (h["zone2"]["row"]["low"], h["zone2"]["row"]["high"]) == (110, 133)
    assert h["zone2"]["ride"]["low"] == 114 and "Maximalpulses" in h["zone2"]["ride"]["method"]
    assert zones.heart({}) is None


def test_heart_rate_zones_have_no_gaps():
    # LTHR 195: früher fehlten 165, 175, 184, 194 bpm zwischen den Zonen; Z5 endet am Maximalpuls
    h = zones.heart({"max_hr": 205, "lthr_run": 195, "lthr_ride": 183})
    assert [(z["low"], z["high"]) for z in h["run"]] == [(None, 159), (160, 175), (176, 184), (185, 194), (195, 205)]
    for table in (h["run"], h["ride"], h["max"]):
        for a, b in zip(table, table[1:]):
            assert b["low"] == a["high"] + 1
    assert h["max"][-1]["high"] == 205


def test_swim_css_ignores_long_distances_and_deselected_results():
    # 400 m 5:30 und 200 m 2:39 → (330 − 159) / 2 = 85,5 s; die 3800 m (Tempo ≈ 1 h) darf das nicht verziehen
    s = zones.swim([{"meters": 400, "seconds": 330}, {"meters": 200, "seconds": 159},
                    {"meters": 3800, "seconds": 3451}], SETTINGS)
    assert s["css"] == 86 and s["long"] == [{"meters": 3800, "seconds": 3451, "pace": 91}]
    assert zones.swim([{"meters": 3800, "seconds": 3451}, {"meters": 1900, "seconds": 1650}], SETTINGS) is None


def test_run_deselected_result_does_not_count():
    res = [{"meters": 10000, "seconds": 2350}, {"meters": 21097.5, "seconds": 5430},
           {"meters": 42195, "seconds": 11989, "off": True}]
    r = zones.run(res, SETTINGS)
    assert len(r["results"]) == 2 and "2 Ergebnissen" in r["basis"]
    assert zones.run([{"meters": 42195, "seconds": 11989, "off": True}], SETTINGS) is None


def test_api_saves_inputs_and_offers_own_races():
    db.upsert_activities([
        {"id": "garmin:1", "date": date.today().isoformat(), "sport": "run", "name": "Stadtlauf", "duration": 2400,
         "tss": 60, "distance": 10000, "metrics": {"event_type": "race"}},
        {"id": "garmin:2", "date": date.today().isoformat(), "sport": "run", "name": "Training", "duration": 3000,
         "tss": 50, "distance": 10000, "metrics": {"event_type": "training"}},
    ])
    client = TestClient(app)
    sources = client.get("/api/zones/sources").json()
    assert [r["name"] for r in sources["races"]] == ["Stadtlauf"]
    body = {"run": {"results": [{"meters": 10000, "seconds": 2400}]}, "swim": {"results": []}, "ride": {"p20": 250}}
    res = client.post("/api/zones", json=body).json()
    assert res["run"]["vdot"] > 50 and res["ride"]["ftp"] == 238 and res["swim"] is None
    assert db.get_settings()["zone_inputs"]["run"]["results"][0]["meters"] == 10000
    assert client.post("/api/zones", json={"run": {"results": [{"meters": -1, "seconds": 10}]}}).status_code == 422


def test_vo2max_agreement_drops_outlier():
    est = [{"value": v, "error": 0.06} for v in (52, 54, 53, 70)]
    r = zones.agreement(est)
    assert r["agree"] == [0, 1, 2] and r["value"] == 53.0 and r["low"] <= 53 <= r["high"]
    assert r["confidence"]["level"] == "medium"
    alone = zones.agreement([{"value": 40, "error": 0.08}, {"value": 60, "error": 0.08}])
    assert alone["confidence"]["level"] == "low" and alone["agree"] == [] and alone["value"] == 50
    assert zones.agreement([]) is None


def test_vo2max_published_formulas():
    # Cooper: 3000 m in 12 min → (3000 − 504,9) / 44,73 = 55,8
    v = zones.vo2max({"cooper_m": 3000}, {"vdot": 55.0}, {}, [], None)
    assert [e["value"] for e in v["run"]["estimates"]] == [55.0, 55.8] and v["run"]["result"]["confidence"]["level"] == "high"
    # FRIEND: 1,74 · 300 W · 6,12 / 75 kg + 3,5 = 46,1; 5-min-Test: 16,6 + 8,87 · 300/75 = 52,1
    v = zones.vo2max({"weight": 75, "p5": 300}, None, {"ramp": 300}, [], None)
    assert [e["value"] for e in v["ride"]["estimates"]] == [46.1, 52.1]
    # Herzfrequenz-Verhältnis: 15,3 · 190 / 50 = 58,1 – allein keine Aussage über eine Sportart
    v = zones.vo2max({"rest_hr": 50}, None, {}, [], 190)
    assert v is None
    # Concept2, Mann > 75 kg, trainiert: 15,7 − 1,5 · 7,0 = 5,2 L/min → 5200 / 80 = 65,0; Geschlecht ist Pflicht
    two_k = [{"meters": 2000, "seconds": 420}]
    rower = {"weight": 80, "sex": "m"}
    assert zones.vo2max({**rower, "row_experienced": True}, None, {}, two_k, None)["row"]["estimates"][0]["value"] == 65.0
    # untrainiert: 10,7 − 0,9 · 7,0 = 4,4 L/min → 55,0; ohne Angabe keine der beiden Formeln, sondern eine Rückfrage
    assert zones.vo2max({**rower, "row_experienced": False}, None, {}, two_k, None)["row"]["estimates"][0]["value"] == 55.0
    assert zones.vo2max(rower, {"vdot": 50.0}, {}, two_k, None)["row"]["missing"][:1] == ["Trainingsstand Rudern"]
    assert "Geschlecht" in zones.vo2max({"weight": 80}, {"vdot": 50.0}, {}, two_k, None)["row"]["missing"]
    # Uth 2005: Faktor 14,5 für Frauen → 14,5 · 190 / 50 = 55,1
    uth = zones.vo2max({"rest_hr": 50, "sex": "f"}, {"vdot": 50.0}, {}, [], 190)["run"]["estimates"][1]
    assert uth["value"] == 55.1 and "Frauen" in uth["note"]


def test_vo2max_drops_impossible_values_with_a_note():
    run = zones.vo2max({"cooper_m": 700, "rest_hr": 26}, {"vdot": 50.0}, {}, [], 200)["run"]
    assert [e["key"] for e in run["estimates"]] == ["daniels"] and run["result"]["value"] == 50
    assert [(d["key"], d["value"]) for d in run["dropped"]] == [("cooper", 4.4), ("uth", 117.7)]
    only = zones.vo2max({"cooper_m": 700}, None, {}, [], None)["run"]   # nur Unmögliches: kein Ergebnis, aber ein Hinweis
    assert only["result"] is None and only["dropped"]


def test_vo2max_api_uses_garmin_and_power_curve():
    db.set_cache("garmin_metrics", "2026-01-01T00:00:00", {"vo2max": {"run": 52.0, "ride": None}})
    client = TestClient(app)
    body = {"run": {"results": [{"meters": 10000, "seconds": 2580}]}, "vo2": {"weight": 70, "rest_hr": 300}}
    assert client.post("/api/zones", json=body).status_code == 422  # Ruhepuls außerhalb des Bereichs
    body["vo2"]["rest_hr"] = 50
    res = client.post("/api/zones", json=body).json()["vo2"]
    names = [e["name"] for e in res["run"]["estimates"]]
    assert names == ["Daniels-VDOT", "Garmin", "Herzfrequenz-Verhältnis"]
    assert res["ride"]["result"] is None and "Rampentest (Bereich Rad)" in res["ride"]["missing"]


def test_settings_survive_race_times_outside_the_formulas():
    """Marathon in 5:30 h (über der Grenze der Daniels-Formeln) darf die Einstellungen nicht unlesbar machen."""
    from app import services

    db.save_settings({"zone_inputs": {"run": {"results": [{"meters": 42195, "seconds": 19800}]}}})
    assert services.settings_with_hints()["zone_inputs"]
    text = zones.check_thresholds({"ftp": 60, "weight": 72.5})[0]["text"]
    assert "72,5 kg" in text and "0,8 W/kg" in text and text.endswith("prüfen.")
    slow = {"threshold_pace": 240, "zone_inputs": {"run": {"results": [{"meters": 10000, "seconds": 3000}]}}}
    assert zones.check_thresholds(slow)[0]["text"].endswith("4:00/km.")
    assert zones.fmt_threshold("threshold_pace", 299.7) == "5:00/km"


def test_race_pace_blocks_fit_the_race():
    """Blöcke im Wettkampftempo sind höchstens ein Fünftel der Renndauer lang, zusammen höchstens etwa 80 %."""
    from app import templates

    for race_type, legs in zones.RACE_METERS.items():
        s = {**db.DEFAULT_SETTINGS, "race_type": race_type}
        expected = zones.race_seconds(race_type, s)
        for sport in legs:
            for minutes in (60, 90, 120):
                w = templates.build("race_pace", sport, minutes, s)
                block = next(x for x in w["steps"] if x["kind"] == "repeat")
                on = block["steps"][0]["duration"]
                assert on <= expected[sport] * 0.2 + 30 and block["count"] * on <= expected[sport] * 0.8 + 60, (race_type, sport)
    five = {**db.DEFAULT_SETTINGS, "race_type": "run_5k"}
    assert templates.is_hard("race_pace", "run", five)
    assert not templates.is_hard("race_pace", "run", {**five, "race_type": "ironman"})
    ironman = zones.race_seconds("ironman", {**db.DEFAULT_SETTINGS, "ftp": 250, "weight": 75})
    assert 5.2 < ironman["ride"] / 3600 < 6.0  # 180 W ≈ 32 km/h
    assert zones.race_seconds("run_ultra", five) is None and zones.race_seconds("run_5k", {}) is None
