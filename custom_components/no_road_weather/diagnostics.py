"""Diagnostics. The API key, coordinates and person entities are redacted."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import NoRoadWeatherConfigEntry

TO_REDACT = {
    "ors_api_key",
    "windy_api_key",
    "url",
    "credit",
    "osrm_url",
    "latitude",
    "longitude",
    "person",
    "origin_entity",
    "origin_place",
    "destination",
    "title",
}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: NoRoadWeatherConfigEntry) -> dict[str, Any]:
    rd = entry.runtime_data

    def status(c) -> dict[str, Any]:
        err = None if c.last_update_success else str(c.last_exception)[:300]  # messages contain no keys or coordinates
        return {
            "ok": c.last_update_success,
            "last_error": err,
            "interval_s": c.update_interval.total_seconds() if c.update_interval else None,
        }

    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "routing_configured": rd.router is not None,
        "subentries": [async_redact_data({"type": s.subentry_type, "data": dict(s.data)}, TO_REDACT) for s in entry.subentries.values()],
        "places": {
            sub_id: {
                k: status(getattr(p, k))
                for k in ("forecast", "nowcast", "alerts", "situations", "roadweather", "cameras", "windy")
                if getattr(p, k) is not None
            }
            for sub_id, p in rd.places.items()
        },
        "routes": {sub_id: status(rc) for sub_id, rc in rd.routes.items()},
    }
