"""Weather entity: current values from Nowcast (when available), conditions and forecasts from Locationforecast."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.weather import Forecast, WeatherEntity, WeatherEntityFeature
from homeassistant.const import UnitOfPrecipitationDepth, UnitOfPressure, UnitOfSpeed, UnitOfTemperature
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import NoRoadWeatherConfigEntry
from .api import met
from .const import ATTRIBUTION_MET
from .entity import PlaceEntity


async def async_setup_entry(hass, entry: NoRoadWeatherConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    for sub_id, place in entry.runtime_data.places.items():
        async_add_entities([PlaceWeather(place.forecast, place.nowcast, place.subentry)], config_subentry_id=sub_id)


class PlaceWeather(PlaceEntity, WeatherEntity):
    _attr_name = None
    _attr_attribution = ATTRIBUTION_MET
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_native_pressure_unit = UnitOfPressure.HPA
    _attr_native_wind_speed_unit = UnitOfSpeed.METERS_PER_SECOND
    _attr_native_precipitation_unit = UnitOfPrecipitationDepth.MILLIMETERS
    _attr_supported_features = WeatherEntityFeature.FORECAST_HOURLY | WeatherEntityFeature.FORECAST_DAILY

    def __init__(self, forecast, nowcast, subentry) -> None:
        super().__init__(forecast, subentry, "weather")
        self._nowcast = nowcast

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._nowcast.async_add_listener(self.async_write_ha_state))

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success

    @property
    def _first(self) -> dict[str, Any]:
        return self.coordinator.data["rows"][0]

    @property
    def _now(self) -> dict[str, Any]:
        return (self._nowcast.data or {}) if self._nowcast.last_update_success else {}

    def _current(self, now_key: str, fc_key: str):
        v = self._now.get(now_key)
        return v if v is not None else self._first.get(fc_key)

    @property
    def condition(self) -> str | None:
        return met.condition_from_symbol(self._first["symbol"])

    @property
    def native_temperature(self):
        return self._current("temperature", "temperature")

    @property
    def native_pressure(self):
        return self._first["pressure"]

    @property
    def humidity(self):
        return self._current("humidity", "humidity")

    @property
    def native_wind_speed(self):
        return self._current("wind_speed", "wind_speed")

    @property
    def native_wind_gust_speed(self):
        return self._current("wind_gust", "wind_gust")

    @property
    def wind_bearing(self):
        return self._first["wind_bearing"]

    @property
    def cloud_coverage(self):
        return self._first["cloud_coverage"]

    async def async_forecast_hourly(self) -> list[Forecast] | None:
        return [
            Forecast(
                datetime=r["time"],
                native_temperature=r["temperature"],
                condition=met.condition_from_symbol(r["symbol"]),
                native_precipitation=r["precipitation"],
                native_wind_speed=r["wind_speed"],
                wind_bearing=r["wind_bearing"],
                native_wind_gust_speed=r["wind_gust"],
                cloud_coverage=r["cloud_coverage"],
            )
            for r in self.coordinator.data["rows"]
            if r["hours"] == 1  # hourly list stops where MET switches to 6-hour steps
        ]

    async def async_forecast_daily(self) -> list[Forecast] | None:
        today = datetime.now(dt_util.get_default_time_zone()).date()
        return [
            Forecast(
                datetime=d["time"],
                native_temperature=d["temperature"],
                native_templow=d["templow"],
                condition=met.condition_from_symbol(d["symbol"]),
                native_precipitation=d["precipitation"],
                native_wind_speed=d["wind_speed"],
            )
            for d in met.aggregate_daily(self.coordinator.data["rows"], dt_util.get_default_time_zone())
            if datetime.fromisoformat(d["time"]).date() >= today
        ]
