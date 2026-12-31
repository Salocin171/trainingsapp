"""Efficiency Factor (Watt/Tempo bei Referenzpuls)."""
from datetime import date

import pytest


def test_ef_series_skips_mixed_and_off_intensity_rides():
    from app import analysis

    def ride(day, np_, avg_power, hr, zones=(0, 3600, 0, 0, 0), **extra):
        return {"date": f"2026-11-{day:02d}", "sport": "ride", "name": f"R{day}", "duration": 7200,
                "metrics": {"np": np_, "avg_power": avg_power, "avg_hr": hr, "hr_zones": list(zones), **extra}}

    acts = [
        ride(1, 250, 248, 145),                                # gleichmäßige Grundlage → zählt
        ride(2, 300, 250, 148, zones=(0, 2500, 400, 700, 0)),  # 1 h Intervalle + 1 h locker → hohe NP, niedriger Puls
        ride(3, 280, 240, 135),                                # Kurzintervalle ohne Puls in Z4 → VI zu hoch
        ride(4, 160, 159, 125),                                # Ausrollen < 45 % FTP
        ride(5, 320, 318, 160),                                # Schwelle ≥ 80 % FTP
        ride(6, 250, 247, 140, anaerobic_te=2.1),              # Antritte laut Garmin
        ride(7, 250, 236, 140, indoor=True),                   # Rolle: VI 1,06 > 1,05
        ride(8, 240, 238, 142, event_type="race"),
    ]
    e = analysis.ef_series(acts, date(2026, 11, 25), ftp=385)["ride"]
    assert [p["name"] for p in e["points"]] == ["R1"]
    reasons = {x["name"]: x["reason"] for x in e["excluded"]}
    assert set(reasons) == {"R2", "R3", "R4", "R5", "R6", "R7", "R8"}
    assert "ungleichmäßig" in reasons["R3"] and "ungleichmäßig" in reasons["R7"]
    assert "zu locker" in reasons["R4"] and "zu intensiv" in reasons["R5"]
    assert "anaerob" in reasons["R6"] and reasons["R8"] == "Wettkampf"
    assert e["np_range"] == [173, 308] and e["ref_hr"] == 145


def test_ef_series_normalizes_to_reference_hr_and_detects_bricks():
    from app import analysis

    # gleiche Form: Puls = 80 + 0,25 × Watt → bei jedem Puls dieselbe Leistung beim Referenzpuls
    rides = [{"date": f"2026-11-{d:02d}", "sport": "ride", "name": "R", "duration": 5400,
              "metrics": {"np": w, "avg_power": w, "avg_hr": 80 + 0.25 * w, "hr_zones": [0, 3600, 0, 0, 0],
                          "start_time": f"2026-11-{d:02d} 08:00:00"}}
             for d, w in zip(range(1, 13), (200, 220, 240, 260, 280, 210, 230, 250, 270, 205, 245, 265))]
    run = {"date": "2026-11-05", "sport": "run", "name": "Koppel", "duration": 1800,
           "metrics": {"avg_hr": 150, "gap": 3.0, "hr_zones": [0, 1800, 0, 0, 0], "start_time": "2026-11-05 09:40:00"}}
    r = analysis.ef_series(rides + [run], date(2026, 11, 25), ftp=385)
    assert abs(r["ride"]["slope"] - 0.25) < 0.01
    at_ref = {p["at_ref"] for p in r["ride"]["points"]}
    assert max(at_ref) - min(at_ref) < 1                   # Intensität herausgerechnet
    assert r["run"]["excluded"][0]["reason"].startswith("Koppellauf")


def test_ef_series_scales_with_performance_level():
    """Halbe Watt bei halber FTP und gleichem Puls → gleiche Einheiten zählen, Steigung doppelt so steil."""
    from app import analysis

    def rides(factor):
        return [{"date": f"2026-11-{d:02d}", "sport": "ride", "name": f"R{d}", "duration": 5400,
                 "metrics": {"np": w * factor, "avg_power": w * factor, "avg_hr": hr, "hr_zones": [0, 3600, 0, 0, 0]}}
                for d, (w, hr) in enumerate(((200, 130), (230, 140), (260, 146), (215, 137), (245, 141)), start=1)]

    strong = analysis.ef_series(rides(1), date(2026, 11, 25), ftp=385)["ride"]
    weak = analysis.ef_series(rides(0.5), date(2026, 11, 25), ftp=192.5)["ride"]
    assert len(strong["points"]) == len(weak["points"]) == 5
    assert weak["slope"] == pytest.approx(2 * strong["slope"], abs=0.002)  # zu wenig Paare → Standard, skaliert mit FTP
    assert weak["slope"] == pytest.approx(110 / 192.5, abs=0.001)
    assert [p["at_ref"] for p in weak["points"]] == pytest.approx([p["at_ref"] / 2 for p in strong["points"]], abs=0.1)


def _stream(minutes: int, hr_first: float, hr_second: float, speed: float = 3.0) -> dict:
    """Lauf-Verlauf alle 10 s: konstantes Tempo, Puls in der ersten/zweiten Hälfte (ab Minute 10 gezählt)."""
    t = list(range(0, minutes * 60, 10))
    middle = (600 + t[-1]) / 2
    return {"t": t, "hr": [hr_first if x < middle else hr_second for x in t], "gap": [speed] * len(t),
            "speed": [speed] * len(t)}


