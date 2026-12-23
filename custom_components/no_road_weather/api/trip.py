"""One trip estimate: route, situations on it, a detour when a closure blocks it, and weather along the way.

Shared by the dev server, the route entities and the estimate_trip service.
"""

import asyncio
import json
from datetime import UTC, datetime

from . import met as met_mod
from . import routing
from .avoid import avoid_multipolygon

PAD_DEG = 0.01
MAX_DETOUR_TRIES = 3  # each try adds the closures a previous detour ran into


def _box(geometry: list) -> tuple[float, float, float, float]:
    lons, lats = [p[0] for p in geometry], [p[1] for p in geometry]
    return (min(lons) - PAD_DEG, min(lats) - PAD_DEG, max(lons) + PAD_DEG, max(lats) + PAD_DEG)


def _union(a: tuple, b: tuple) -> tuple:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _geoms(situations: list[dict]) -> dict[str, dict]:
    """Closure geometries keyed by their JSON, so several records of one situation count once."""
    return {json.dumps(s["geometry"], sort_keys=True): s["geometry"] for s in situations if s["closed"] and s.get("geometry")}


async def _find_detour(router, vv, origin, dest, on_route: list[dict], box: tuple, fc: dict, **opts) -> dict:
    if not getattr(router, "supports_avoid", False):
        return {"status": "unsupported", "reason": "the routing provider cannot avoid areas (use OpenRouteService)"}
    closures = _geoms(on_route)
    if not closures:
        return {"status": "none", "reason": "the closure has no map geometry to route around"}
    for _ in range(MAX_DETOUR_TRIES):
        try:
            route = await router.route(origin, dest, avoid=avoid_multipolygon(list(closures.values())), **opts)
        except Exception as err:  # noqa: BLE001 - e.g. no route exists, or a hosted-API limit
            return {"status": "none", "reason": str(err)[:200]}
        try:
            rbox = _box(route["geometry"])
            if _union(box, rbox) != box:  # the detour leaves the area we already have situations for
                box = _union(box, rbox)
                fc = await vv.situations_box(box)
            on = routing.situations_on_route(fc, route["geometry"])
        except Exception as err:  # noqa: BLE001
            return {"status": "error", "reason": f"could not check the detour for closures: {err}"[:200]}
        new = {k: g for k, g in _geoms(on).items() if k not in closures}
        if not new:
            return {
                "status": "found",
                "route": route,
                "estimate": routing.estimate(route, on),
                "situations": on,
                "avoided": [s["description"] for s in on_route if s["closed"]],
            }
        closures.update(new)
    return {"status": "none", "reason": "every alternative route runs into another closure"}


async def plan_trip(
    router, vv, met, origin, dest, depart: datetime | None = None, samples: int = 5, via=(), preference: str | None = None
) -> dict:
    """origin/dest/via are (lat, lon); via points are stops the route must pass (a way to choose between roads).
    Raises on routing failure; a failing weather or situation source degrades that part only."""
    depart = depart or datetime.now(UTC)
    opts: dict = {}
    if via:
        opts["via"] = tuple(via)
    if preference:
        opts["preference"] = preference
    route = await router.route(origin, dest, **opts)
    errors = {}
    box, fc = _box(route["geometry"]), {"features": []}
    try:
        fc = await vv.situations_box(box)
        on_route = routing.situations_on_route(fc, route["geometry"])
    except Exception as err:  # noqa: BLE001
        on_route, errors["situations"] = [], f"{type(err).__name__}: {err}"

    estimate = routing.estimate(route, on_route)
    detour = await _find_detour(router, vv, origin, dest, on_route, box, fc, **opts) if estimate["blocked"] else None
    if detour and detour["status"] == "found":
        d = detour["estimate"]
        recommended = {
            "via": "detour" if not d["blocked"] else None,
            "duration_s": d["estimated_duration_s"],
            "distance_km": d["distance_km"],
            "extra_s": d["estimated_duration_s"] - estimate["base_duration_s"],
        }
    elif detour:
        recommended = {"via": None, "reason": detour["reason"]}
    else:
        recommended = {
            "via": "original",
            "duration_s": estimate["estimated_duration_s"],
            "distance_km": estimate["distance_km"],
            "extra_s": 0,
        }

    # weather follows the route we recommend (the detour when there is one)
    path = detour["route"] if recommended["via"] == "detour" else route
    points = routing.sample_points(path, depart, samples)
    results = await asyncio.gather(*(met.forecast(p["lat"], p["lon"]) for p in points), return_exceptions=True)
    weather = []
    for p, res in zip(points, results, strict=True):
        row = None if isinstance(res, Exception) else routing.forecast_at(met_mod.parse_forecast(res), p["eta"])
        weather.append({"lat": round(p["lat"], 4), "lon": round(p["lon"], 4), "eta": p["eta"].isoformat(), "forecast": row})
    if any(isinstance(r, Exception) for r in results):
        errors["weather"] = "forecast unavailable for some points"
    return {
        "estimate": estimate,
        "situations": on_route,
        "detour": detour,
        "recommended": recommended,
        "weather_along_route": weather,
        "errors": errors,
        "route": route,
    }


def public_result(result: dict) -> dict:
    """The result without map geometry: small enough for service responses and JSON pages."""

    def strip(items):
        return [{k: v for k, v in s.items() if k != "geometry"} for s in items]

    out = {k: v for k, v in result.items() if k != "route"}
    out["situations"] = strip(result["situations"])
    if result.get("detour"):
        d = {k: v for k, v in result["detour"].items() if k != "route"}
        if "situations" in d:
            d["situations"] = strip(d["situations"])
        out["detour"] = d
    return out
