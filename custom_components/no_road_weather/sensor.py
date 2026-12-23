"""Sensors: Nowcast precipitation (MET), road messages and road weather (Statens vegvesen)."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfLength, UnitOfTemperature, UnitOfTime
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import NoRoadWeatherConfigEntry
from .api import met as met_api
from .const import ATTRIBUTION_MET, ATTRIBUTION_VEGVESEN, MAX_LIST_ATTR
from .entity import PlaceEntity


async def async_setup_entry(hass, entry: NoRoadWeatherConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    for sub_id, p in entry.runtime_data.places.items():
        async_add_entities(
            [
                NowcastSensor(p.nowcast, p.subentry, "precipitation_rate", "Precipitation rate", "precipitation_rate", "mm/h"),
                NowcastSensor(
                    p.nowcast, p.subentry, "precipitation_next_2h", "Precipitation next 2 hours", "precipitation_next_2h_mm", "mm"
                ),
                RoadMessages(p.situations, p.subentry),
                StationTemperature(p.roadweather, p.subentry, "road_temperature", "Road surface temperature"),
                StationTemperature(p.roadweather, p.subentry, "air_temperature", "Road station air temperature"),
                RoadConditionForecast(p.roadweather, p.subentry),
            ],
            config_subentry_id=sub_id,
        )
    for sub_id, rc in entry.runtime_data.routes.items():
        sub = entry.subentries[sub_id]
        async_add_entities(
            [
                RouteValue(
                    rc, sub, "duration", "Travel time estimate", "estimated_duration_s", 60, UnitOfTime.MINUTES, SensorDeviceClass.DURATION
                ),
                RouteValue(rc, sub, "delay", "Estimated delay", "estimated_delay_s", 60, UnitOfTime.MINUTES, SensorDeviceClass.DURATION),
                RouteValue(rc, sub, "distance", "Distance", "distance_km", 1, UnitOfLength.KILOMETERS, SensorDeviceClass.DISTANCE),
                RecommendedTravelTime(rc, sub),
                DestinationWeather(rc, sub),
            ],
            config_subentry_id=sub_id,
        )


class NowcastSensor(PlaceEntity, SensorEntity):
    _attr_attribution = ATTRIBUTION_MET
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, subentry, key: str, name: str, field: str, unit: str) -> None:
        super().__init__(coordinator, subentry, key)
        self._attr_name, self._field, self._attr_native_unit_of_measurement = name, field, unit
        if unit == "mm":
            self._attr_device_class = SensorDeviceClass.PRECIPITATION
        self._attr_suggested_display_precision = 1

    @property
    def native_value(self):
        return self.coordinator.data.get(self._field)

    @property
    def extra_state_attributes(self):
        return {"radar_coverage": self.coordinator.data.get("radar_coverage")}


class RoadMessages(PlaceEntity, SensorEntity):
    """Active traffic messages within the place's radius. Texts are Norwegian and shown verbatim."""

    _attr_attribution = ATTRIBUTION_VEGVESEN
    _attr_name = "Road messages"
    _attr_icon = "mdi:road-variant"
    _attr_native_unit_of_measurement = "messages"

    def __init__(self, coordinator, subentry) -> None:
        super().__init__(coordinator, subentry, "road_messages")

    @property
    def native_value(self) -> int:
        return len(self.coordinator.data["items"])

    @property
    def extra_state_attributes(self):
        items = self.coordinator.data["items"]
        keep = ("description", "location", "road", "severity", "types", "closed", "detour", "start", "end", "distance_km")
        return {
            "closures": sum(i["closed"] for i in items),
            "messages": [{k: i[k] for k in keep} | {"distance_km": round(i["distance_km"], 1)} for i in items[:MAX_LIST_ATTR]],
        }


class StationTemperature(PlaceEntity, SensorEntity):
    """Nearest road weather station that reports this value (many stations report only some fields)."""

    _attr_attribution = ATTRIBUTION_VEGVESEN
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, subentry, field: str, name: str) -> None:
        super().__init__(coordinator, subentry, field)
        self._field, self._attr_name = field, name

    def _station(self):
        return next((s for s in self.coordinator.data["stations"] if s.get(self._field) is not None), None)

    @property
    def native_value(self):
        s = self._station()
        return s[self._field] if s else None

    @property
    def extra_state_attributes(self):
        s = self._station()
        return {"station": s["location"], "road": s["road"], "measured": s["time"], "distance_km": round(s["distance_km"], 1)} if s else {}


