"""Turn closure geometries into a GeoJSON MultiPolygon of small boxes along them, for a router's "avoid areas" option."""

import math


def _lines(geom: dict) -> list[list[list[float]]]:
    t, c = geom["type"], geom["coordinates"]
    if t == "Point":
        return [[c, c]]
    if t == "LineString":
        return [c]
    if t == "MultiLineString":
        return list(c)
    if t == "Polygon":
        return [ring for ring in c]
    if t == "MultiPolygon":
        return [ring for poly in c for ring in poly]
    return []


def _decimate(line: list[list[float]], max_segments: int) -> list[list[float]]:
    if len(line) - 1 <= max_segments:
        return line
    idx = sorted({round(i * (len(line) - 1) / max_segments) for i in range(max_segments + 1)})
    return [line[i] for i in idx]


def _quad(a: list[float], b: list[float], width_m: float) -> list[list[float]]:
    """Counter-clockwise box of half-width `width_m` around segment a-b, extended by the same amount at both ends."""
    lat0 = (a[1] + b[1]) / 2
    kx, ky = 111_320 * math.cos(math.radians(lat0)), 110_540
    dx, dy = (b[0] - a[0]) * kx, (b[1] - a[1]) * ky
    length = math.hypot(dx, dy)
    ux, uy = (dx / length, dy / length) if length > 0.5 else (1.0, 0.0)  # degenerate segment: axis-aligned square
    nx, ny = -uy, ux
    w = width_m

    def pt(base, su, sn):
        return [base[0] + (su * ux + sn * nx) * w / kx, base[1] + (su * uy + sn * ny) * w / ky]

    ring = [pt(a, -1, -1), pt(b, 1, -1), pt(b, 1, 1), pt(a, -1, 1)]
    return [*ring, ring[0]]


def avoid_multipolygon(geometries: list[dict], width_m: float = 60, max_segments: int = 40) -> dict:
    """Boxes (not one big polygon) keep every polygon small, which matters for the hosted API's per-polygon size limits."""
    polys = []
    for g in geometries:
        for line in _lines(g):
            line = _decimate(line, max_segments)
            for a, b in zip(line, line[1:], strict=False):
                polys.append([_quad(a, b, width_m)])
    return {"type": "MultiPolygon", "coordinates": polys}
