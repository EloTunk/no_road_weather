"""Small geo helpers (no dependencies)."""

import math


def trunc4(x: float) -> float:
    """MET rejects more than 4 decimals; truncate, don't round."""
    return math.trunc(x * 10_000) / 10_000


def bbox(lat: float, lon: float, radius_km: float) -> tuple[float, float, float, float]:
    """(lon_min, lat_min, lon_max, lat_max) around a point."""
    dlat = radius_km / 111.0
    dlon = radius_km / (111.0 * max(math.cos(math.radians(lat)), 0.01))
    return (lon - dlon, lat - dlat, lon + dlon, lat + dlat)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(a))


def _points(coords):
    if coords and isinstance(coords[0], (int, float)):
        yield coords
    else:
        for c in coords or []:
            yield from _points(c)


def distance_km(lat: float, lon: float, geometry: dict | None) -> float | None:
    """Distance to the nearest vertex of a GeoJSON geometry (lon,lat).

    shortcut: vertex distance, not segment distance; fine for dense road geometry, upgrade if long straight segments matter.
    """
    if not geometry:
        return None
    return min((haversine_km(lat, lon, p[1], p[0]) for p in _points(geometry["coordinates"])), default=None)