class RoadConditionForecast(PlaceEntity, SensorEntity):
    """Vegvær forecast for the road at the place: state is the condition now, attributes give the next hours."""

    _attr_attribution = ATTRIBUTION_VEGVESEN
    _attr_name = "Road condition forecast"
    _attr_icon = "mdi:road"

    def __init__(self, coordinator, subentry) -> None:
        super().__init__(coordinator, subentry, "road_condition_forecast")

    def _current(self) -> dict | None:
        rows = self.coordinator.data["prognosis"]
        now = datetime.now().astimezone()
        past = [r for r in rows if datetime.fromisoformat(r["time"]) <= now]
        return past[-1] if past else (rows[0] if rows else None)

    @property
    def native_value(self):
        r = self._current()
        return r["road_condition"] if r else None

    @property
    def extra_state_attributes(self):
        r = self._current()
        rows = self.coordinator.data["prognosis"]
        return {**{k: r[k] for k in ("slip_risk", "road_temperature", "snow_cm")}, "next_hours": rows[:12]} if r else {}


ROUTE_ATTRIBUTION = f"{ATTRIBUTION_VEGVESEN} / {ATTRIBUTION_MET}"


class RouteValue(PlaceEntity, SensorEntity):
    """Numbers from the trip estimate. The estimate is base route time plus allowances for situations on the route, not live traffic."""

    _attr_attribution = ROUTE_ATTRIBUTION
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator, subentry, key, name, field, divisor, unit, device_class) -> None:
        super().__init__(coordinator, subentry, key)
        self._attr_name, self._field, self._div = name, field, divisor
        self._attr_native_unit_of_measurement, self._attr_device_class = unit, device_class
        if key == "distance":
            self._attr_suggested_display_precision = 1

    @property
    def native_value(self):
        v = self.coordinator.data["estimate"][self._field]
        return v / self._div if self._div != 1 else v

    @property
    def extra_state_attributes(self):
        d = self.coordinator.data
        if self._field != "estimated_duration_s":
            return {}
        return {
            "note": d["estimate"]["note"],
            "situations_on_route": d["estimate"]["situation_count"],
            "messages": [{k: i[k] for k in ("road", "severity", "closed", "description")} for i in d["situations"][:MAX_LIST_ATTR]],
            "errors": d["errors"],
        }


class DestinationWeather(PlaceEntity, SensorEntity):
    """Forecast at the destination for the expected arrival time; attributes hold the weather at points along the route."""

    _attr_attribution = ATTRIBUTION_MET
    _attr_name = "Weather at arrival"
    _attr_icon = "mdi:weather-partly-rainy"

    def __init__(self, coordinator, subentry) -> None:
        super().__init__(coordinator, subentry, "arrival_weather")

    def _last(self):
        pts = self.coordinator.data["weather_along_route"]
        return pts[-1] if pts else None

    @property
    def native_value(self):
        last = self._last()
        return met_api.condition_from_symbol(last["forecast"]["symbol"]) if last and last["forecast"] else None

    @property
    def extra_state_attributes(self):
        last = self._last()
        f = last["forecast"] if last else None
        along = [
            {
                "eta": p["eta"],
                "temperature": p["forecast"]["temperature"],
                "precipitation": p["forecast"]["precipitation"],
                "wind_speed": p["forecast"]["wind_speed"],
            }
            for p in self.coordinator.data["weather_along_route"]
            if p["forecast"]
        ]
        return (
            {"eta": last["eta"], "temperature": f["temperature"], "precipitation": f["precipitation"], "wind_speed": f["wind_speed"]}
            if f
            else {}
        ) | {"along_route": along}


class RecommendedTravelTime(PlaceEntity, SensorEntity):
    """Travel time of the route to take: the normal route, or the detour when a closure blocks it. Unknown when blocked without a detour."""

    _attr_attribution = ROUTE_ATTRIBUTION
    _attr_name = "Recommended travel time"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator, subentry) -> None:
        super().__init__(coordinator, subentry, "recommended_duration")

    @property
    def native_value(self):
        rec = self.coordinator.data["recommended"]
        return rec["duration_s"] / 60 if rec.get("via") else None

    @property
    def extra_state_attributes(self):
        rec, detour = self.coordinator.data["recommended"], self.coordinator.data["detour"]
        out = {"route": rec.get("via") or "none", "distance_km": rec.get("distance_km")}
        if rec.get("via") == "detour":
            out["extra_minutes"] = round(rec["extra_s"] / 60)
        alts = self.coordinator.data["alternatives"]
        out["alternatives"] = [
            {
                "duration_min": round(a["duration_s"] / 60),
                "extra_min": round(a["extra_s"] / 60),  # negative: faster than the normal route
                "distance_km": a["distance_km"],
                "blocked": a["blocked"],
                "situations": len(a["situations"]),
            }
            for a in alts["routes"]
        ]
        if rec.get("via") == "alternative":
            out["extra_minutes"] = round(rec["extra_s"] / 60)
        if detour:
            out["detour_status"] = detour["status"]
            out["reason"] = detour.get("reason") or rec.get("reason")
        return out
