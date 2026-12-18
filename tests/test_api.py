import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import loader  # noqa: E402
from fakes import FakeSession  # noqa: E402

loader.load()
from datetime import UTC

from nrw_api import geo, met, vegvesen  # noqa: E402

LAT, LON = 69.6492, 18.9553
F = loader.FIXTURES


def load(name):
    return json.loads((F / name).read_text())


class Geo(unittest.TestCase):
    def test_trunc_not_round(self):
        self.assertEqual(geo.trunc4(18.95559), 18.9555)
        self.assertEqual(geo.trunc4(-18.95559), -18.9555)

    def test_bbox_lon_lat_order(self):
        x0, y0, x1, y1 = geo.bbox(LAT, LON, 10)
        self.assertLess(x0, LON)
        self.assertGreater(x1, LON)
        self.assertLess(y0, LAT)
        self.assertGreater(y1, LAT)
        self.assertGreater(x1 - x0, y1 - y0)  # lon span wider at 70N

    def test_distance(self):
        self.assertAlmostEqual(geo.distance_km(LAT, LON, {"type": "Point", "coordinates": [LON, LAT]}), 0, places=3)
        self.assertIsNone(geo.distance_km(LAT, LON, None))


class Met(unittest.IsolatedAsyncioTestCase):
    async def test_client_rules(self):
        s = FakeSession()
        c = met.MetClient(s, "test-agent github.com/x/y")
        await c.forecast(LAT, 18.95559, 10.4)
        url, params, headers = s.calls[0]
        self.assertEqual(params["lon"], "18.9555")  # truncated to 4 decimals
        self.assertEqual(params["altitude"], "10")
        self.assertIn("github.com", headers["User-Agent"])
        await c.forecast(LAT, 18.95559, 10.4)
        self.assertEqual(len(s.calls), 1)  # served from cache before Expires

    def test_parse_forecast(self):
        rows = met.parse_forecast(load("met.locationforecast.body"))
        self.assertGreater(len(rows), 24)
        self.assertIsNotNone(rows[0]["temperature"])
        self.assertIsNotNone(rows[0]["symbol"])

    def test_parse_nowcast(self):
        n = met.parse_nowcast(load("met.nowcast.body"))
        self.assertEqual(n["radar_coverage"], "ok")
        self.assertIsNotNone(n["temperature"])
        self.assertGreaterEqual(n["precipitation_next_2h_mm"], 0)

    def test_parse_alerts_empty(self):
        self.assertEqual(met.parse_alerts(load("met.metalerts.body")), [])


class Vegvesen(unittest.IsolatedAsyncioTestCase):
    async def test_client_query(self):
        s = FakeSession()
        await vegvesen.VegvesenClient(s, "ua").situations(LAT, LON, 10)
        _, p, _ = s.calls[0]
        self.assertEqual(p["typeNames"], "datex_3_1:SituationSimple_v2")
        self.assertTrue(p["bbox"].endswith(",EPSG:4326"))
        lon0, lat0, *_ = map(float, p["bbox"].split(",")[:4])
        self.assertLess(lon0, 20)
        self.assertGreater(lat0, 60)  # lon,lat order

    def test_situations_only_active_and_closures_first(self):
        fc = load("wfs.SituationSimple_v2.nord.json")
        out = vegvesen.parse_situations(fc, LAT, LON)
        self.assertEqual(len(out), sum(str(f["properties"]["ACTIVE"]) == "1" for f in fc["features"]))
        flags = [s["closed"] for s in out]
        self.assertEqual(flags, sorted(flags, reverse=True))
        d = next(s for s in out if s["description"] and "stengt" in s["description"])
        self.assertIn("stengt", d["description"])  # verbatim Norwegian

    def test_cameras_and_weather_sorted(self):
        cams = vegvesen.parse_cameras(load("wfs.CctvSimple_v2.tromso.json"), LAT, LON)
        self.assertTrue(cams[0]["image_url"].startswith("https://"))
        self.assertEqual([c["distance_km"] for c in cams], sorted(c["distance_km"] for c in cams))
        st = vegvesen.parse_weather(load("wfs.WeatherSimple_v2.tromso.json"), LAT, LON)
        self.assertEqual(len(st), 2)

    def test_prognosis(self):
        pr = vegvesen.parse_prognosis(load("wfs.vv_road_prognosis_V2.tromso.json"))
        self.assertGreater(len(pr), 1)
        self.assertEqual([p["time"] for p in pr], sorted(p["time"] for p in pr))


class Attribution(unittest.TestCase):
    def test_credit_strings(self):
        c = loader.const()
        self.assertEqual(c.ATTRIBUTION_VEGVESEN, "Data fra Statens vegvesen")
        self.assertNotIn("@", c.USER_AGENT)  # no personal email


