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


async def test_route_map_image_with_kartverket_tiles(hass):
    from unittest.mock import patch

    from homeassistant.helpers import entity_registry as er

    session = await _load(hass, _entry(), DetourSession())
    assert er.async_get(hass).async_get("image.commute_route_map") is not None
    img = next(e for e in hass.data["image"].entities if e.entity_id == "image.commute_route_map")
    with patch("custom_components.no_road_weather.image.async_get_clientsession", return_value=session):
        png = await img.async_image()
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    urls = [c[0] for c in session.calls if "cache.kartverket.no" in c[0]]
    assert urls and all(u.endswith(".png") and "/webmercator/" in u for u in urls) and len(urls) <= 24
    assert all(c[2].get("User-Agent") for c in session.calls if "cache.kartverket.no" in c[0])


def test_tiles_view_and_order():
    from custom_components.no_road_weather.api import tiles

    # Tromso at zoom 12 is column 2263, row 928; WMTS REST wants zoom/row/column
    x, y = tiles.world(18.96, 69.65, 12)
    assert (int(x // 256), int(y // 256)) == (2263, 928)
    assert tiles.URL.format(z=12, x=2263, y=928).endswith("/12/928/2263.png")
    res = {
        "route": {"geometry": [[18.95, 69.64], [19.05, 69.68]]},
        "detour": None,
        "situations": [],
    }
    z, coords = mapimage.trip_tiles(res)
    assert 8 <= z <= tiles.MAX_ZOOM and 2 <= len(coords) <= 24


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

        async def route(self, o, d, avoid=None, **kw):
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
    alt = {"situations": [{"geometry": g}], "route": {"geometry": []}}
    res = {
        "situations": [{"d": 1, "geometry": g}],
        "route": {"geometry": []},
        "detour": detour,
        "alternatives": {"status": "ok", "routes": [alt]},
        "better_alternative": alt,
    }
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


async def test_ors_via_and_preference_in_request():
    s = FakeSession()
    c = OrsClient(s, "ua", "k")
    await c.route((69.6, 18.9), (69.7, 19.2), via=[(69.65, 19.0)], preference="shortest")
    await c.route((69.6, 18.9), (69.7, 19.2))  # different request, must not hit the cache
    b = s.bodies[0]
    assert b["coordinates"][1] == [19.0, 69.65] and len(b["radiuses"]) == 3 and b["preference"] == "shortest"
    assert len(s.bodies) == 2 and "preference" not in s.bodies[1]


async def test_saved_route_uses_via_place(hass):
    from homeassistant.config_entries import ConfigSubentryData
    from test_routes import HOME

    from custom_components.no_road_weather.const import SUBENTRY_PLACE, SUBENTRY_ROUTE

    via = ConfigSubentryData(
        subentry_type=SUBENTRY_PLACE, title="Bridge", unique_id=None, data=HOME | {"latitude": 69.66, "longitude": 19.05}, subentry_id="via"
    )
    route = ConfigSubentryData(
        subentry_type=SUBENTRY_ROUTE,
        title="Scenic",
        unique_id=None,
        data={
            "origin_place": "home",
            "origin_entity": None,
            "destination": "work",
            "person": None,
            "via_place": "via",
            "preference": "shortest",
        },
        subentry_id="scenic",
    )
    s = await _load(hass, _entry(routes=False, extra=[via, route]))
    body = next(b for b in s.bodies if len(b["coordinates"]) == 3)
    assert body["coordinates"][1] == [19.05, 69.66] and body["preference"] == "shortest"
    assert hass.states.get("sensor.scenic_travel_time_estimate").state != "unavailable"


class AltSession(FakeSession):
    """ORS answers an alternatives request with the normal route plus a 10-minute-faster second road."""

    def post(self, url, json=None, headers=None):
        self.bodies.append(json)
        self.calls.append((url, {}, dict(headers or {})))
        js = __import__("json").loads((FIXTURES / "ors.route.synthetic.json").read_text())
        main = js["features"][0]
        if json.get("alternative_routes"):
            import copy

            alt = copy.deepcopy(main)
            alt["geometry"]["coordinates"] = [[x, y + 0.01] for x, y in main["geometry"]["coordinates"]]
            alt["properties"]["summary"]["duration"] -= 600
            alt["properties"]["summary"]["distance"] += 800
            js["features"] = [main, alt]  # first entry equals the normal route and must be dropped
        return FakeResponse(__import__("json").dumps(js).encode())


async def test_better_alternative_is_reported(hass):
    s = await _load(hass, _entry(), AltSession())
    b = hass.states.get("binary_sensor.commute_better_route_available")
    assert b.state == "on" and b.attributes["reason"] == "faster" and b.attributes["saving_min"] == 10
    rec = hass.states.get("sensor.commute_recommended_travel_time")
    assert len(rec.attributes["alternatives"]) == 1 and rec.attributes["alternatives"][0]["extra_min"] == -10
    assert sum(1 for x in s.bodies if x.get("alternative_routes")) == 1


async def test_no_better_route_when_alternatives_are_not_faster(hass):
    await _load(hass, _entry())  # the plain fake returns only the normal route
    b = hass.states.get("binary_sensor.commute_better_route_available")
    assert b.state == "off" and b.attributes["alternatives_status"] == "none"


async def test_alternative_recommended_when_blocked_and_no_detour(hass):
    class S(ClosureOnRoute, AltSession):
        pass

    # detours fail (no geometry for the avoid request is irrelevant here): both requests answered, the alternative is open
    await _load(hass, _entry(data={"provider": "ors", "ors_api_key": "k"}), S())
    assert hass.states.get("binary_sensor.commute_route_blocked").state == "on"
    assert hass.states.get("binary_sensor.commute_better_route_available").state == "on"


async def test_no_alternatives_with_via_or_osrm(hass):
    await _load(hass, _entry(data={"provider": "osrm"}))
    b = hass.states.get("binary_sensor.commute_better_route_available")
    assert b.state == "off" and b.attributes["alternatives_status"] == "unsupported"


def test_map_with_alternative_and_blueprint_files():
    res = {
        "route": {"geometry": [[19.0, 69.6], [19.1, 69.62]], "duration_s": 600, "distance_m": 5000},
        "situations": [],
        "detour": None,
        "alternatives": {"routes": [{"route": {"geometry": [[19.0, 69.6], [19.05, 69.58], [19.1, 69.62]]}}]},
        "estimate": {"situation_count": 0},
        "better_alternative": {"extra_s": -420},
        "recommended": {"via": "original", "duration_s": 600, "distance_km": 5, "extra_s": 0},
    }
    assert "saves 7 min" in mapimage.trip_subtitle(res)
    assert mapimage.render_trip_map(res, "T", ("A", "B"))[:4] == b"\x89PNG"


def test_better_route_blueprint_is_valid():
    from homeassistant.components.blueprint import models
    from homeassistant.components.blueprint.schemas import BLUEPRINT_SCHEMA
    from homeassistant.util.yaml import load_yaml_dict
    from loader import ROOT

    data = load_yaml_dict(ROOT / "blueprints/automation/no_road_weather/better_route_notify.yaml")
    models.Blueprint(data, schema=BLUEPRINT_SCHEMA)


def test_distinct_point_and_overlap():
    a = {"geometry": [[19.0 + i / 100, 69.6] for i in range(20)]}
    b = {"geometry": [[19.0 + i / 100, 69.6 + (0.02 if 5 <= i <= 14 else 0)] for i in range(20)]}
    assert trip.overlap(a["geometry"], a["geometry"]) == 1 and trip.overlap(b["geometry"], a["geometry"]) < 0.6
    lat, lon = trip.distinct_point([a, b], 1)
    assert lat == pytest.approx(69.62) and 19.05 <= lon <= 19.14  # on b's detour, not on the shared stretch
    assert trip.distinct_point([a], 0) is None


async def test_choose_road_in_route_flow_and_it_becomes_a_via_point(hass):
    from homeassistant.data_entry_flow import FlowResultType

    from custom_components.no_road_weather.const import SUBENTRY_ROUTE

    entry = _entry(routes=False)
    await _load(hass, entry, AltSession())
    r = await hass.config_entries.subentries.async_init((entry.entry_id, SUBENTRY_ROUTE), context={"source": "user"})
    r = await hass.config_entries.subentries.async_configure(
        r["flow_id"], {"name": "Pinned", "origin_place": "home", "destination": "work", "preference": "fastest"}
    )
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "road"
    r = await hass.config_entries.subentries.async_configure(r["flow_id"], {"road": "1"})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    sub = next(x for x in entry.subentries.values() if x.subentry_type == SUBENTRY_ROUTE)
    assert 69 < sub.data["road_point"]["latitude"] < 70


async def test_pinned_road_is_sent_as_via_point():
    s = FakeSession()
    c = OrsClient(s, "ua", "k")
    await c.route((69.6, 18.9), (69.7, 19.2), via=((69.65, 19.0),))
    assert s.bodies[0]["coordinates"][1] == [19.0, 69.65] and len(s.bodies[0]["coordinates"]) == 3


async def test_street_near_reads_the_street_name():
    from custom_components.no_road_weather.api import geocode

    class R:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def raise_for_status(self):
            pass

        async def json(self, content_type=None):
            return {"adresser": [{"adressenavn": "Killengreens gate"}]}

    class S:
        def get(self, url, params=None, headers=None):
            assert url.endswith("/punktsok") and params["lat"] == "69.65000"
            return R()

    assert await geocode.street_near(S(), "ua", 69.65, 18.96) == "Killengreens gate"


async def test_roads_map_and_preview_image(hass):
    from custom_components.no_road_weather import preview

    a = {"geometry": [[19.0 + i / 100, 69.6] for i in range(20)]}
    b = {"geometry": [[19.0 + i / 100, 69.6 + (0.02 if 5 <= i <= 14 else 0)] for i in range(20)]}
    png = mapimage.render_roads_map([a, b], [trip.distinct_point([a, b], 0) or None, trip.distinct_point([a, b], 1)])
    assert png[:4] == b"\x89PNG"
    urls = [preview.store(hass, png) for _ in range(7)]
    assert len(hass.data[preview.DATA]) == 5 and urls[-1].startswith("/api/no_road_weather/preview/")
