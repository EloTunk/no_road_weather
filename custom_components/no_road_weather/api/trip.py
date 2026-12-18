"""One trip estimate: route + situations on the route + weather along it. Shared by dev server, route entities and the service."""

import asyncio
from datetime import UTC, datetime

from . import met as met_mod
from . import routing

PAD_DEG = 0.01


async def plan_trip(router, vv, met, origin, dest, depart: datetime | None = None, samples: int = 5) -> dict:
    """origin/dest are (lat, lon). Raises on routing failure; a failing weather or situation source degrades that part only."""
    depart = depart or datetime.now(UTC)
    route = await router.route(origin, dest)
    lons, lats = [p[0] for p in route["geometry"]], [p[1] for p in route["geometry"]]
    box = (min(lons) - PAD_DEG, min(lats) - PAD_DEG, max(lons) + PAD_DEG, max(lats) + PAD_DEG)
    errors = {}
    try:
        on_route = routing.situations_on_route(await vv.situations_box(box), route["geometry"])
    except Exception as err:  # noqa: BLE001
        on_route, errors["situations"] = [], f"{type(err).__name__}: {err}"

    points = routing.sample_points(route, depart, samples)
    results = await asyncio.gather(*(met.forecast(p["lat"], p["lon"]) for p in points), return_exceptions=True)
    weather = []
    for p, res in zip(points, results, strict=True):
        row = None if isinstance(res, Exception) else routing.forecast_at(met_mod.parse_forecast(res), p["eta"])
        weather.append({"lat": round(p["lat"], 4), "lon": round(p["lon"], 4), "eta": p["eta"].isoformat(), "forecast": row})
    if any(isinstance(r, Exception) for r in results):
        errors["weather"] = "forecast unavailable for some points"
    return {
        "estimate": routing.estimate(route, on_route),
        "situations": on_route,
        "weather_along_route": weather,
        "errors": errors,
    }
