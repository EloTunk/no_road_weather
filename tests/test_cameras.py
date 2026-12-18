import json

import pytest
from fakes import FakeSession
from homeassistant import config_entries
from homeassistant.components.camera import CameraEntityFeature, async_get_image, async_get_stream_source
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.data_entry_flow import FlowResultType
from loader import FIXTURES
from test_routes import _entry, _load

from custom_components.no_road_weather.api import windy
from custom_components.no_road_weather.const import DOMAIN, SUBENTRY_CAMERA
from custom_components.no_road_weather.diagnostics import async_get_config_entry_diagnostics

LAT, LON = 69.6492, 18.9553
DATA = {"provider": "ors", "ors_api_key": "k", "windy_api_key": "windy-secret"}


def _cam(title, kind, url, credit="Tromsø havn", sid=None):
    return ConfigSubentryData(
        subentry_type=SUBENTRY_CAMERA,
        title=title,
        unique_id=None,
        data={"kind": kind, "url": url, "credit": credit},
        subentry_id=sid or title.lower(),
    )


def _windy_fixture():
    return json.loads((FIXTURES / "windy.nearby.synthetic.json").read_text())


# --- API layer -------------------------------------------------------------------------------------------------------


def test_parse_windy():
    out = windy.parse_windy(_windy_fixture(), LAT, LON)
    assert [c["id"] for c in out] == ["1001", "1002"]  # sorted by distance; the camera without an image is dropped
    assert out[0]["image_url"].endswith("thumb.jpg?token=abc")  # larger available size preferred over icon
    assert out[1]["image_url"].endswith("icon.jpg")
    assert out[0]["detail_url"] == "https://www.windy.com/webcams/1001"
    assert out[0]["distance_km"] < 1 < out[1]["distance_km"]


async def test_windy_client_request():
    s = FakeSession()
    c = windy.WindyClient(s, "ua", "key-123")
    await c.nearby(69.64929, 18.95539, 1000, limit=500)
    url, params, headers = s.calls[0]
    assert headers["X-WINDY-API-KEY"] == "key-123" and "key-123" not in json.dumps(params)  # key in header only
    assert params["nearby"] == "69.6492,18.9553,250" and params["limit"] == "50"  # truncated coords, clamped radius/limit
    with pytest.raises(ValueError):
        windy.WindyClient(s, "ua", "")


# --- Home Assistant --------------------------------------------------------------------------------------------------


async def test_windy_cameras_and_attribution(hass):
    session = await _load(hass, _entry(DATA, routes=False))
    cams = [s for s in hass.states.async_all("camera") if s.attributes.get("attribution") == "Webcams provided by windy.com"]
    assert len(cams) == 4  # the test entry has two places; each gets the same two synthetic cameras
    assert {c.attributes["webcam_page"] for c in cams} == {"https://www.windy.com/webcams/1001", "https://www.windy.com/webcams/1002"}
    img = await async_get_image(hass, cams[0].entity_id)
    assert img.content.startswith(b"\xff\xd8")
    windy_calls = [c for c in session.calls if "api.windy.com" in c[0]]
    assert len(windy_calls) == 2 and all(c[2]["X-WINDY-API-KEY"] == "windy-secret" for c in windy_calls)  # one request per place


async def test_no_windy_without_key(hass):
    session = await _load(hass, _entry({"provider": "ors", "ors_api_key": "k"}, routes=False))
    assert not [c for c in session.calls if "api.windy.com" in c[0]]
    assert not [s for s in hass.states.async_all("camera") if "windy" in str(s.attributes.get("attribution"))]


