"""Routing (OSRM-compatible API) + route/situation overlay. Delay figures are ESTIMATES, not live-traffic ETAs."""

import json
import time
from collections import defaultdict
from datetime import datetime, timedelta

from .geo import _points, haversine_km
from .vegvesen import is_active, summarize_situation

SNAP_RADIUS_M = 5000
DEMO_BASE = "https://router.project-osrm.org"  # demo server: testing only, configure your own for real use

# shortcut: fixed minutes per situation type, a crude guess; replace with data if a better source appears.
DELAY_MIN = {
    "temporaryTrafficLights": 2,
    "trafficBeingManuallyDirected": 3,
    "speedRestrictionInOperation": 1,
    "narrowLanes": 1,
    "intermittentShortTermClosures": 5,
    "damagedRoadSurface": 1,
}


class OsrmClient:
    def __init__(self, session, user_agent: str, base: str = DEMO_BASE):
        self._s, self._ua, self._base = session, user_agent, base.rstrip("/")

    supports_avoid = False

    async def route(
        self, origin: tuple[float, float], dest: tuple[float, float], avoid: dict | None = None, via=(), preference: str | None = None
    ) -> dict:
        """origin/dest/via are (lat, lon). Returns {duration_s, distance_m, geometry[[lon, lat]]}. OSRM has no preference option."""
        if avoid:
            raise NotImplementedError("OSRM cannot avoid areas; detours need OpenRouteService")
        coords = ";".join(f"{p[1]:.5f},{p[0]:.5f}" for p in (origin, *via, dest))
        async with self._s.get(
            f"{self._base}/route/v1/driving/{coords}",
            params={"overview": "full", "geometries": "geojson"},
            headers={"User-Agent": self._ua},
        ) as r:
            r.raise_for_status()
            return parse_route(await r.json(content_type=None))


class OrsClient:
    """OpenRouteService directions (api.openrouteservice.org). Needs the user's own API key; free tier is rate limited."""

    # api.openrouteservice.org was deprecated and shut down in 2026 (answers 410 Gone); existing keys work on api.heigit.org
    BASE = "https://api.heigit.org/openrouteservice"
    ALT_TTL = 1800
    TTL = 600  # seconds; protects the free daily quota when a coordinator polls

    def __init__(self, session, user_agent: str, api_key: str, base: str = BASE, profile: str = "driving-car"):
        if not api_key:
            raise ValueError("OpenRouteService needs an API key")
        self._s, self._ua, self._key, self._base, self._profile = session, user_agent, api_key, base.rstrip("/"), profile
        self._cache: dict[tuple, tuple[float, dict]] = {}

    supports_avoid = True  # options.avoid_polygons; hosted API limits: route <=150 km, polygon <=200 km2 and <=20 km across

    supports_alternatives = True  # ORS: only for two-point routes up to 100 km

    async def _cached(self, key: tuple, ttl: int, body: dict, parse):
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        headers = {"User-Agent": self._ua, "Authorization": self._key, "Content-Type": "application/json"}
        async with self._s.post(f"{self._base}/v2/directions/{self._profile}/geojson", json=body, headers=headers) as r:
            if r.status == 410:
                raise RuntimeError("OpenRouteService endpoint has been retired (HTTP 410); update the integration")
            if r.status in (401, 403):
                raise PermissionError("OpenRouteService rejected the API key")
            if r.status == 429:
                raise RuntimeError("OpenRouteService rate limit reached")
            if r.status >= 400:
                raise RuntimeError(f"OpenRouteService HTTP {r.status}: {await _ors_error(r)}")
            out = parse(await r.json(content_type=None))
        self._cache[key] = (time.time(), out)
        return out

    def _body(self, pts, preference, **extra) -> dict:
        # radiuses: ORS default snaps only within 350 m of a road and fails otherwise; a saved place may sit further away
        body = {"coordinates": [[p[1], p[0]] for p in pts], "radiuses": [SNAP_RADIUS_M] * len(pts), **extra}
        if preference:
            body["preference"] = preference  # fastest | shortest | recommended
        return body

    async def route(
        self, origin: tuple[float, float], dest: tuple[float, float], avoid: dict | None = None, via=(), preference: str | None = None
    ) -> dict:
        pts = (origin, *via, dest)
        key = (
            tuple((round(p[0], 3), round(p[1], 3)) for p in pts),  # ~100 m: a moving person must not burn the quota
            preference,
            json.dumps(avoid, sort_keys=True) if avoid else None,
        )
        return await self._cached(
            key, self.TTL, self._body(pts, preference, **({"options": {"avoid_polygons": avoid}} if avoid else {})), parse_ors
        )

    async def alternatives(self, origin: tuple[float, float], dest: tuple[float, float], preference: str | None = None) -> list[dict]:
        """Up to 3 different routes, best first. Cached longer than a plain route: roads rarely change and it costs one request."""
        pts = (origin, dest)
        key = ("alt", *((round(p[0], 3), round(p[1], 3)) for p in pts), preference)
        alt = {"alternative_routes": {"target_count": 3, "share_factor": 0.6, "weight_factor": 1.6}}
        return await self._cached(key, self.ALT_TTL, self._body(pts, preference, **alt), parse_ors_all)


