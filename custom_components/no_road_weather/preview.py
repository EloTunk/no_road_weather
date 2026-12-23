"""Short-lived map images for the config flow. The browser loads them with a plain <img>, which cannot send the login header,
so each image sits behind a random token and only the last few are kept in memory."""

import secrets

from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant

DATA = "no_road_weather_previews"
URL = "/api/no_road_weather/preview/{token}"


class PreviewView(HomeAssistantView):
    url, name, requires_auth = URL, "api:no_road_weather:preview", False

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass

    async def get(self, request: web.Request, token: str) -> web.Response:
        png = self._hass.data.get(DATA, {}).get(token)
        if png is None:
            return web.Response(status=404)
        return web.Response(body=png, content_type="image/png", headers={"Cache-Control": "no-store"})


def store(hass: HomeAssistant, png: bytes) -> str:
    previews = hass.data.setdefault(DATA, {})
    token = secrets.token_urlsafe(16)
    previews[token] = png
    while len(previews) > 5:
        previews.pop(next(iter(previews)))
    return URL.format(token=token)
