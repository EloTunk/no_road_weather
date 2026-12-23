"""Fake aiohttp session serving recorded fixtures; lets the real clients run offline (tests and `devserver --offline`)."""

import json
from email.utils import formatdate
from pathlib import Path

import aiohttp
from loader import FIXTURES
from multidict import CIMultiDict, CIMultiDictProxy
from yarl import URL

_URL = URL("https://fake.test/")
_REQ_INFO = aiohttp.RequestInfo(_URL, "GET", CIMultiDictProxy(CIMultiDict()), _URL)

ROUTES = {  # (url substring, WFS layer or None) -> fixture file
    "locationforecast": "met.locationforecast.body",
    "nowcast": "met.nowcast.body",
    "metalerts": "met.metalerts.body",
    "SituationSimple_v2": "wfs.SituationSimple_v2.tromso.json",
    "CctvSimple_v2": "wfs.CctvSimple_v2.tromso.json",
    "WeatherSimple_v2": "wfs.WeatherSimple_v2.tromso.json",
    "TravelTimeSimple_v2": "wfs.TravelTimeSimple_v2.tromso.json",
    "vv_road_prognosis_V2": "wfs.vv_road_prognosis_V2.tromso.json",
    "ws.geonorge.no": "geonorge.adresser.tromso.json",  # trimmed real recording
    "nvdbapiles": "nvdb.speedlimits.tromso.json",
    "route/v1/driving": "osrm.route.body",
    "v2/directions": "ors.route.synthetic.json",  # hand-written from the documented format, NOT a recording
}


class FakeResponse:
    def __init__(self, body: bytes, status=200, headers=None):
        self._b, self.status, self.headers = body, status, headers or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def raise_for_status(self):
        if self.status >= 400:
            raise aiohttp.ClientResponseError(_REQ_INFO, (), status=self.status, message="fake")  # same type real aiohttp raises

    async def read(self):
        return self._b

    async def json(self, content_type=None):
        return json.loads(self._b)


class FakeSession:
    def __init__(self):
        self.calls: list[tuple[str, dict, dict]] = []
        self.bodies: list[dict] = []  # JSON bodies of POST requests

    def post(self, url, json=None, headers=None):
        self.bodies.append(json)
        return self.get(url, params={}, headers=headers)

    def get(self, url, params=None, headers=None):
        params = params or {}
        self.calls.append((url, dict(params), dict(headers or {})))
        if "api.windy.com" in url:
            return FakeResponse(Path(FIXTURES / "windy.nearby.synthetic.json").read_bytes())
        if ".test/" in url and (".jpg" in url or "token=" in url):  # image hosts used by synthetic fixtures and tests
            return FakeResponse(b"\xff\xd8\xff\xe0fake-jpeg")
        if "cache.kartverket.no" in url:
            from io import BytesIO

            from PIL import Image

            out = BytesIO()
            Image.new("RGB", (256, 256), (200, 205, 200)).save(out, "PNG")
            return FakeResponse(out.getvalue())
        if "kamera.atlas" in url:
            return FakeResponse(b"\xff\xd8\xff\xe0fake-jpeg")
        key = f"{url} {params.get('typeNames', '')}"
        for k, fixture in ROUTES.items():
            if k in key:
                return FakeResponse(
                    Path(FIXTURES / fixture).read_bytes(),
                    headers={"Expires": formatdate(usegmt=True, timeval=__import__("time").time() + 600)},
                )
        return FakeResponse(b"{}", status=404)
