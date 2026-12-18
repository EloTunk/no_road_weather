import json

import pytest
from fakes import FakeSession
from loader import FIXTURES
from test_weather import _setup

from custom_components.no_road_weather.api import vegvesen

LAT, LON = 69.6492, 18.9553


def _fixture(name):
    return json.loads((FIXTURES / name).read_text())


async def test_road_messages_and_closure(hass):
    await _setup(hass)
    expected = vegvesen.parse_situations(_fixture("wfs.SituationSimple_v2.tromso.json"), LAT, LON)
    msgs = hass.states.get("sensor.home_road_messages")
    assert int(msgs.state) == len(expected)
    assert msgs.attributes["attribution"] == "Data fra Statens vegvesen"
    closure = hass.states.get("binary_sensor.home_road_closure_nearby")
    assert (closure.state == "on") == any(i["closed"] for i in expected)
    if expected:  # Norwegian text passes through verbatim
        assert msgs.attributes["messages"][0]["description"] == expected[0]["description"]


async def test_road_weather_sensors(hass):
    await _setup(hass)
    stations = vegvesen.parse_weather(_fixture("wfs.WeatherSimple_v2.tromso.json"), LAT, LON)
    air = hass.states.get("sensor.home_road_station_air_temperature")
    want = next((s["air_temperature"] for s in stations if s["air_temperature"] is not None), None)
    assert (float(air.state) if air.state not in ("unknown", "unavailable") else None) == want
    fc = hass.states.get("sensor.home_road_condition_forecast")
    assert fc.state not in ("unavailable",)
    assert len(fc.attributes["next_hours"]) >= 1


async def test_weather_warning_off_when_no_alerts(hass):
    await _setup(hass)
    assert hass.states.get("binary_sensor.home_weather_warning").state == "off"


async def test_webcams(hass):
    await _setup(hass)
    cams = [s for s in hass.states.async_all("camera")]
    assert 1 <= len(cams) <= 5
    from homeassistant.components.camera import async_get_image

    img = await async_get_image(hass, cams[0].entity_id)
    assert img.content.startswith(b"\xff\xd8")


async def test_one_vegvesen_source_down_keeps_others(hass):
    class Down(FakeSession):
        def get(self, url, params=None, headers=None):
            r = super().get(url, params, headers)
            if "SituationSimple" in (params or {}).get("typeNames", ""):
                r.status = 500
            return r

    await _setup(hass, Down())
    assert hass.states.get("sensor.home_road_messages").state == "unavailable"
    assert hass.states.get("weather.home").state != "unavailable"


async def test_webcam_http_error_returns_none_and_logs(hass, caplog):
    from homeassistant.components.camera import async_get_image
    from homeassistant.exceptions import HomeAssistantError

    class CamDown(FakeSession):
        def get(self, url, params=None, headers=None):
            r = super().get(url, params, headers)
            if "kamera.atlas" in url:
                r.status = 403
            return r

    await _setup(hass, CamDown())
    cam = hass.states.async_all("camera")[0]
    with pytest.raises(HomeAssistantError):  # HA turns "no image" into this; must not be an unhandled aiohttp error
        await async_get_image(hass, cam.entity_id)
    assert "image fetch" in caplog.text and "403" in caplog.text
