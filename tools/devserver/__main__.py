"""Dev web interface: exercise the API layer without Home Assistant.

  python3 -m tools.devserver [--offline] [--port 8123]

Live mode calls MET and Statens vegvesen; --offline serves recorded fixtures through the same client code.
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
import loader  # noqa: E402

loader.load()

from aiohttp import ClientSession, web  # noqa: E402
from nrw_api import mapimage, met, nvdb, routing, trip, vegvesen  # noqa: E402

CONST = loader.const()
STATE = web.AppKey("state", dict)
PAGE = (Path(__file__).parent / "index.html").read_text()


async def collect(request: web.Request) -> web.Response:
    try:
        lat, lon = float(request.query["lat"]), float(request.query["lon"])
        radius = float(request.query.get("radius", 10))
    except (KeyError, ValueError):
        return web.json_response({"error": "lat and lon are required numbers"}, status=400)
    st = request.app[STATE]
    m, v = st["met"], st["vv"]
    jobs = {
        "forecast": lambda: m.forecast(lat, lon),
        "nowcast": lambda: m.nowcast(lat, lon),
        "alerts": lambda: m.alerts(lat, lon),
        "situations": lambda: v.situations(lat, lon, radius),
        "cameras": lambda: v.cameras(lat, lon, radius),
        "weather": lambda: v.weather(lat, lon, max(radius, 30)),
        "prognosis": lambda: v.prognosis(lat, lon),
    }
    parsers = {
        "forecast": lambda r: met.parse_forecast(r)[:24],
        "nowcast": met.parse_nowcast,
        "alerts": met.parse_alerts,
        "situations": lambda r: vegvesen.parse_situations(r, lat, lon),
        "cameras": lambda r: vegvesen.parse_cameras(r, lat, lon),
        "weather": lambda r: vegvesen.parse_weather(r, lat, lon),
        "prognosis": vegvesen.parse_prognosis,
    }
    out = {"attribution": [CONST.ATTRIBUTION_VEGVESEN, CONST.ATTRIBUTION_MET]}
    for name, job in jobs.items():  # one failing source must not blank the page
        try:
            out[name] = parsers[name](await job())
        except Exception as e:  # noqa: BLE001
            out[name] = {"error": f"{type(e).__name__}: {e}"}
    return web.json_response(out)


async def index(_: web.Request) -> web.Response:
    return web.Response(text=PAGE, content_type="text/html")


async def route(request: web.Request) -> web.Response:
    try:
        o = tuple(float(x) for x in request.query["from"].split(","))
        d = tuple(float(x) for x in request.query["to"].split(","))
        assert len(o) == len(d) == 2
    except (KeyError, ValueError, AssertionError):
        return web.json_response({"error": "from and to must be 'lat,lon'"}, status=400)
    st = request.app[STATE]
    try:
        out = await trip.plan_trip(st["router"], st["vv"], st["met"], o, d, nvdb=st.get("nvdb"))
    except Exception as e:  # noqa: BLE001
        return web.json_response({"error": f"{type(e).__name__}: {e}"}, status=502)
    st["last_trip"] = out  # the map endpoint draws the most recent estimate
    out = trip.public_result(out)
    out["attribution"] = [CONST.ATTRIBUTION_VEGVESEN, CONST.ATTRIBUTION_MET]
    return web.json_response(out)


async def route_map(request: web.Request) -> web.Response:
    last = request.app[STATE].get("last_trip")
    if last is None:
        return web.json_response({"error": "estimate a route first"}, status=404)
    png = mapimage.render_trip_map(last, "Route", ("Start", "End"))
    return web.Response(body=png, content_type="image/png")


def make_app(offline: bool, args=None) -> web.Application:
    app = web.Application()
    state: dict = {}  # mutated at startup; the app itself is frozen by then
    app[STATE] = state
    if offline:
        from fakes import FakeSession

        session = FakeSession()
    else:
        session = None  # created in on_startup, needs a running loop

    async def startup(a):
        s = session or ClientSession()
        state["session"] = s
        state["met"], state["vv"] = met.MetClient(s, CONST.USER_AGENT), vegvesen.VegvesenClient(s, CONST.USER_AGENT)
        state["nvdb"] = nvdb.NvdbClient(s, CONST.USER_AGENT)
        if args and args.provider == "ors":
            state["router"] = routing.OrsClient(s, CONST.USER_AGENT, os.environ.get("ORS_API_KEY", "offline-test-key" if offline else ""))
        else:
            state["router"] = routing.OsrmClient(s, CONST.USER_AGENT, base=(args.osrm if args else routing.DEMO_BASE))

    async def cleanup(a):
        if not offline:
            await state["session"].close()

    app.on_startup.append(startup)
    app.on_cleanup.append(cleanup)
    app.router.add_get("/", index)
    app.router.add_get("/api/all", collect)
    app.router.add_get("/api/route", route)
    app.router.add_get("/api/route-map.png", route_map)
    return app


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--port", type=int, default=8123)
    ap.add_argument("--provider", choices=["osrm", "ors"], default="osrm", help="ors reads the key from env ORS_API_KEY")
    ap.add_argument("--osrm", default=routing.DEMO_BASE, help="OSRM-compatible base URL (demo server is for testing only)")
    a = ap.parse_args()
    web.run_app(make_app(a.offline, a), host="127.0.0.1", port=a.port)
