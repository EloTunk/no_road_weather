"""Binary sensors: road closure nearby (Statens vegvesen), active weather warning (MET)."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import NoRoadWeatherConfigEntry
from .const import ATTRIBUTION_MET, ATTRIBUTION_VEGVESEN, MAX_LIST_ATTR
from .entity import PlaceEntity


async def async_setup_entry(hass, entry: NoRoadWeatherConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    for sub_id, p in entry.runtime_data.places.items():
        async_add_entities([ClosureNearby(p.situations, p.subentry), WeatherWarning(p.alerts, p.subentry)], config_subentry_id=sub_id)
    for sub_id, rc in entry.runtime_data.routes.items():
        async_add_entities([RouteBlocked(rc, entry.subentries[sub_id])], config_subentry_id=sub_id)


class ClosureNearby(PlaceEntity, BinarySensorEntity):
    _attr_attribution = ATTRIBUTION_VEGVESEN
    _attr_name = "Road closure nearby"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator, subentry) -> None:
        super().__init__(coordinator, subentry, "closure_nearby")

    def _closed(self):
        return [i for i in self.coordinator.data["items"] if i["closed"]]

    @property
    def is_on(self) -> bool:
        return bool(self._closed())

    @property
    def extra_state_attributes(self):
        return {
            "closures": [
                {"description": i["description"], "road": i["road"], "distance_km": round(i["distance_km"], 1)}
                for i in self._closed()[:MAX_LIST_ATTR]
            ]
        }


class WeatherWarning(PlaceEntity, BinarySensorEntity):
    _attr_attribution = ATTRIBUTION_MET
    _attr_name = "Weather warning"
    _attr_device_class = BinarySensorDeviceClass.SAFETY

    def __init__(self, coordinator, subentry) -> None:
        super().__init__(coordinator, subentry, "weather_warning")

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.data["alerts"])

    @property
    def extra_state_attributes(self):
        return {"warnings": self.coordinator.data["alerts"][:MAX_LIST_ATTR]}


class RouteBlocked(PlaceEntity, BinarySensorEntity):
    """On when an active closure lies on the route. The routing engine does not know about closures, so a detour is needed."""

    _attr_attribution = f"{ATTRIBUTION_VEGVESEN} / {ATTRIBUTION_MET}"
    _attr_name = "Route blocked"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator, subentry) -> None:
        super().__init__(coordinator, subentry, "route_blocked")

    @property
    def is_on(self) -> bool:
        return self.coordinator.data["estimate"]["blocked"]

    @property
    def extra_state_attributes(self):
        return {"closures": self.coordinator.data["estimate"]["closures"][:MAX_LIST_ATTR]}
