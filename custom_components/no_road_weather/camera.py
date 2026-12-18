"""Webcams: Statens vegvesen and Windy (nearest few per place) and cameras you add yourself (still image or live stream)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

import aiohttp
from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.config_entries import ConfigSubentry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import NoRoadWeatherConfigEntry
from .api import windy as windy_api
from .const import (
    ATTRIBUTION_VEGVESEN,
    CONF_CREDIT,
    CONF_KIND,
    CONF_URL,
    DOMAIN,
    KIND_STREAM,
    MAX_CAMERAS,
    MAX_WINDY_CAMERAS,
    SUBENTRY_CAMERA,
    USER_AGENT,
)
from .entity import PlaceEntity

MAX_IMAGE_BYTES = 3_000_000
_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry: NoRoadWeatherConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    rd = entry.runtime_data
    for sub_id, p in rd.places.items():
        cams = (p.cameras.data or {}).get("items", [])
        # shortcut: the set of cameras is fixed at setup; a reload picks up changes, upgrade to dynamic add if cameras move often
        async_add_entities(
            [WebCam(p.cameras, p.subentry, c, rd.session) for c in cams[:MAX_CAMERAS] if c["image_url"]], config_subentry_id=sub_id
        )
        if p.windy is not None:
            wc = (p.windy.data or {}).get("items", [])
            async_add_entities(
                [WindyCam(p.windy, p.subentry, c["id"], rd.session) for c in wc[:MAX_WINDY_CAMERAS]], config_subentry_id=sub_id
            )
    for sub in entry.subentries.values():
        if sub.subentry_type == SUBENTRY_CAMERA:
            async_add_entities([CustomCamera(sub, rd.session)], config_subentry_id=sub.subentry_id)


async def _fetch_image(session, url: str, label: str, on_status: Callable[[int], None] | None = None) -> bytes | None:
    try:
        async with asyncio.timeout(10), session.get(url, headers={"User-Agent": USER_AGENT}) as r:
            r.raise_for_status()
            data = await r.read()
    # aiohttp.ClientError (e.g. a 403/404 status error) is not an OSError, so it must be listed explicitly
    except (TimeoutError, OSError, RuntimeError, aiohttp.ClientError) as err:
        _LOGGER.warning("Webcam %s: image fetch failed: %s", label, err)
        if on_status and isinstance(err, aiohttp.ClientResponseError):
            on_status(err.status)
        return None
    if not 0 < len(data) <= MAX_IMAGE_BYTES:
        _LOGGER.warning("Webcam %s: unusable image (%d bytes)", label, len(data))
        return None
    return data


class WebCam(PlaceEntity, Camera):
    _attr_attribution = ATTRIBUTION_VEGVESEN

    def __init__(self, coordinator, subentry, cam: dict, session) -> None:
        PlaceEntity.__init__(self, coordinator, subentry, f"cam_{cam['id']}")
        Camera.__init__(self)
        self._cam_id, self._session, self._url = cam["id"], session, cam["image_url"]
        direction = cam.get("direction")
        self._attr_name = f"{cam['name']} mot {direction}" if direction and direction != cam["name"] else cam["name"]
        self._attr_extra_state_attributes = {"road": cam["road"], "distance_km": round(cam["distance_km"], 1)}

    async def async_camera_image(self, width: int | None = None, height: int | None = None) -> bytes | None:
        return await _fetch_image(self._session, self._url, f"{self._cam_id} ({self._url})")


class WindyCam(PlaceEntity, Camera):
    """A Windy webcam near the place. The image URL is looked up in the coordinator on every fetch because it expires within minutes."""

    _attr_attribution = windy_api.ATTRIBUTION  # required by Windy's terms

    def __init__(self, coordinator, subentry, cam_id: str, session) -> None:
        PlaceEntity.__init__(self, coordinator, subentry, f"windy_{cam_id}")
        Camera.__init__(self)
        self._cam_id, self._session = cam_id, session
        cam = self._cam() or {}
        self._attr_name = cam.get("name", f"Windy {cam_id}")

    def _cam(self) -> dict | None:
        return next((c for c in (self.coordinator.data or {}).get("items", []) if c["id"] == self._cam_id), None)

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success and self._cam() is not None

    @property
    def extra_state_attributes(self):
        c = self._cam()
        return (
            {"webcam_page": c["detail_url"], "distance_km": round(c["distance_km"], 1) if c["distance_km"] is not None else None}
            if c
            else {}
        )

    async def async_camera_image(self, width: int | None = None, height: int | None = None) -> bytes | None:
        cam = self._cam()
        if cam is None:
            return None

        def expired(status: int) -> None:
            if status in (401, 403):  # token expired: get fresh image URLs
                self.hass.async_create_task(self.coordinator.async_request_refresh())

        return await _fetch_image(self._session, cam["image_url"], f"windy {self._cam_id}", expired)


class CustomCamera(Camera):
    """A camera you added: a still image URL or a live stream (RTSP/HLS/...). The credit text is shown as the attribution."""

    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, subentry: ConfigSubentry, session) -> None:
        super().__init__()
        d = subentry.data
        self._session, self._url, self._stream = session, d[CONF_URL], d[CONF_KIND] == KIND_STREAM
        self._attr_unique_id = f"{subentry.subentry_id}_camera"
        self._attr_attribution = d[CONF_CREDIT]
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, subentry.subentry_id)}, name=subentry.title)
        if self._stream:
            self._attr_supported_features = CameraEntityFeature.STREAM

    async def stream_source(self) -> str | None:
        return self._url if self._stream else None

    async def async_camera_image(self, width: int | None = None, height: int | None = None) -> bytes | None:
        if self._stream:
            return await super().async_camera_image(width, height)  # HA grabs a frame from the stream
        return await _fetch_image(self._session, self._url, self.name or self._attr_unique_id)