async def _ors_error(r) -> str:
    """ORS explains failures in the body (e.g. 'Could not find routable point'); surface that instead of a bare status."""
    try:
        err = (await r.json(content_type=None)).get("error")
        return str(err.get("message") if isinstance(err, dict) else err)[:200]
    except Exception:  # noqa: BLE001
        return "no details"


def parse_ors_all(js: dict) -> list[dict]:
    feats = js.get("features") or []
    if not feats:
        raise ValueError("no route")
    return [
        {
            "duration_s": f["properties"]["summary"]["duration"],
            "distance_m": f["properties"]["summary"]["distance"],
            "geometry": f["geometry"]["coordinates"],
        }
        for f in feats
    ]


def parse_ors(js: dict) -> dict:
    return parse_ors_all(js)[0]


def parse_route(js: dict) -> dict:
    if js.get("code") != "Ok" or not js.get("routes"):
        raise ValueError(f"no route: {js.get('code')}")
    r = js["routes"][0]
    return {"duration_s": r["duration"], "distance_m": r["distance"], "geometry": r["geometry"]["coordinates"]}  # [lon, lat]


def _grid(points, cell=0.01):
    g = defaultdict(list)
    for lon, lat in points:
        g[(round(lat / cell), round(lon / cell))].append((lat, lon))
    return g


def _min_dist(lat, lon, grid, cell=0.01):
    ci, cj = round(lat / cell), round(lon / cell)
    best = None
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            for plat, plon in grid.get((ci + di, cj + dj), ()):
                d = haversine_km(lat, lon, plat, plon)
                best = d if best is None or d < best else best
    return best


def situations_on_route(fc: dict, geometry: list, corridor_km: float = 0.3) -> list[dict]:
    """Active situations (raw WFS FeatureCollection) with any vertex within corridor_km of the route.

    Uses a ~1 km grid, so corridor_km must be below ~1.
    """
    grid = _grid(geometry)
    out = []
    for f in fc["features"]:
        if not is_active(f):
            continue
        ds = (_min_dist(la, lo, grid) for lo, la in _points(f["geometry"]["coordinates"])) if f.get("geometry") else ()
        d = min((x for x in ds if x is not None), default=None)
        if d is not None and d <= corridor_km:
            out.append({**summarize_situation(f), "distance_km": d, "geometry": f.get("geometry")})
    return sorted(out, key=lambda s: (not s["closed"], s["distance_km"]))


def estimate(route: dict, on_route: list[dict]) -> dict:
    blocked = [s for s in on_route if s["closed"]]
    delay_min = sum(DELAY_MIN.get(t, 0) for s in on_route if not s["closed"] for t in set(s["types"]) & DELAY_MIN.keys())
    return {
        "base_duration_s": round(route["duration_s"]),
        "estimated_delay_s": delay_min * 60,
        "estimated_duration_s": round(route["duration_s"]) + delay_min * 60,
        "distance_km": round(route["distance_m"] / 1000, 1),
        "blocked": bool(blocked),  # routing engine does not know about closures: a blocked route needs a detour
        "closures": [s["description"] for s in blocked],
        "situation_count": len(on_route),
        "speed_source": route.get("speed_source", "routing"),  # "nvdb": timed with the real speed limits
        "routing_duration_s": round(route.get("engine_duration_s", route["duration_s"])),
        "note": "estimate: base route time plus fixed allowances for situations on the route; no live traffic",
    }


def sample_points(route: dict, depart: datetime, n: int = 5) -> list[dict]:
    """n points evenly along the route with the expected passing time (n>=2)."""
    g, total = route["geometry"], route["duration_s"]
    out = []
    for i in range(n):
        idx = round(i * (len(g) - 1) / (n - 1))
        lon, lat = g[idx]
        out.append({"lat": lat, "lon": lon, "eta": depart + timedelta(seconds=total * idx / max(len(g) - 1, 1))})
    return out


def forecast_at(rows: list[dict], when: datetime) -> dict | None:
    """Forecast row (from met.parse_forecast) nearest to `when` (tz-aware)."""
    best = min(rows, key=lambda r: abs(datetime.fromisoformat(r["time"].replace("Z", "+00:00")) - when), default=None)
    return best