if __name__ == "__main__":
    unittest.main()


class Routing(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from nrw_api import routing

        self.r = routing
        self.fc = load("wfs.SituationSimple_v2.nord.json")
        # the recorded fixture has no *active* closure, so activate one in a copy
        self.closed = next(f for f in self.fc["features"] if vegvesen.summarize_situation(f)["closed"] and f.get("geometry"))
        self.closed["properties"]["ACTIVE"] = 1
        lon, lat = next(geo._points(self.closed["geometry"]["coordinates"]))
        self.pt = (lat, lon)
        self.route_through = [[lon - 0.02, lat], [lon, lat], [lon + 0.02, lat]]
        self.route_far = [[lon + 3, lat + 3], [lon + 3.1, lat + 3]]

    async def test_ors_client(self):
        s = FakeSession()
        c = self.r.OrsClient(s, "ua", "secret-key")
        a = await c.route((69.6492, 18.9553), (69.6804, 19.2273))
        self.assertGreater(a["duration_s"], 0)
        self.assertGreater(len(a["geometry"]), 1)
        await c.route((69.6492, 18.9553), (69.6804, 19.2273))
        self.assertEqual(len(s.calls), 1)  # TTL cache protects the free quota
        self.assertTrue(s.calls[0][0].endswith("/v2/directions/driving-car/geojson"))
        self.assertEqual(s.calls[0][2]["Authorization"], "secret-key")
        with self.assertRaises(ValueError):
            self.r.OrsClient(s, "ua", "")
        with self.assertRaises(ValueError):
            self.r.parse_ors({"features": []})

    def test_parse_route_fixture(self):
        r = self.r.parse_route(load("osrm.route.body"))
        self.assertGreater(r["duration_s"], 0)
        self.assertGreater(len(r["geometry"]), 1)
        with self.assertRaises(ValueError):
            self.r.parse_route({"code": "NoRoute"})

    def test_closure_on_route_is_flagged(self):
        on = self.r.situations_on_route(self.fc, self.route_through)
        self.assertTrue(any(s["closed"] for s in on))
        est = self.r.estimate({"duration_s": 600, "distance_m": 5000}, on)
        self.assertTrue(est["blocked"])
        self.assertIn("estimate", est["note"])

    def test_far_route_is_clear(self):
        self.assertEqual(self.r.situations_on_route(self.fc, self.route_far), [])
        est = self.r.estimate({"duration_s": 600, "distance_m": 5000}, [])
        self.assertEqual((est["blocked"], est["estimated_duration_s"]), (False, 600))

    def test_delay_allowances_added(self):
        on = [{"closed": False, "types": ["temporaryTrafficLights", "roadworks"], "description": ""}]
        est = self.r.estimate({"duration_s": 600, "distance_m": 1000}, on)
        self.assertEqual(est["estimated_delay_s"], 120)

    def test_sample_points_and_forecast_at(self):
        from datetime import datetime

        route = self.r.parse_route(load("osrm.route.body"))
        d0 = datetime(2026, 12, 18, 20, 0, tzinfo=UTC)
        pts = self.r.sample_points(route, d0, 3)
        self.assertEqual(len(pts), 3)
        self.assertEqual(pts[0]["eta"], d0)
        self.assertGreater(pts[-1]["eta"], d0)
        rows = met.parse_forecast(load("met.locationforecast.body"))
        self.assertIn("temperature", self.r.forecast_at(rows, pts[-1]["eta"]))

    async def test_client_builds_lon_lat_url(self):
        s = FakeSession()
        await self.r.OsrmClient(s, "ua", "https://example.test/").route((69.6492, 18.9553), (69.6804, 19.2273))
        self.assertIn("/route/v1/driving/18.95530,69.64920;19.22730,69.68040", s.calls[0][0])


class Conditions(unittest.TestCase):
    def test_symbol_mapping(self):
        c = met.condition_from_symbol
        self.assertEqual(c("clearsky_day"), "sunny")
        self.assertEqual(c("clearsky_night"), "clear-night")
        self.assertEqual(c("partlycloudy_day"), "partlycloudy")
        self.assertEqual(c("lightrainshowers_day"), "rainy")
        self.assertEqual(c("heavyrain"), "pouring")
        self.assertEqual(c("lightsleet"), "snowy-rainy")
        self.assertEqual(c("snow"), "snowy")
        self.assertEqual(c("rainandthunder"), "lightning-rainy")
        self.assertEqual(c("fog"), "fog")
        self.assertIsNone(c(None))

    def test_daily_aggregate(self):

        rows = met.parse_forecast(load("met.locationforecast.body"))
        days = met.aggregate_daily(rows, UTC)
        self.assertGreaterEqual(len(days), 3)
        self.assertTrue(all(d["templow"] <= d["temperature"] for d in days))
