"""One trip estimate: route, situations on it, a detour when a closure blocks it, and weather along the way.

Shared by the dev server, the route entities and the estimate_trip service.
"""

import asyncio
import json
from datetime import UTC, datetime

from . import met as met_mod
from . import nvdb as nvdb_mod
from . import routing
from .avoid import avoid_multipolygon

PAD_DEG = 0.01
MIN_SAVING_S = 180  # an alternative must be this much faster than the normal route to be called better
LIMIT_PAD = (0.1, 0.04)  # degrees lon/lat (~4 km) around the route in which speed limits are fetched
MAX_DETOUR_TRIES = 3  # each try adds the closures a previous detour ran into


def _box(geometry: list) -> tuple[float, float, float, float]:
    lons, lats = [p[0] for p in geometry], [p[1] for p in geometry]
    return (min(lons) - PAD_DEG, min(lats) - PAD_DEG, max(lons) + PAD_DEG, max(lats) + PAD_DEG)


def _pad(box: tuple) -> tuple:
    return (box[0] - LIMIT_PAD[0], box[1] - LIMIT_PAD[1], box[2] + LIMIT_PAD[0], box[3] + LIMIT_PAD[1])


def _union(a: tuple, b: tuple) -> tuple:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _geoms(situations: list[dict]) -> dict[str, dict]:
    """Closure geometries keyed by their JSON, so several records of one situation count once."""
    return {json.dumps(s["geometry"], sort_keys=True): s["geometry"] for s in situations if s["closed"] and s.get("geometry")}


def _with_limits(route: dict, limits: list[dict] | None) -> dict:
    return nvdb_mod.apply_limits(route, limits) if limits else route


def _same_unit_s(est: dict, ref: dict) -> int:
    """Duration of `est` in the unit it can be compared to `ref` in: speed limits only count when both routes have them."""
    if est.get("speed_source") == ref.get("speed_source"):
        return est["estimated_duration_s"]
    return est["estimated_duration_s"] - est["base_duration_s"] + est["routing_duration_s"]


async def _find_detour(router, vv, origin, dest, on_route: list[dict], box: tuple, fc: dict, limits=None, **opts) -> dict:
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
        route = _with_limits(route, limits)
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


def _cells(geometry) -> set:
    return {(int(p[1] * 1000), int(p[0] * 500)) for p in geometry}


def overlap(a, b) -> float:
    """Share of a's vertices lying within ~100 m of b (both from the same road graph, so vertices coincide)."""
    cells = _cells(b)
    near = sum(any((x + dx, y + dy) in cells for dx in (-1, 0, 1) for dy in (-1, 0, 1)) for x, y in _cells(a))
    return near / max(len(_cells(a)), 1)


