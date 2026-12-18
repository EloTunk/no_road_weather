"""Webcams from Statens vegvesen: the nearest few within the place's radius."""

from __future__ import annotations

import asyncio

from homeassistant.components.camera import Camera
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import NoRoadWeatherConfigEntry
from .const import ATTRIBUTION_VEGVESEN, MAX_CAMERAS, USER_AGENT
from .entity import PlaceEntity

MAX_IMAGE_BYTES = 3_000_000


async def async_setup_entry(hass, entry: NoRoadWeatherConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    for sub_id, p in entry.runtime_data.places.items():
        cams = (p.cameras.data or {}).get("items", [])
        # shortcut: set of cameras is fixed at setup; a reload picks up changes, upgrade to dynamic add if cameras move often
        async_add_entities(
            [WebCam(p.cameras, p.subentry, c, entry.runtime_data.session) for c in cams[:MAX_CAMERAS] if c["image_url"]],
            config_subentry_id=sub_id,
        )


class WebCam(PlaceEntity, Camera):
    _attr_attribution = ATTRIBUTION_VEGVESEN

    def __init__(self, coordinator, subentry, cam: dict, session) -> None:
        PlaceEntity.__init__(self, coordinator, subentry, f"cam_{cam['id']}")
        Camera.__init__(self)
        self._cam_id, self._session, self._url = cam["id"], session, cam["image_url"]
        self._attr_name = f"{cam['name']} mot {cam['direction']}" if cam.get("direction") else cam["name"]
        self._attr_extra_state_attributes = {"road": cam["road"], "distance_km": round(cam["distance_km"], 1)}

    async def async_camera_image(self, width: int | None = None, height: int | None = None) -> bytes | None:
        try:
            async with asyncio.timeout(10), self._session.get(self._url, headers={"User-Agent": USER_AGENT}) as r:
                r.raise_for_status()
                data = await r.read()
        except (TimeoutError, OSError, RuntimeError):
            return None
        return data if 0 < len(data) <= MAX_IMAGE_BYTES else None