async def test_windy_expired_image_triggers_refresh(hass):
    class Expired(FakeSession):
        def get(self, url, params=None, headers=None):
            r = super().get(url, params, headers)
            if "images.windy.test" in url:
                r.status = 401
            return r

    session = await _load(hass, _entry(DATA, routes=False), Expired())
    cam = next(s for s in hass.states.async_all("camera") if s.attributes.get("attribution") == "Webcams provided by windy.com")
    before = len([c for c in session.calls if "api.windy.com" in c[0]])
    with pytest.raises(Exception):  # noqa: B017, PT011 - HA raises HomeAssistantError for "no image"
        await async_get_image(hass, cam.entity_id)
    await hass.async_block_till_done()
    assert len([c for c in session.calls if "api.windy.com" in c[0]]) > before  # fresh image URLs requested


async def test_windy_rejected_key_only_affects_windy(hass):
    class Denied(FakeSession):
        def get(self, url, params=None, headers=None):
            r = super().get(url, params, headers)
            if "api.windy.com" in url:
                r.status = 401
            return r

    await _load(hass, _entry(DATA, routes=False), Denied())
    assert hass.states.get("weather.home").state != "unavailable"
    assert not [s for s in hass.states.async_all("camera") if "windy" in str(s.attributes.get("attribution"))]


async def test_custom_still_and_stream_cameras(hass):
    extra = [
        _cam("Harbour", "still", "https://cam.example.test/latest.jpg", "Tromsø havn"),
        _cam("Pass", "stream", "rtsp://cam.example.test/live", "Fjellvett"),
    ]
    await _load(hass, _entry({"provider": "ors", "ors_api_key": "k"}, routes=False, extra=extra))
    harbour, passcam = hass.states.get("camera.harbour"), hass.states.get("camera.pass")
    assert harbour.attributes["attribution"] == "Tromsø havn" and passcam.attributes["attribution"] == "Fjellvett"
    assert (await async_get_image(hass, "camera.harbour")).content.startswith(b"\xff\xd8")
    assert not harbour.attributes["supported_features"] & CameraEntityFeature.STREAM
    assert passcam.attributes["supported_features"] & CameraEntityFeature.STREAM
    assert await async_get_stream_source(hass, "camera.pass") == "rtsp://cam.example.test/live"


async def test_diagnostics_redacts_camera_urls_and_windy_key(hass):
    entry = _entry(DATA, routes=False, extra=[_cam("Harbour", "still", "https://user:pw@cam.example.test/latest.jpg")])
    await _load(hass, entry)
    text = json.dumps(await async_get_config_entry_diagnostics(hass, entry))
    assert "windy-secret" not in text and "user:pw" not in text and "cam.example.test" not in text


# --- config flows ----------------------------------------------------------------------------------------------------


async def _camera_flow(hass, entry, **data):
    r = await hass.config_entries.subentries.async_init((entry.entry_id, SUBENTRY_CAMERA), context={"source": "user"})
    base = {"name": "Harbour", "kind": "still", "url": "https://cam.example.test/a.jpg", "credit": "Tromsø havn"}
    return await hass.config_entries.subentries.async_configure(r["flow_id"], base | data)


async def test_camera_flow_validation_and_create(hass):
    entry = _entry(routes=False)
    await _load(hass, entry)
    assert (await _camera_flow(hass, entry, url="rtsp://x.test/live"))["errors"] == {"url": "invalid_url"}  # still must be http(s)
    assert (await _camera_flow(hass, entry, url="ftp://x.test/a.jpg"))["errors"] == {"url": "invalid_url"}
    assert (await _camera_flow(hass, entry, credit=" "))["errors"] == {"credit": "credit_required"}
    ok = await _camera_flow(hass, entry)
    assert ok["type"] is FlowResultType.CREATE_ENTRY
    assert (await _camera_flow(hass, entry, name="harbour"))["errors"] == {"name": "name_exists"}
    stream = await _camera_flow(hass, entry, name="Pass", kind="stream", url="rtsp://x.test/live")
    assert stream["type"] is FlowResultType.CREATE_ENTRY


async def test_setup_flow_stores_windy_key_only_when_given(hass):
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"provider": "ors", "ors_api_key": "k", "windy_api_key": "  wk  "})
    assert r["data"] == {"provider": "ors", "ors_api_key": "k", "windy_api_key": "wk"}