def distinct_point(routes: list[dict], i: int) -> tuple[float, float] | None:
    """(lat, lon) on routes[i] farthest from all the others: a via point there steers the engine onto that road."""
    thin = lambda g: g[:: max(len(g) // 300, 1)]  # noqa: E731 - keeps the pairwise scan small
    others = [(p[1], p[0]) for j, r in enumerate(routes) if j != i for p in thin(r["geometry"])]
    if not others:
        return None
    # lon degrees are ~0.4x as long as lat degrees at Norwegian latitudes
    far = lambda p: min((p[1] - y) ** 2 + ((p[0] - x) * 0.4) ** 2 for y, x in others)  # noqa: E731
    best = max(thin(routes[i]["geometry"]), key=far)
    return best[1], best[0]


async def _alternatives(router, vv, origin, dest, route, estimate, box, fc, preference, limits=None) -> dict:
    """Other roads between the same points, each checked against the active situations like the normal route."""
    if not getattr(router, "supports_alternatives", False):
        return {"status": "unsupported", "routes": []}
    try:
        found = await router.alternatives(origin, dest, preference)
    except Exception as err:  # noqa: BLE001 - e.g. route longer than 100 km
        return {"status": "none", "reason": str(err)[:200], "routes": []}

    def same(a: dict) -> bool:  # the engine's best route repeats the normal one
        return (
            abs(a["duration_s"] - route["duration_s"]) < 0.005 * route["duration_s"]
            and abs(a["distance_m"] - route["distance_m"]) < 0.005 * route["distance_m"]
        )

    found = [a for a in found if not same(a) and overlap(a["geometry"], route["geometry"]) < 0.85]
    try:
        wide = box
        for a in found:
            wide = _union(wide, _box(a["geometry"]))
        if wide != box:
            fc = await vv.situations_box(wide)
        routes = []
        for a in found:
            on = routing.situations_on_route(fc, a["geometry"])
            a = _with_limits(a, limits)
            est = routing.estimate(a, on)
            routes.append(
                {
                    "estimate": est,
                    "situations": on,
                    "duration_s": est["estimated_duration_s"],
                    "distance_km": est["distance_km"],
                    # negative: faster than the normal route; both timed by speed limits, or both by the routing engine
                    "extra_s": _same_unit_s(est, estimate) - _same_unit_s(estimate, est),
                    "blocked": est["blocked"],
                    "route": a,
                }
            )
    except Exception as err:  # noqa: BLE001
        return {"status": "error", "reason": f"could not check the alternatives for closures: {err}"[:200], "routes": []}
    return {"status": "ok" if routes else "none", "routes": routes}


def _better(estimate: dict, alts: dict) -> dict | None:
    """The quickest open alternative, when the normal route is blocked or it saves at least MIN_SAVING_S."""
    open_ = [a for a in alts["routes"] if not a["blocked"]]
    best = min(open_, key=lambda a: a["duration_s"], default=None)
    if best and (estimate["blocked"] or best["extra_s"] <= -MIN_SAVING_S):
        return best
    return None


async def plan_trip(
    router,
    vv,
    met,
    origin,
    dest,
    depart: datetime | None = None,
    samples: int = 5,
    via=(),
    preference: str | None = None,
    nvdb=None,
    road=None,
) -> dict:
    """origin/dest/via are (lat, lon); via points are stops the route must pass (a way to choose between roads).
    Raises on routing failure; a failing weather or situation source degrades that part only."""
    depart = depart or datetime.now(UTC)
    opts: dict = {}
    if via or road:  # a pinned road is just one more via point, placed last
        opts["via"] = (*via, *([road] if road else []))
    if preference:
        opts["preference"] = preference
    route = await router.route(origin, dest, **opts)
    errors = {}
    box, fc = _box(route["geometry"]), {"features": []}
    limits = None
    if nvdb:  # real speed limits instead of OpenStreetMap's; a failure keeps the routing engine's time
        try:
            limits = await nvdb.speed_limits(_pad(box))
            route = _with_limits(route, limits)
        except Exception as err:  # noqa: BLE001
            errors["speed_limits"] = f"{type(err).__name__}: {err}"
    try:
        fc = await vv.situations_box(box)
        on_route = routing.situations_on_route(fc, route["geometry"])
    except Exception as err:  # noqa: BLE001
        on_route, errors["situations"] = [], f"{type(err).__name__}: {err}"

    estimate = routing.estimate(route, on_route)
    detour = await _find_detour(router, vv, origin, dest, on_route, box, fc, limits, **opts) if estimate["blocked"] else None
    alts = (
        await _alternatives(router, vv, origin, dest, route, estimate, box, fc, preference, limits)
        if not via
        else {"status": "unsupported", "reason": "not available with a pass-through place", "routes": []}
    )
    better = _better(estimate, alts)
    if detour and detour["status"] == "found":
        d = detour["estimate"]
        recommended = {
            "via": "detour" if not d["blocked"] else None,
            "duration_s": d["estimated_duration_s"],
            "distance_km": d["distance_km"],
            "extra_s": _same_unit_s(d, estimate) - _same_unit_s(estimate, d),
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

    if recommended["via"] is None and better:  # no usable detour, but another open road exists
        recommended = {k: better[k] for k in ("duration_s", "distance_km", "extra_s")} | {"via": "alternative"}
    # weather follows the route we recommend (the detour or alternative when there is one)
    path = {"detour": detour and detour.get("route"), "alternative": better and better["route"]}.get(recommended["via"], route)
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
        "alternatives": alts,
        "better_alternative": better,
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

    def pub(a):
        return {k: v for k, v in a.items() if k != "route"} | {"situations": strip(a["situations"])}

    out["alternatives"] = {**result["alternatives"], "routes": [pub(a) for a in result["alternatives"]["routes"]]}
    out["better_alternative"] = pub(result["better_alternative"]) if result["better_alternative"] else None
    if result.get("detour"):
        d = {k: v for k, v in result["detour"].items() if k != "route"}
        if "situations" in d:
            d["situations"] = strip(d["situations"])
        out["detour"] = d
    return out
