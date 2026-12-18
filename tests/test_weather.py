from unittest.mock import patch

from fakes import FakeSession
from homeassistant.config_entries import ConfigSubentryData
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.no_road_weather.const import DOMAIN, SUBENTRY_PLACE


async def _setup(hass, session=None):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={},
        subentries_data=[
            ConfigSubentryData(
                subentry_type=SUBENTRY_PLACE,
                title="Home",
                unique_id=None,
                data={"latitude": 69.6492, "longitude": 18.9553, "radius_km": 10, "person": None},
            )
        ],
    )
    entry.add_to_hass(hass)
    session = session or FakeSession()
    with patch("custom_components.no_road_weather.async_get_clientsession", return_value=session):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry, session


async def test_weather_entity_and_sensors(hass):
    _, session = await _setup(hass)
    w = hass.states.get("weather.home")
    assert w is not None and w.state != "unavailable"
    assert w.attributes["attribution"].startswith("Weather data from MET Norway")
    assert w.attributes["temperature"] is not None
    sensors = [s for s in hass.states.async_all("sensor") if "precipitation" in s.entity_id]
    assert len(sensors) == 2 and all(s.state not in ("unavailable", "unknown") for s in sensors)
    # MET ToS: identifying UA, <=4 decimals; forecast + nowcast + alerts only
    met_calls = [c for c in session.calls if "api.met.no" in c[0]]
    assert len(met_calls) == 3
    assert all("github.com" in h["User-Agent"] for _, _, h in session.calls)
    assert all(len(p["lat"].split(".")[1]) <= 4 for _, p, _ in met_calls)


async def test_forecasts(hass):
    await _setup(hass)
    for kind, min_len in (("hourly", 24), ("daily", 2)):
        r = await hass.services.async_call(
            "weather", "get_forecasts", {"entity_id": "weather.home", "type": kind}, blocking=True, return_response=True
        )
        fc = r["weather.home"]["forecast"]
        assert len(fc) >= min_len and "temperature" in fc[0] and "datetime" in fc[0]


async def test_failing_source_does_not_fail_entry(hass):
    class Down(FakeSession):
        def get(self, url, params=None, headers=None):
            r = super().get(url, params, headers)
            if "nowcast" in url:
                r.status = 503
            return r

    entry, _ = await _setup(hass, Down())
    assert entry.state.name == "LOADED"
    assert hass.states.get("weather.home").state != "unavailable"  # forecast still works
    rate = next(s for s in hass.states.async_all("sensor") if s.entity_id.endswith("precipitation_rate"))
    assert rate.state == "unavailable"
