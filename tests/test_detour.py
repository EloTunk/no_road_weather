import json

import pytest
from fakes import FakeResponse, FakeSession
from loader import FIXTURES
from test_routes import ClosureOnRoute, _entry, _load

from custom_components.no_road_weather.api import avoid as avoid_mod
from custom_components.no_road_weather.api import mapimage, trip
from custom_components.no_road_weather.api.routing import OrsClient, OsrmClient
from custom_components.no_road_weather.const import DOMAIN

ROUTE = json.loads((FIXTURES / "ors.route.synthetic.json").read_text())


def _area(ring):  # signed shoelace
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:], strict=False)) / 2


def test_avoid_boxes_are_closed_ccw_and_cover_the_line():
    line = {"type": "LineString", "coordinates": [[19.0, 69.6], [19.01, 69.6], [19.02, 69.61]]}
    mp = avoid_mod.avoid_multipolygon([line])
    assert mp["type"] == "MultiPolygon" and len(mp["coordinates"]) == 2
    for (ring,) in mp["coordinates"]:
        assert ring[0] == ring[-1] and len(ring) == 5 and _area(ring) > 0
    xs = [p[0] for (r,) in mp["coordinates"] for p in r]
    assert min(xs) < 19.0 and max(xs) > 19.02


def test_avoid_point_and_decimation():
    assert len(avoid_mod.avoid_multipolygon([{"type": "Point", "coordinates": [19, 69]}])["coordinates"]) == 1
    long = {"type": "LineString", "coordinates": [[19 + i / 1000, 69] for i in range(500)]}
    assert len(avoid_mod.avoid_multipolygon([long], max_segments=40)["coordinates"]) <= 41


async def test_osrm_rejects_avoid_and_ors_sends_it():
    with pytest.raises(NotImplementedError):
        await OsrmClient(FakeSession(), "ua").route((69.6, 18.9), (69.7, 19.2), avoid={"type": "MultiPolygon", "coordinates": []})
    s = FakeSession()
    c = OrsClient(s, "ua", "k")
    mp = {"type": "MultiPolygon", "coordinates": []}
    await c.route((69.6, 18.9), (69.7, 19.2), avoid=mp)
    await c.route((69.6, 18.9), (69.7, 19.2))
    assert s.bodies[0]["options"] == {"avoid_polygons": mp} and "options" not in s.bodies[1]
    assert len(s.bodies) == 2  # cache key differs with and without avoid


class DetourSession(ClosureOnRoute):
    """ORS answers a shifted, longer route when avoid polygons are in the request."""

    def post(self, url, json=None, headers=None):
        self.bodies.append(json)
        self.calls.append((url, {}, dict(headers or {})))
        js = __import__("json").loads((FIXTURES / "ors.route.synthetic.json").read_text())
        if json.get("options"):
            f = js["features"][0]
            f["geometry"]["coordinates"] = [[x, y + 0.02] for x, y in f["geometry"]["coordinates"]]
            f["properties"]["summary"]["duration"] += 600
        return FakeResponse(__import__("json").dumps(js).encode())


async def test_detour_found(hass):
    await _load(hass, _entry(), DetourSession())
    b = hass.states.get("binary_sensor.commute_route_blocked")
    a = b.attributes
    assert b.state == "on" and a["detour_status"] == "found" and a["detour_extra_min"] >= 9 and a["route_name"]
    rec = hass.states.get("sensor.commute_recommended_travel_time")
    assert float(rec.state) > float(hass.states.get("sensor.commute_travel_time_estimate").state) - 1
    assert rec.attributes["detour_status"] == "found"


async def test_no_detour_when_not_blocked(hass):
    await _load(hass, _entry())
    assert hass.states.get("binary_sensor.commute_route_blocked").attributes["detour_status"] == "not_needed"
    assert hass.states.get("sensor.commute_recommended_travel_time").state == hass.states.get("sensor.commute_travel_time_estimate").state


async def test_detour_unsupported_with_osrm(hass):
    await _load(hass, _entry(data={"provider": "osrm"}), type("S", (ClosureOnRoute,), {})())
    b = hass.states.get("binary_sensor.commute_route_blocked")
    assert b.state == "on" and b.attributes["detour_status"] == "unsupported" and "detour_reason" in b.attributes
    assert hass.states.get("sensor.commute_recommended_travel_time").state == "unknown"


async def test_route_map_image(hass):
    await _load(hass, _entry(), DetourSession())
    from homeassistant.helpers import entity_registry as er

    ent = er.async_get(hass).async_get("image.commute_route_map")
    assert ent is not None
    img = hass.data["image"].get_entity("image.commute_route_map") if hasattr(hass.data.get("image"), "get_entity") else None
    if img is not None:
        assert (await img.async_image())[:8] == b"\x89PNG\r\n\x1a\n"


async def test_service_result_has_detour_without_geometry(hass):
    await _load(hass, _entry(), DetourSession())
    out = await hass.services.async_call(
        DOMAIN,
        "estimate_trip",
        {"origin": {"latitude": 69.6492, "longitude": 18.9553}, "destination": {"latitude": 69.6804, "longitude": 19.2273}},
        blocking=True,
        return_response=True,
    )
    assert out["recommended"]["via"] in ("detour", None) and "route" not in out
    assert "geometry" not in json.dumps(out["situations"]) and "route" not in out["detour"]


async def test_plan_trip_gives_up_after_repeated_closures():
    class Router:
        supports_avoid = True

        async def route(self, o, d, avoid=None):
            return {"geometry": [[19.0, 69.6], [19.1, 69.6]], "duration_s": 600, "distance_m": 5000}

    calls = []

    class VV:
        async def situations_box(self, box):
            calls.append(box)
            return {"features": []}

    r = await trip._find_detour(Router(), VV(), (69.6, 19.0), (69.6, 19.1), [], (0, 0, 1, 1), {})
    assert r["status"] == "none" and "geometry" in r["reason"]


def test_public_result_strips_geometry():
    g = {"type": "Point", "coordinates": [1, 2]}
    detour = {"status": "found", "route": {}, "situations": [{"geometry": g}]}
    res = {"situations": [{"d": 1, "geometry": g}], "route": {"geometry": []}, "detour": detour}
    out = trip.public_result(res)
    assert "route" not in out and "geometry" not in json.dumps(out) and out["detour"]["status"] == "found"


def test_map_renders_png():
    res = {
        "route": {"geometry": [[19.0, 69.6], [19.1, 69.62]], "duration_s": 600, "distance_m": 5000},
        "situations": [{"closed": True, "description": "Stengt", "geometry": {"type": "Point", "coordinates": [19.05, 69.61]}}],
        "detour": {"status": "found", "route": {"geometry": [[19.0, 69.6], [19.05, 69.64], [19.1, 69.62]]}},
        "estimate": {"estimated_duration_s": 600, "distance_km": 5, "blocked": True},
        "recommended": {"via": "detour", "duration_s": 900, "distance_km": 7, "extra_s": 300},
    }
    png = mapimage.render_trip_map(res, "Test", ("A", "B"))
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 2000


def test_blueprint_is_valid():
    from homeassistant.components.blueprint import models
    from homeassistant.components.blueprint.schemas import BLUEPRINT_SCHEMA
    from homeassistant.util.yaml import load_yaml_dict
    from loader import ROOT

    data = load_yaml_dict(ROOT / "blueprints/automation/no_road_weather/route_blocked_notify.yaml")
    models.Blueprint(data, schema=BLUEPRINT_SCHEMA)
