"""Statens vegvesen OGC WFS client + parsers (Data fra Statens vegvesen). Text is passed through verbatim, never translated."""

from datetime import datetime

from .geo import bbox, distance_km

BASE = "https://ogckart-sn1.atlas.vegvesen.no"
CLOSED_TYPES = ("roadClosed", "closedPermanentlyForTheWinter")
SLIP_RANK = {"low": 0, "medium": 1, "high": 2}


class VegvesenClient:
    def __init__(self, session, user_agent: str, base: str = BASE):
        self._s, self._ua, self._base = session, user_agent, base

    async def _wfs(self, service: str, layer: str, box, count: int | None = None) -> dict:
        params = {
            "service": "WFS",
            "version": "2.0.0",
            "request": "GetFeature",
            "outputFormat": "application/json",
            "typeNames": f"{service}:{layer}",
            "bbox": ",".join(f"{v:.5f}" for v in box) + ",EPSG:4326",  # lon,lat order
        }
        if count:
            params["count"] = str(count)
        async with self._s.get(f"{self._base}/{service}/ows", params=params, headers={"User-Agent": self._ua}) as r:
            r.raise_for_status()
            return await r.json(content_type=None)

    async def situations_box(self, box):
        """Situations in a (lon_min, lat_min, lon_max, lat_max) box, e.g. around a route."""
        return await self._wfs("datex_3_1", "SituationSimple_v2", box)

    async def situations(self, lat, lon, radius_km=10):
        return await self._wfs("datex_3_1", "SituationSimple_v2", bbox(lat, lon, radius_km))

    async def cameras(self, lat, lon, radius_km=10):
        return await self._wfs("datex_3_1", "CctvSimple_v2", bbox(lat, lon, radius_km))

    async def weather(self, lat, lon, radius_km=30):
        return await self._wfs("datex_3_1", "WeatherSimple_v2", bbox(lat, lon, radius_km))

    async def travel_times(self, lat, lon, radius_km=30):
        return await self._wfs("datex_3_1", "TravelTimeSimple_v2", bbox(lat, lon, radius_km))

    async def prognosis(self, lat, lon):
        # ~300 m box: layer has millions of rows; we summarise rows in the box without reprojecting EPSG:25833 geometry.
        return await self._wfs("vegvar_1_0", "vv_road_prognosis_V2", bbox(lat, lon, 0.3), count=500)


def summarize_situation(f: dict) -> dict:
    p = f["properties"]
    kinds = f"{p.get('ROAD_OR_CARRIAGEWAY_OR_LANE_MANAGEMENT_TYPE') or ''},{p.get('SECONDARY_TYPES') or ''}"
    return {
        "id": p.get("SITUATION_ID"),
        "description": p.get("DESCRIPTION"),  # Norwegian, verbatim
        "location": p.get("LOCATION_DESCRIPTION"),
        "road": p.get("ROAD_NUMBER"),
        "severity": p.get("SEVERITY"),
        "types": [t for t in kinds.split(",") if t and t != "None"],
        "closed": any(t in kinds for t in CLOSED_TYPES),
        "detour": "followDiversionSigns" in kinds,
        "start": p.get("START_TIME"),
        "end": p.get("END_TIME"),
    }


def is_active(f: dict) -> bool:
    return str(f["properties"].get("ACTIVE")) == "1"  # others are scheduled or expired


def parse_situations(fc: dict, lat: float, lon: float) -> list[dict]:
    out = [{**summarize_situation(f), "distance_km": distance_km(lat, lon, f.get("geometry"))} for f in fc["features"] if is_active(f)]
    return sorted(out, key=lambda s: (not s["closed"], s["distance_km"] if s["distance_km"] is not None else 1e9))


def parse_cameras(fc: dict, lat: float, lon: float) -> list[dict]:
    out = [
        {
            "id": f["properties"]["CAMERA_ID"],
            "name": f["properties"].get("DESCRIPTION"),
            "direction": f["properties"].get("ORIENTATION_DESCRIPTION"),
            "road": f["properties"].get("ROAD_NUMBER"),
            "image_url": f["properties"].get("STILL_IMAGE_URL"),
            "available": f["properties"].get("STATUS_STILL_IMAGE_AVAILABILITY"),
            "updated": f["properties"].get("LAST_UPDATE_TIME"),
            "distance_km": distance_km(lat, lon, f.get("geometry")),
        }
        for f in fc["features"]
    ]
    return sorted(out, key=lambda c: c["distance_km"] if c["distance_km"] is not None else 1e9)


def parse_weather(fc: dict, lat: float, lon: float) -> list[dict]:
    keys = {
        "AIR_TEMPERATURE": "air_temperature",
        "ROAD_SURFACE_TEMPERATURE": "road_temperature",
        "WIND_SPEED": "wind_speed",
        "MAXIMUM_WIND_SPEED": "wind_max",
        "PRECIPITATION_INTENSITY": "precipitation_intensity",
        "RELATIVE_HUMIDITY": "humidity",
        "MINIMUM_VISIBILITY_DISTANCE": "visibility_m",
        "DEPTH_OF_SNOW": "snow_depth",
    }
    out = []
    for f in fc["features"]:
        p = f["properties"]
        d = {
            "id": p.get("RECORD_ID"),
            "location": p.get("LOCATION_DESCRIPTION"),
            "road": p.get("ROAD_NUMBER"),
            "time": p.get("MEASUREMENT_TIME"),
            "distance_km": distance_km(lat, lon, f.get("geometry")),
        }
        d.update({new: p.get(old) for old, new in keys.items()})
        out.append(d)
    return sorted(out, key=lambda s: s["distance_km"] if s["distance_km"] is not None else 1e9)


def parse_prognosis(fc: dict) -> list[dict]:
    """One summary per forecast hour: worst slip risk, most common condition, mean road temperature."""
    by: dict[str, list] = {}
    for f in fc["features"]:
        by.setdefault(f["properties"]["FORECAST_TIME"], []).append(f["properties"])
    out = []
    for t in sorted(by, key=datetime.fromisoformat):
        rows = by[t]
        temps = [r["ROAD_TEMPERATURE"] for r in rows if r.get("ROAD_TEMPERATURE") is not None]
        conds = [r["ROAD_CONDITION"] for r in rows if r.get("ROAD_CONDITION")]
        out.append(
            {
                "time": t,
                "road_condition": max(set(conds), key=conds.count) if conds else None,
                "slip_risk": max((r.get("SLIP_RISK") for r in rows), key=lambda s: SLIP_RANK.get(s, -1), default=None),
                "road_temperature": round(sum(temps) / len(temps), 1) if temps else None,
                "snow_cm": max((r.get("SNOW_AMOUNT") or 0 for r in rows), default=0),
            }
        )
    return out
