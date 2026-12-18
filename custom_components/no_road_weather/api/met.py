"""MET Norway client + parsers. Follows api.met.no ToS: identifying UA, 4-decimal coords, Expires/If-Modified-Since, gzip."""

import time
from email.utils import parsedate_to_datetime

from .geo import trunc4

BASE = "https://api.met.no/weatherapi"


class MetClient:
    def __init__(self, session, user_agent: str, base: str = BASE):
        self._s, self._ua, self._base = session, user_agent, base
        self._cache: dict[tuple, dict] = {}

    async def _get(self, path: str, params: dict):
        key = (path, tuple(sorted(params.items())))
        c, now = self._cache.get(key), time.time()
        if c and now < c["expires"]:  # never repeat a request before Expires
            return c["data"]
        headers = {"User-Agent": self._ua, "Accept-Encoding": "gzip"}
        if c and c["lm"]:
            headers["If-Modified-Since"] = c["lm"]
        async with self._s.get(f"{self._base}/{path}", params=params, headers=headers) as r:
            if r.status == 304 and c:
                c["expires"] = _expires(r, now)
                return c["data"]
            r.raise_for_status()
            data = await r.json(content_type=None)
            self._cache[key] = {"data": data, "expires": _expires(r, now), "lm": r.headers.get("Last-Modified")}
            return data

    @staticmethod
    def _pt(lat, lon, alt=None):
        p = {"lat": f"{trunc4(lat):.4f}", "lon": f"{trunc4(lon):.4f}"}
        if alt is not None:
            p["altitude"] = str(round(alt))
        return p

    async def forecast(self, lat, lon, alt=None):
        return await self._get("locationforecast/2.0/complete", self._pt(lat, lon, alt))

    async def nowcast(self, lat, lon, alt=None):
        return await self._get("nowcast/2.0/complete", self._pt(lat, lon, alt))

    async def alerts(self, lat, lon):
        return await self._get("metalerts/2.0/current.json", self._pt(lat, lon))


def _expires(r, now: float) -> float:
    try:
        return parsedate_to_datetime(r.headers["Expires"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return now + 300


def parse_forecast(js: dict) -> list[dict]:
    out = []
    for t in js["properties"]["timeseries"]:
        d = t["data"]
        i = d["instant"]["details"]
        nxt = d.get("next_1_hours") or d.get("next_6_hours") or {}
        out.append(
            {
                "time": t["time"],
                "temperature": i.get("air_temperature"),
                "humidity": i.get("relative_humidity"),
                "pressure": i.get("air_pressure_at_sea_level"),
                "wind_speed": i.get("wind_speed"),
                "wind_bearing": i.get("wind_from_direction"),
                "wind_gust": i.get("wind_speed_of_gust"),
                "cloud_coverage": i.get("cloud_area_fraction"),
                "hours": 1 if d.get("next_1_hours") else 6,  # forecast steps widen from 1 h to 6 h after ~2.5 days
                "symbol": nxt.get("summary", {}).get("symbol_code"),
                "precipitation": nxt.get("details", {}).get("precipitation_amount"),
            }
        )
    return out


def parse_nowcast(js: dict) -> dict:
    ts = js["properties"]["timeseries"]
    now = ts[0]["data"]["instant"]["details"]
    rates = [t["data"]["instant"]["details"].get("precipitation_rate") or 0.0 for t in ts]
    step_h = 5 / 60  # nowcast steps are 5 minutes
    return {
        "radar_coverage": js["properties"]["meta"].get("radar_coverage"),
        "time": ts[0]["time"],
        "temperature": now.get("air_temperature"),
        "wind_speed": now.get("wind_speed"),
        "wind_gust": now.get("wind_speed_of_gust"),
        "humidity": now.get("relative_humidity"),
        "precipitation_rate": now.get("precipitation_rate"),
        "precipitation_next_2h_mm": round(sum(r * step_h for r in rates), 2),
        "max_rate_next_2h": max(rates, default=0.0),
    }


def parse_alerts(js: dict) -> list[dict]:
    # shortcut: MetAlerts GeoJSON is marked beta and today's fixture is empty; keep properties as published.
    return [dict(f.get("properties", {})) for f in js.get("features", [])]


_CONDITIONS = [  # first match wins: (substring of MET symbol code, Home Assistant condition)
    ("thunder", "lightning-rainy"),
    ("heavyrain", "pouring"),
    ("sleet", "snowy-rainy"),
    ("snow", "snowy"),
    ("rain", "rainy"),
    ("fog", "fog"),
    ("partlycloudy", "partlycloudy"),
    ("cloudy", "cloudy"),
]


def condition_from_symbol(symbol: str | None) -> str | None:
    """MET symbol_code (e.g. 'lightrainshowers_day') -> HA weather condition."""
    if not symbol:
        return None
    night = symbol.endswith("_night")
    base = symbol.rsplit("_", 1)[0] if symbol.endswith(("_day", "_night", "_polartwilight")) else symbol
    if base in ("clearsky", "fair"):
        return "clear-night" if night else "sunny"
    return next((c for k, c in _CONDITIONS if k in base), None)


def aggregate_daily(rows: list[dict], tz) -> list[dict]:
    """One entry per local day: high/low, summed precipitation (1 h steps only), symbol nearest midday."""
    from datetime import datetime

    days: dict = {}
    for r in rows:
        t = datetime.fromisoformat(r["time"].replace("Z", "+00:00")).astimezone(tz)
        days.setdefault(t.date(), []).append((t, r))
    out = []
    for items in days.values():
        temps = [r["temperature"] for _, r in items if r["temperature"] is not None]
        if not temps:
            continue
        noon = min(items, key=lambda x: abs(x[0].hour - 12))[1]
        out.append(
            {
                "time": items[0][0].replace(hour=0, minute=0, second=0, microsecond=0).isoformat(),
                "temperature": max(temps),
                "templow": min(temps),
                "symbol": noon["symbol"],
                "precipitation": round(sum(r["precipitation"] or 0 for _, r in items), 1),
                "wind_speed": max((r["wind_speed"] or 0 for _, r in items), default=None),
                "partial": len(items) < 4,  # first/last day may be a fragment
            }
        )
    return out
