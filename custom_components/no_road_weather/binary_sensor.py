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
        async_add_entities(
            [RouteBlocked(rc, entry.subentries[sub_id]), BetterRouteAvailable(rc, entry.subentries[sub_id])], config_subentry_id=sub_id
        )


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
        self._route_name = subentry.title

    @property
    def is_on(self) -> bool:
        return self.coordinator.data["estimate"]["blocked"]

    @property
    def extra_state_attributes(self):
        d = self.coordinator.data
        out = {"route_name": self._route_name, "closures": d["estimate"]["closures"][:MAX_LIST_ATTR], "detour_status": "not_needed"}
        det = d["detour"]
        if det:
            out["detour_status"] = det["status"]
            if det["status"] == "found":
                e = det["estimate"]
                out |= {
                    "detour_duration_min": round(e["estimated_duration_s"] / 60),
                    "detour_extra_min": round(d["recommended"]["extra_s"] / 60),
                    "detour_distance_km": e["distance_km"],
                    "detour_blocked": e["blocked"],
                }
            else:
                out["detour_reason"] = det.get("reason")
        return out


class BetterRouteAvailable(PlaceEntity, BinarySensorEntity):
    """On when the normal route is blocked, or another road is at least 3 minutes faster once situations on both are counted."""

    _attr_attribution = f"{ATTRIBUTION_VEGVESEN} / {ATTRIBUTION_MET}"
    _attr_name = "Better route available"

    def __init__(self, coordinator, subentry) -> None:
        super().__init__(coordinator, subentry, "better_route")
        self._route_name = subentry.title

    @property
    def is_on(self) -> bool:
        return self.coordinator.data["better_alternative"] is not None

    @property
    def extra_state_attributes(self):
        d = self.coordinator.data
        out = {
            "route_name": self._route_name,
            "alternatives_status": d["alternatives"]["status"],
            "normal_duration_min": round(d["estimate"]["estimated_duration_s"] / 60),
        }
        if best := d["better_alternative"]:
            out |= {
                "reason": "closure" if d["estimate"]["blocked"] else "faster",
                "better_duration_min": round(best["duration_s"] / 60),
                "saving_min": round(-best["extra_s"] / 60),
                "better_distance_km": best["distance_km"],
            }
        elif d["alternatives"].get("reason"):
            out["reason"] = d["alternatives"]["reason"]
        return out
