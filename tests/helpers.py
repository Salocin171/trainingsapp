"""Gemeinsame Testdaten."""
from app import db

# Erfundener Athlet mit festen, gemessenen Schwellen (unabhängig von den Standardwerten der App), Wettkampf am
# 27.6.2027, 12-h-Wochen
THRESHOLDS = {"ftp": 250, "lthr_run": 170, "lthr_ride": 165, "lthr_row": 165, "max_hr": 190, "threshold_pace": 300,
              "css": 105, "row_pace": 125}
SETTINGS = {**db.DEFAULT_SETTINGS, **THRESHOLDS,
            "threshold_meta": {k: {"source": "test", "date": "2026-10-01"} for k in THRESHOLDS},
            "goal_name": "Ironman Kuckuckshausen", "goal_date": "2027-06-27", "week_hours": 12,
            "setup_done": True, "heat_training": True}
