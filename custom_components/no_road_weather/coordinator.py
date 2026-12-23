"""Per-place data coordinators. Intervals carry a random offset so requests never line up on the hour (MET ToS)."""

from __future__ import annotations

import logging
import random
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import slugify

from .api import met, trip, vegvesen, windy
from .const import (
    CONF_DEST_POINT,
    CONF_DESTINATION,
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_ORIGIN_ENTITY,
    CONF_ORIGIN_PLACE,
    CONF_ORIGIN_POINT,
    CONF_PREFERENCE,
    CONF_RADIUS_KM,
    CONF_ROAD_POINT,
    CONF_VIA_PLACE,
    DEFAULT_RADIUS_KM,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


def _jitter(minutes: int) -> timedelta:
    return timedelta(minutes=minutes, seconds=random.randint(0, 120))


class MetCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Forecast (every ~30 min) or nowcast (every ~5 min) for one place."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, subentry: ConfigSubentry, client: met.MetClient, kind: str) -> None:
        minutes = {"forecast": 30, "nowcast": 5, "alerts": 12}[kind]  # MetAlerts ToS: poll no more often than every 10 min
        super().__init__(hass, _LOGGER, config_entry=entry, name=f"{DOMAIN} {kind} {subentry.title}", update_interval=_jitter(minutes))
        self._client, self._kind = client, kind
        self._lat, self._lon = subentry.data[CONF_LATITUDE], subentry.data[CONF_LONGITUDE]

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            if self._kind == "forecast":
                return {"rows": met.parse_forecast(await self._client.forecast(self._lat, self._lon))}
            if self._kind == "alerts":
                return {"alerts": met.parse_alerts(await self._client.alerts(self._lat, self._lon))}
            return met.parse_nowcast(await self._client.nowcast(self._lat, self._lon))
        except Exception as err:  # noqa: BLE001 - any failure leaves entities unavailable, not the entry
            raise UpdateFailed(f"{self._kind} update failed: {err}") from err


class VegvesenCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Data fra Statens vegvesen for one place: situations, road weather + road-condition forecast, or webcams."""

    INTERVALS = {"situations": 5, "roadweather": 10, "cameras": 60}

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, subentry: ConfigSubentry, client: vegvesen.VegvesenClient, kind: str
    ) -> None:
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=f"{DOMAIN} {kind} {subentry.title}", update_interval=_jitter(self.INTERVALS[kind])
        )
        self._client, self._kind = client, kind
        self._lat, self._lon = subentry.data[CONF_LATITUDE], subentry.data[CONF_LONGITUDE]
        self._radius = subentry.data.get(CONF_RADIUS_KM, DEFAULT_RADIUS_KM)

    async def _async_update_data(self) -> dict[str, Any]:
        lat, lon, c = self._lat, self._lon, self._client
        try:
            if self._kind == "situations":
                return {"items": vegvesen.parse_situations(await c.situations(lat, lon, self._radius), lat, lon)}
            if self._kind == "cameras":
                return {"items": vegvesen.parse_cameras(await c.cameras(lat, lon, self._radius), lat, lon)}
            stations = vegvesen.parse_weather(await c.weather(lat, lon, max(self._radius, 30)), lat, lon)
            return {"stations": stations, "prognosis": vegvesen.parse_prognosis(await c.prognosis(lat, lon))}
        except Exception as err:  # noqa: BLE001
            raise UpdateFailed(f"{self._kind} update failed: {err}") from err


class RouteCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Trip estimate for a saved route: duration, delay allowance, closures on the route, weather along it."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, subentry: ConfigSubentry, router, vv, met_client, nvdb=None) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=f"{DOMAIN} route {subentry.title}", update_interval=_jitter(10))
        self._entry, self._sub, self._router, self._vv, self._met, self._nvdb = entry, subentry, router, vv, met_client, nvdb

    def _place(self, subentry_id: str) -> tuple[float, float]:
        sub = self._entry.subentries.get(subentry_id)
        if sub is None:
            raise UpdateFailed("a saved place used by this route no longer exists")
        return sub.data[CONF_LATITUDE], sub.data[CONF_LONGITUDE]

    def _origin(self) -> tuple[float, float]:
        d = self._sub.data
        if d.get(CONF_ORIGIN_POINT):
            return d[CONF_ORIGIN_POINT]["latitude"], d[CONF_ORIGIN_POINT]["longitude"]
        if d.get(CONF_ORIGIN_PLACE):
            return self._place(d[CONF_ORIGIN_PLACE])
        entity = d[CONF_ORIGIN_ENTITY]
        state = self.hass.states.get(entity)
        if state is None or state.state in ("unknown", "unavailable"):
            raise UpdateFailed(f"{entity} has no known position (state: {state.state if state else 'missing'})")
        lat, lon = state.attributes.get("latitude"), state.attributes.get("longitude")
        if lat is None or lon is None:
            # trackers without GPS (router-based) only report a zone name: use that zone's centre ("home" -> zone.home)
            zone = self.hass.states.get(f"zone.{slugify(state.state)}")
            if zone is None:
                raise UpdateFailed(f"{entity} reports '{state.state}' without coordinates and no such zone exists")
            lat, lon = zone.attributes.get("latitude"), zone.attributes.get("longitude")
        return float(lat), float(lon)

    def _dest(self) -> tuple[float, float]:
        d = self._sub.data
        if d.get(CONF_DEST_POINT):
            return d[CONF_DEST_POINT]["latitude"], d[CONF_DEST_POINT]["longitude"]
        return self._place(d[CONF_DESTINATION])

    def _names(self) -> tuple[str, str]:
        d = self._sub.data
        if d.get(CONF_ORIGIN_POINT):
            start = d[CONF_ORIGIN_POINT]["label"]
        elif d.get(CONF_ORIGIN_PLACE) and d[CONF_ORIGIN_PLACE] in self._entry.subentries:
            start = self._entry.subentries[d[CONF_ORIGIN_PLACE]].title
        else:
            state = self.hass.states.get(d.get(CONF_ORIGIN_ENTITY) or "")
            start = state.name if state else "Start"
        if d.get(CONF_DEST_POINT):
            return start, d[CONF_DEST_POINT]["label"]
        dest = self._entry.subentries.get(d[CONF_DESTINATION])
        return start, dest.title if dest else "Destination"

    async def _async_update_data(self) -> dict[str, Any]:
        origin, dest = self._origin(), self._dest()
        try:
            d = self._sub.data
            via = (self._place(d[CONF_VIA_PLACE]),) if d.get(CONF_VIA_PLACE) else ()
            rp = d.get(CONF_ROAD_POINT)
            result = await trip.plan_trip(
                self._router,
                self._vv,
                self._met,
                origin,
                dest,
                via=via,
                preference=d.get(CONF_PREFERENCE),
                nvdb=self._nvdb,
                road=(rp["latitude"], rp["longitude"]) if rp else None,
            )
            return result | {"names": self._names()}
        except Exception as err:  # noqa: BLE001
            raise UpdateFailed(f"route update failed: {err}") from err


class WindyCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Webcams near a place from Windy. Image URLs expire after ~10 minutes (free tier), so refresh every ~8."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, subentry: ConfigSubentry, client: windy.WindyClient) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=f"{DOMAIN} windy {subentry.title}", update_interval=_jitter(8))
        self._client = client
        self._lat, self._lon = subentry.data[CONF_LATITUDE], subentry.data[CONF_LONGITUDE]
        self._radius = subentry.data.get(CONF_RADIUS_KM, DEFAULT_RADIUS_KM)

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            return {"items": windy.parse_windy(await self._client.nearby(self._lat, self._lon, self._radius), self._lat, self._lon)}
        except Exception as err:  # noqa: BLE001
            raise UpdateFailed(f"windy update failed: {err}") from err