def test_decoupling_measures_hr_drift():
    from app import analysis

    assert analysis.decoupling(_stream(120, 145, 145), "run") == 0
    assert analysis.decoupling(_stream(120, 145, 155), "run") == pytest.approx(6.5, abs=0.1)
    assert analysis.decoupling(_stream(15, 145, 160), "run") is None      # nach dem Aufwärmen zu wenig übrig
    assert analysis.decoupling({"t": [0, 10], "hr": [140, 140]}, "ride") is None  # keine Leistung im Verlauf


def _runs(days, speed=3.0, hr=150):
    return [{"id": f"r{d}", "date": f"2026-11-{d:02d}", "sport": "run", "name": f"L{d}", "duration": 3000,
             "metrics": {"avg_hr": hr, "gap": speed, "hr_zones": [0, 3000, 0, 0, 0],
                         "start_time": f"2026-11-{d:02d} 07:00:00"}} for d in days]


def test_ef_series_long_runs_count_without_drift():
    from app import analysis

    def long_run(day, name):
        return {"id": name, "date": f"2026-11-{day:02d}", "sport": "run", "name": name, "duration": 2 * 3600,
                "metrics": {"avg_hr": 150, "gap": 3.0, "hr_zones": [0, 7200, 0, 0, 0]}}

    acts = _runs((1, 3, 5, 7, 9)) + [long_run(4, "steady"), long_run(6, "drift"), long_run(8, "nostream")]
    r = analysis.ef_series(acts, date(2026, 11, 25), drift={"steady": 1.2, "drift": 8.4})["run"]
    notes = {p["name"]: p.get("note") for p in r["points"]}
    assert notes["steady"] == "lang (2.0 h), Puls-Drift 1 %"
    assert "nostream" in notes                                  # kein Verlauf → wie die Nachbarn → zählt
    assert [x["reason"] for x in r["excluded"]] == ["lang (2.0 h): Puls-Drift 8 %"]


def test_ef_series_brick_runs_count_unless_hr_raised_by_ride():
    from app import analysis

    def ride(day):
        return {"id": f"b{day}", "date": f"2026-11-{day:02d}", "sport": "ride", "name": "Rad", "duration": 5400,
                "metrics": {"np": 240, "avg_power": 238, "avg_hr": 135, "hr_zones": [0, 5400, 0, 0, 0],
                            "start_time": f"2026-11-{day:02d} 15:00:00"}}

    def brick(day, speed, hr):
        return {"id": f"k{day}", "date": f"2026-11-{day:02d}", "sport": "run", "name": f"K{day}", "duration": 2400,
                "metrics": {"avg_hr": hr, "gap": speed, "hr_zones": [0, 2400, 0, 0, 0],
                            "start_time": f"2026-11-{day:02d} 16:40:00"}}

    acts = (_runs((1, 3, 5, 7, 9, 11)) + [ride(4), brick(4, 3.1, 150)]    # guter Koppellauf: schneller als sonst
            + [ride(8), brick(8, 3.0, 160)])                              # gleiches Tempo, 10 bpm mehr → Rad wirkt nach
    r = analysis.ef_series(acts, date(2026, 11, 25))["run"]
    assert "K4" in {p["name"] for p in r["points"]}
    out = {x["name"]: x["reason"] for x in r["excluded"]}
    assert set(out) == {"K8"} and "Puls vom Radfahren erhöht" in out["K8"]
    # Drift über 5 % schließt auch einen schnellen Koppellauf aus
    r = analysis.ef_series(acts, date(2026, 11, 25), drift={"k4": 7.0})["run"]
    assert any(x["name"] == "K4" and "Drift 7 %" in x["reason"] for x in r["excluded"])


def test_analysis_does_not_wait_for_old_garmin_values(monkeypatch):
    """Garmin braucht Sekunden: refresh=0 antwortet mit den letzten Kennzahlen, erst der Abruf danach holt neue."""
    from fastapi.testclient import TestClient
    from app import db
    from app.main import app
    from app.sync import garmin

    monkeypatch.setattr(garmin, "is_connected", lambda: True)
    monkeypatch.setattr(garmin, "import_metrics", lambda today: {"heat_acclimation": 20})
    db.set_cache("garmin_metrics", "2026-01-01T00:00", {"heat_acclimation": 10})
    answers = [TestClient(app).get("/api/analysis", params=p).json() for p in ({"refresh": 0}, {}, {"refresh": 0})]
    assert [(a["garmin"]["heat_acclimation"], a["garmin_due"]) for a in answers] == [(10, True), (20, False), (20, False)]
    monkeypatch.setattr(garmin, "import_metrics", lambda today: 1 / 0)
    failed = TestClient(app).get("/api/analysis", params={"refresh": 1}).json()  # Garmin fällt aus: letzte Werte und die Meldung
    assert (failed["garmin"]["heat_acclimation"], failed["garmin_error"], failed["garmin_due"]) == (20, "division by zero", False)
