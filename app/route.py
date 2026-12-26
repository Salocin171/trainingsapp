"""Strecke einer Einheit aus GPS-Punkten, für die Linie und das Höhenprofil im Aktivitätsdialog (js/route.js).

Punkte: [Breite, Länge, Höhe in m oder None, Meter seit dem Start]. Reine Funktionen; die Punkte kommen aus
sync/garmin.import_route bzw. activity_files."""
import math

MAX_POINTS = 800  # reicht für eine Linie von 900 px; bei 125 km liegt alle 160 m ein Punkt


def distance(points: list[tuple[float, float]]) -> float:
    """Strecke in Metern aus Koordinaten (Haversine)."""
    total = 0.0
    for (lat1, lon1), (lat2, lon2) in zip(points, points[1:]):
        p1, p2 = math.radians(lat1), math.radians(lat2)
        dp, dl = p2 - p1, math.radians(lon2 - lon1)
        a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        total += 2 * 6371000 * math.asin(math.sqrt(min(1.0, a)))
    return total


def simplify(points: list) -> list[list]:
    """Punkte ohne Position weglassen, Meter ab 0 zählen (im Triathlon zählt Garmin über alle Teile weiter; ohne Angabe aus den
    Koordinaten) und auf MAX_POINTS kürzen. Leer, wenn es keine Strecke gibt (Rolle, Becken)."""
    points = [p for p in points if p[0] is not None and p[1] is not None]
    if len(points) < 2:
        return []
    if any(p[3] is None for p in points):
        meters = [0.0]
        for a, b in zip(points, points[1:]):
            meters.append(meters[-1] + distance([a[:2], b[:2]]))
    else:
        meters = [p[3] - points[0][3] for p in points]
    size = math.ceil(len(points) / MAX_POINTS)
    keep = [*range(0, len(points) - 1, size), len(points) - 1]
    return [[round(points[i][0], 5), round(points[i][1], 5), None if points[i][2] is None else round(points[i][2], 1),
             round(meters[i])] for i in keep]
