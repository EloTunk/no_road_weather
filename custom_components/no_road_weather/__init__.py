"""Norway Road & Weather. The `api` subpackage must stay free of homeassistant imports (dev server and tests load it directly)."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import LocationSelector, LocationSelectorConfig

from .api.met import MetClient
from .api.nvdb import NvdbClient
from .api.routing import DEMO_BASE, OrsClient, OsrmClient
from .api.trip import plan_trip, public_result
from .api.vegvesen import VegvesenClient
from .api.windy import WindyClient
from .const import (
    ATTRIBUTION_MET,
    ATTRIBUTION_VEGVESEN,
    CONF_ORS_KEY,
    CONF_OSRM_URL,
    CONF_PROVIDER,
    CONF_WINDY_KEY,
    DOMAIN,
    PROVIDER_ORS,
    PROVIDER_OSRM,
    SUBENTRY_PLACE,
    SUBENTRY_ROUTE,
    USER_AGENT,
)
from .coordinator import MetCoordinator, RouteCoordinator, VegvesenCoordinator, WindyCoordinator
from .preview import PreviewView

_LOGGER = logging.getLogger(__name__)
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.WEATHER, Platform.SENSOR, Platform.BINARY_SENSOR, Platform.CAMERA, Platform.IMAGE]


@dataclass
class Place:
    subentry: ConfigSubentry
    forecast: MetCoordinator
    nowcast: MetCoordinator
    alerts: MetCoordinator
    situations: VegvesenCoordinator
    roadweather: VegvesenCoordinator
    cameras: VegvesenCoordinator
    windy: WindyCoordinator | None = None


@dataclass
class RuntimeData:
    met: MetClient
    vegvesen: VegvesenClient
    nvdb: NvdbClient | None = None
    router: object = None
    routes: dict[str, RouteCoordinator] = field(default_factory=dict)
    session: object = None
    places: dict[str, Place] = field(default_factory=dict)


type NoRoadWeatherConfigEntry = ConfigEntry[RuntimeData]


def _router(session, data):
    if data.get(CONF_PROVIDER) == PROVIDER_ORS and data.get(CONF_ORS_KEY):
        return OrsClient(session, USER_AGENT, data[CONF_ORS_KEY])
    if data.get(CONF_PROVIDER) == PROVIDER_OSRM:
        return OsrmClient(session, USER_AGENT, data.get(CONF_OSRM_URL) or DEMO_BASE)
    return None  # not configured: saved routes stay disabled


_LOC = LocationSelector(LocationSelectorConfig(radius=False))
SERVICE_SCHEMA = vol.Schema({vol.Required("origin"): _LOC, vol.Required("destination"): _LOC})


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    if getattr(hass, "http", None):
        hass.http.register_view(PreviewView(hass))

    async def estimate_trip(call: ServiceCall) -> dict:
        entries = [e for e in hass.config_entries.async_entries(DOMAIN) if e.state.value == "loaded"]
        if not entries or entries[0].runtime_data.router is None:
            raise ServiceValidationError("Norway Road & Weather is not set up with a routing provider")
        rd = entries[0].runtime_data
        pt = lambda v: (float(v["latitude"]), float(v["longitude"]))  # noqa: E731
        try:
            out = await plan_trip(rd.router, rd.vegvesen, rd.met, pt(call.data["origin"]), pt(call.data["destination"]), nvdb=rd.nvdb)
        except Exception as err:  # noqa: BLE001
            raise ServiceValidationError(f"Could not estimate trip: {err}") from err
        return public_result(out) | {"attribution": [ATTRIBUTION_VEGVESEN, ATTRIBUTION_MET]}

    hass.services.async_register(DOMAIN, "estimate_trip", estimate_trip, SERVICE_SCHEMA, supports_response=SupportsResponse.ONLY)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: NoRoadWeatherConfigEntry) -> bool:
    session = async_get_clientsession(hass)
    client, vv = MetClient(session, USER_AGENT), VegvesenClient(session, USER_AGENT)
    data = entry.runtime_data = RuntimeData(
        met=client, vegvesen=vv, nvdb=NvdbClient(session, USER_AGENT), session=session, router=_router(session, entry.data)
    )
    for sub in entry.subentries.values():
        if sub.subentry_type != SUBENTRY_PLACE:
            continue
        place = Place(
            sub,
            MetCoordinator(hass, entry, sub, client, "forecast"),
            MetCoordinator(hass, entry, sub, client, "nowcast"),
            MetCoordinator(hass, entry, sub, client, "alerts"),
            VegvesenCoordinator(hass, entry, sub, vv, "situations"),
            VegvesenCoordinator(hass, entry, sub, vv, "roadweather"),
            VegvesenCoordinator(hass, entry, sub, vv, "cameras"),
        )
        if entry.data.get(CONF_WINDY_KEY):
            place.windy = WindyCoordinator(hass, entry, sub, WindyClient(session, USER_AGENT, entry.data[CONF_WINDY_KEY]))
        # async_refresh (not first_refresh): one failing source leaves its entities unavailable instead of failing the entry
        await asyncio.gather(
            *(
                c.async_refresh()
                for c in (place.forecast, place.nowcast, place.alerts, place.situations, place.roadweather, place.cameras, place.windy)
                if c is not None
            )
        )
        data.places[sub.subentry_id] = place
    for sub in entry.subentries.values():
        if sub.subentry_type != SUBENTRY_ROUTE:
            continue
        if data.router is None:
            _LOGGER.warning("Route %s skipped: no routing provider configured", sub.title)
            continue
        rc = RouteCoordinator(hass, entry, sub, data.router, vv, client, data.nvdb)
        await rc.async_refresh()
        data.routes[sub.subentry_id] = rc
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload_on_change))
    return True


async def _reload_on_change(hass: HomeAssistant, entry: NoRoadWeatherConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)  # places added/edited/removed as subentries


async def async_unload_entry(hass: HomeAssistant, entry: NoRoadWeatherConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
