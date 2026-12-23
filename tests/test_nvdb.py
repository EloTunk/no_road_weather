import json

from fakes import FakeResponse, FakeSession
from loader import FIXTURES

from custom_components.no_road_weather.api import nvdb

LIMITS = nvdb.parse_limits(json.loads((FIXTURES / "nvdb.speedlimits.tromso.json").read_text()))


def test_wkt_is_lat_lon_and_ignores_z():
    assert nvdb.parse_wkt("LINESTRING Z (69.64 18.97 3.4, 69.65 18.98 3.5)") == [[(69.64, 18.97), (69.65, 18.98)]]
    assert len(nvdb.parse_wkt("MULTILINESTRING ((1 2, 3 4), (5 6, 7 8))")) == 2


def test_fixture_parses_limits():
    assert len(LIMITS) > 100 and {i["limit"] for i in LIMITS} <= {20, 30, 40, 50, 60, 70, 80, 90, 100, 110}


def _straight(lat=69.65, lon0=19.0, km=3.0):
    n = 30
    dlon = km / (111.32 * 0.3502)  # cos(69.65 deg)
    return [[lon0 + dlon * i / n, lat] for i in range(n + 1)]


def test_route_time_uses_limit_and_falls_back():
    geom = _straight()
    limit = [{"limit": 60, "lines": [[(69.65, 19.0), (69.65, 19.0 + 3.0 / (111.32 * 0.3502))]]}]
    route = {"geometry": geom, "duration_s": 600, "distance_m": 3000}
    t = nvdb.route_time(route, limit)
    assert t["coverage"] > 0.95
    assert abs(t["duration_s"] - 3000 / (60 / 3.6 * nvdb.REAL_SPEED_FACTOR)) < 15
    none = nvdb.route_time(route, [])
    assert none["coverage"] == 0 and abs(none["duration_s"] - 600) < 5  # engine's own speed


def test_apply_limits_needs_coverage():
    geom = _straight()
    route = {"geometry": geom, "duration_s": 600, "distance_m": 3000}
    assert nvdb.apply_limits(route, [])["speed_source"] == "routing"
    full = [{"limit": 90, "lines": [[(69.65, 19.0), (69.65, 19.2)]]}]
    r = nvdb.apply_limits(route, full)
    assert r["speed_source"] == "nvdb" and r["duration_s"] < 600 and r["engine_duration_s"] == 600


async def test_client_follows_paging_and_sends_identity():
    page = {"metadata": {"neste": {"href": "https://nvdbapiles.atlas.vegvesen.no/vegobjekter/105?start=x"}}, "objekter": []}

    class S(FakeSession):
        def get(self, url, params=None, headers=None):
            self.calls.append((url, dict(params or {}), dict(headers or {})))
            body = page if len(self.calls) == 1 else {"metadata": {}, "objekter": []}
            return FakeResponse(json.dumps(body).encode())

    s = S()
    await nvdb.NvdbClient(s, "ua test").speed_limits((19.0, 69.6, 19.1, 69.7))
    assert len(s.calls) == 2 and s.calls[0][1]["srid"] == "4326" and s.calls[0][2]["X-Client"] == "ua test"
    assert s.calls[1][1] == {}  # the next link carries its own parameters


async def test_integration_keeps_routing_time_when_limits_do_not_cover(hass):
    from test_routes import _entry, _load

    await _load(hass, _entry())
    est = hass.states.get("sensor.commute_travel_time_estimate")
    assert est.state != "unavailable"
