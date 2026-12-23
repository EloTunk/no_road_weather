"""Route map image per saved route (drawn with Pillow, optionally over Kartverket tiles)."""

from __future__ import annotations

from homeassistant.components.image import ImageEntity
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import NoRoadWeatherConfigEntry
from .api import tiles
from .api.mapimage import render_trip_map, trip_tiles
from .const import ATTRIBUTION_MET, ATTRIBUTION_VEGVESEN, CONF_BASEMAP, USER_AGENT
from .entity import PlaceEntity


async def async_setup_entry(hass, entry: NoRoadWeatherConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    for sub_id, rc in entry.runtime_data.routes.items():
        async_add_entities([RouteMap(hass, rc, entry.subentries[sub_id])], config_subentry_id=sub_id)


class RouteMap(PlaceEntity, ImageEntity):
    _attr_name = "Route map"
    _attr_content_type = "image/png"
    _attr_attribution = f"{ATTRIBUTION_VEGVESEN} / {ATTRIBUTION_MET} / Kartverket"

    def __init__(self, hass, coordinator, subentry) -> None:
        PlaceEntity.__init__(self, coordinator, subentry, "route_map")
        ImageEntity.__init__(self, hass)
        self._title, self._png, self._basemap = subentry.title, None, subentry.data.get(CONF_BASEMAP, True)
        self._attr_image_last_updated = dt_util.utcnow()

    def _handle_coordinator_update(self) -> None:
        self._attr_image_last_updated = dt_util.utcnow()
        self._png = None  # redraw on next request
        super()._handle_coordinator_update()

    async def async_image(self) -> bytes | None:
        if not self.coordinator.last_update_success or not self.coordinator.data:
            return None
        if self._png is None:
            data, base, zoom = self.coordinator.data, None, None
            if self._basemap:
                zoom, coords = trip_tiles(data)
                base = await tiles.fetch(async_get_clientsession(self.hass), USER_AGENT, zoom, coords) or None
            self._png = await self.hass.async_add_executor_job(render_trip_map, data, self._title, data["names"], base, zoom)
        return self._png
