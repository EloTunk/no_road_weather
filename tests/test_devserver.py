import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent))
from aiohttp.test_utils import make_mocked_request  # noqa: E402

from tools.devserver import __main__ as dev  # noqa: E402


class DevServer(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = dev.make_app(offline=True)
        self.app.freeze()
        await self.app.startup()

    async def asyncTearDown(self):
        await self.app.cleanup()

    async def test_all_panels_offline(self):
        req = make_mocked_request("GET", "/api/all?lat=69.6492&lon=18.9553", app=self.app)
        data = json.loads((await dev.collect(req)).text)
        for panel in ("forecast", "nowcast", "alerts", "situations", "cameras", "weather", "prognosis"):
            self.assertNotIn("error", data[panel] if isinstance(data[panel], dict) else {}, panel)
        self.assertIn("Data fra Statens vegvesen", data["attribution"])
        self.assertEqual(len(data["forecast"]), 24)

    async def test_bad_input_is_400(self):
        req = make_mocked_request("GET", "/api/all?lat=x&lon=1", app=self.app)
        self.assertEqual((await dev.collect(req)).status, 400)

    def test_page_has_form(self):
        self.assertIn("id=f", dev.PAGE)


class DevServerRoute(DevServer):
    async def test_route_offline(self):
        req = make_mocked_request("GET", "/api/route?from=69.6492,18.9553&to=69.6804,19.2273", app=self.app)
        data = json.loads((await dev.route(req)).text)
        self.assertNotIn("error", data)
        self.assertGreater(data["estimate"]["base_duration_s"], 0)
        self.assertEqual(len(data["weather_along_route"]), 5)

    async def test_route_bad_input(self):
        req = make_mocked_request("GET", "/api/route?from=a&to=b", app=self.app)
        self.assertEqual((await dev.route(req)).status, 400)


class DevServerRouteOrs(DevServerRoute):
    async def asyncSetUp(self):
        import argparse

        self.app = dev.make_app(offline=True, args=argparse.Namespace(provider="ors", osrm=""))
        self.app.freeze()
        await self.app.startup()


if __name__ == "__main__":
    unittest.main()
