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
    z2 = r["zone2"]
    assert z2["method"] == "Schnittmenge aller Modelle"
    for m in r["models"]:  # wahrscheinliche Zone 2 liegt in jedem Modell
        assert m["fast"] <= z2["fast"] < z2["slow"] <= m["slow"]
    assert r["threshold_pace"] * 1.14 <= z2["fast"]  # deutlich langsamer als die Schwelle


def test_run_personal_curve_and_inconsistent_results():
    r = zones.run([{"meters": 5000, "seconds": 21 * 60}, {"meters": 42195, "seconds": 3 * 3600 + 35 * 60}], SETTINGS)
    assert r["riegel"]["exponent"] > 1.06 and "Engpass" in r["riegel"]["text"]
    assert r["basis"].startswith("persönliche Kurve")
    # Marathon schneller als 5 km pro km → keine plausible Kurve, Median statt Ausreißer-Extrapolation
    odd = zones.run([{"meters": 5000, "seconds": 30 * 60}, {"meters": 42195, "seconds": 3 * 3600}], SETTINGS)
    assert odd["basis"].startswith("Median") and odd["riegel"] is None
    assert zones.run([{"meters": 400, "seconds": 70}], SETTINGS) is None  # außerhalb der Formeln (< 3,5 min)


def test_ride_candidates_and_coggan():
    r = zones.ride({"p20": 280, "ramp": 360}, SETTINGS, [{"method": "Beste 60 min", "watts": 262}])
    assert [c["watts"] for c in r["candidates"]] == [266, 270, 262] and r["ftp"] == 266
    assert r["zones"][1] == {"zone": "Z2 Grundlage", "low": 149, "high": 200}
    assert r["zone2"] == {"low": 173, "high": 200, "method": "Schnittmenge aller Modelle"}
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
    h = zones.heart({"max_hr": 190, "lthr_run": 170})
    assert h["zone2"]["run"] == {"low": 144, "high": 151, "method": "Friel: 85–89 % LTHR Laufen"}
    assert h["zone2"]["ride"]["low"] == 114 and "Maximalpulses" in h["zone2"]["ride"]["method"]
    assert zones.heart({}) is None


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
