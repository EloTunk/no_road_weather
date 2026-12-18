from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.no_road_weather.const import DOMAIN, SUBENTRY_PLACE

TROMSO = {"latitude": 69.6492, "longitude": 18.9553}


async def _entry(hass):
    e = MockConfigEntry(domain=DOMAIN, data={}, title="Norway Road & Weather")
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    return e


async def _add(hass, entry, **over):
    r = await hass.config_entries.subentries.async_init((entry.entry_id, SUBENTRY_PLACE), context={"source": "user"})
    assert r["type"] is FlowResultType.FORM
    data = {"name": "Home", "location": TROMSO, "radius_km": 10} | over
    return await hass.config_entries.subentries.async_configure(r["flow_id"], data)


async def test_service_entry_created_and_single_instance(hass):
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert r["type"] is FlowResultType.FORM
    bad = await hass.config_entries.flow.async_configure(r["flow_id"], {"provider": "ors", "ors_api_key": " "})
    assert bad["errors"] == {"ors_api_key": "key_required"}
    r = await hass.config_entries.flow.async_configure(
        r["flow_id"], {"provider": "ors", "ors_api_key": " k123 ", "osrm_url": "http://unused"}
    )
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert r["data"] == {"provider": "ors", "ors_api_key": "k123"}  # unused fields are not stored, key is trimmed
    again = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert again["type"] is FlowResultType.ABORT


async def test_osrm_url_validated(hass):
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    bad = await hass.config_entries.flow.async_configure(r["flow_id"], {"provider": "osrm", "osrm_url": "ftp://x"})
    assert bad["errors"] == {"osrm_url": "invalid_url"}
    ok = await hass.config_entries.flow.async_configure(r["flow_id"], {"provider": "osrm", "osrm_url": "https://osrm.example"})
    assert ok["data"] == {"provider": "osrm", "osrm_url": "https://osrm.example"}


async def test_add_place(hass):
    entry = await _entry(hass)
    r = await _add(hass, entry, person="person.knut")
    assert r["type"] is FlowResultType.CREATE_ENTRY
    sub = next(iter(entry.subentries.values()))
    assert sub.title == "Home"
    assert sub.data["latitude"] == 69.6492 and sub.data["person"] == "person.knut" and sub.data["radius_km"] == 10


async def test_rejects_outside_norway_and_duplicate_name(hass):
    entry = await _entry(hass)
    r = await _add(hass, entry, location={"latitude": 51.5, "longitude": -0.12})
    assert r["type"] is FlowResultType.FORM and r["errors"] == {"location": "outside_norway"}
    assert (await _add(hass, entry))["type"] is FlowResultType.CREATE_ENTRY
    dup = await _add(hass, entry, name="home")
    assert dup["errors"] == {"name": "name_exists"}


async def test_reconfigure_place(hass):
    entry = await _entry(hass)
    await _add(hass, entry)
    sub = next(iter(entry.subentries.values()))
    r = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_PLACE), context={"source": "reconfigure", "subentry_id": sub.subentry_id}
    )
    assert r["type"] is FlowResultType.FORM
    r = await hass.config_entries.subentries.async_configure(r["flow_id"], {"name": "Hjem", "location": TROMSO, "radius_km": 20})
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "reconfigure_successful"
    sub = next(iter(entry.subentries.values()))
    assert sub.title == "Hjem" and sub.data["radius_km"] == 20


async def test_entry_unloads(hass):
    entry = await _entry(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
