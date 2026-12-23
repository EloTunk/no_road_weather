"""Speed limits from NVDB (Nasjonal vegdatabank, object type 105 "Fartsgrense") to correct the routing engine's travel time.

Data from Statens vegvesen, open. NVDB API LES v4; with srid=4326 the WKT comes as "lat lon z".
"""

import math
import re
from collections import defaultdict

from .geo import haversine_km

BASE = "https://nvdbapiles.atlas.vegvesen.no/vegobjekter/api/v4"
LIMIT_PROPERTY = 2021  # egenskap "Fartsgrense", km/h
MAX_PAGES = 5  # 800 objects a page
# shortcut: one flat factor for acceleration, junctions and queues; calibrate against measured travel times if they exist.
REAL_SPEED_FACTOR = 0.85
MIN_COVERAGE = 0.8  # share of the route length that must have a matching limit, else keep the routing engine's time
SNAP_M = 25
CELL = 0.0005  # degrees, ~55 m of latitude

_TRIPLE = re.compile(r"(-?\d+\.?\d*)\s+(-?\d+\.?\d*)(?:\s+-?\d+\.?\d*)?")


def parse_wkt(wkt: str) -> list[list[tuple[float, float]]]:
    """LINESTRING / MULTILINESTRING (lat lon [z], ...) -> lines of (lat, lon)."""
    parts = re.findall(r"\(([^()]+)\)", wkt)
    return [[(float(a), float(b)) for a, b, *_ in _TRIPLE.findall(part)] for part in parts]


def parse_limits(js: dict) -> list[dict]:
    out = []
    for o in js.get("objekter", []):
        limit = next((e["verdi"] for e in o.get("egenskaper", []) if e.get("id") == LIMIT_PROPERTY), None)
        wkt = (o.get("geometri") or {}).get("wkt")
        if isinstance(limit, (int, float)) and limit > 0 and wkt:
            out.append({"limit": limit, "lines": parse_wkt(wkt)})
    return out


class NvdbClient:
    def __init__(self, session, user_agent: str, base: str = BASE):
        self._s, self._ua, self._base = session, user_agent, base

    async def speed_limits(self, box: tuple[float, float, float, float]) -> list[dict]:
        """box = (min_lon, min_lat, max_lon, max_lat). Follows the API's paging up to MAX_PAGES."""
        url = f"{self._base}/vegobjekter/105"
        params = {
            "kartutsnitt": ",".join(f"{v:.5f}" for v in box),
            "inkluder": "egenskaper,geometri",
            "srid": "4326",
            "geometritoleranse": "5",
            "antall": "800",
        }
        headers = {"User-Agent": self._ua, "X-Client": self._ua, "Accept": "application/json"}
        out: list[dict] = []
        for _ in range(MAX_PAGES):
            async with self._s.get(url, params=params, headers=headers) as r:
                r.raise_for_status()
                js = await r.json(content_type=None)
            out += parse_limits(js)
            nxt = (js.get("metadata") or {}).get("neste")
            if not nxt:
                break
            url, params = nxt["href"], None  # the next link carries every parameter
        return out


def _densify(a, b, step_m=10.0):
    n = max(1, math.ceil(haversine_km(a[0], a[1], b[0], b[1]) * 1000 / step_m))
    return [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n)]


def _index(limits: list[dict]) -> dict:
    grid = defaultdict(list)
    for item in limits:
        for line in item["lines"]:
            for a, b in zip(line, line[1:], strict=False):
                for lat, lon in _densify(a, b):
                    grid[(round(lat / CELL), round(lon / CELL))].append((lat, lon, item["limit"]))
    return grid


def _limit_at(lat: float, lon: float, grid: dict) -> float | None:
    ci, cj = round(lat / CELL), round(lon / CELL)
    best, best_d = None, SNAP_M / 1000
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            for plat, plon, limit in grid.get((ci + di, cj + dj), ()):
                d = haversine_km(lat, lon, plat, plon)
                if d <= best_d:
                    best, best_d = limit, d
    return best


def route_time(route: dict, limits: list[dict]) -> dict:
    """Travel time from speed limits along route["geometry"] ([lon, lat] points).

    Stretches without a matching limit (ferries, new roads) are timed at the routing engine's own average speed.
    Returns {"duration_s", "coverage", "engine_duration_s"}.
    """
    grid = _index(limits)
    g = route["geometry"]
    avg_ms = route["distance_m"] / route["duration_s"] if route["duration_s"] else 10.0
    matched = total = secs = 0.0
    for (lo1, la1), (lo2, la2) in zip(g, g[1:], strict=False):
        length = haversine_km(la1, lo1, la2, lo2) * 1000
        if length == 0:
            continue
        limit = _limit_at((la1 + la2) / 2, (lo1 + lo2) / 2, grid)
        total += length
        if limit:
            matched += length
            secs += length / (limit / 3.6 * REAL_SPEED_FACTOR)
        else:
            secs += length / avg_ms
    return {"duration_s": secs, "coverage": matched / total if total else 0.0, "engine_duration_s": route["duration_s"]}


def apply_limits(route: dict, limits: list[dict]) -> dict:
    """A copy of the route whose duration comes from the speed limits when they cover enough of it."""
    t = route_time(route, limits)
    if t["coverage"] < MIN_COVERAGE:
        return route | {"speed_source": "routing", "speed_coverage": round(t["coverage"], 2)}
    return route | {
        "duration_s": t["duration_s"],
        "engine_duration_s": route["duration_s"],
        "speed_source": "nvdb",
        "speed_coverage": round(t["coverage"], 2),
    }
