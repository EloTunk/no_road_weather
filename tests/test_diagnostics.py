import json

from homeassistant.components.diagnostics import REDACTED
from test_routes import _entry, _load

from custom_components.no_road_weather.const import SUBENTRY_PLACE
from custom_components.no_road_weather.diagnostics import async_get_config_entry_diagnostics


async def test_diagnostics_redact_secrets(hass):
    entry = _entry({"provider": "ors", "ors_api_key": "super-secret-key"})
    await _load(hass, entry)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(diag)
    assert "super-secret-key" not in text and "69.6492" not in text and "18.9553" not in text
    assert diag["entry"]["ors_api_key"] == REDACTED
    assert diag["routing_configured"] is True and len(diag["places"]) == 2 and len(diag["routes"]) == 1
    assert any(s["type"] == SUBENTRY_PLACE for s in diag["subentries"])
