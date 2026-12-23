"""Config flow: one service entry, places as config subentries (optionally tied to a `person`)."""

from __future__ import annotations

import asyncio
from typing import Any

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    LocationSelector,
    LocationSelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from . import preview
from .api import geocode, mapimage, tiles, trip
from .api.routing import DEMO_BASE
from .const import (
    CONF_BASEMAP,
    CONF_CREDIT,
    CONF_DEST_ADDRESS,
    CONF_DEST_LOCATION,
    CONF_DEST_POINT,
    CONF_DESTINATION,
    CONF_KIND,
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_ORIGIN_ADDRESS,
    CONF_ORIGIN_ENTITY,
    CONF_ORIGIN_LOCATION,
    CONF_ORIGIN_PLACE,
    CONF_ORIGIN_POINT,
    CONF_ORS_KEY,
    CONF_OSRM_URL,
    CONF_PERSON,
    CONF_PREFERENCE,
    CONF_PROVIDER,
    CONF_RADIUS_KM,
    CONF_ROAD_POINT,
    CONF_URL,
    CONF_VIA_PLACE,
    CONF_WINDY_KEY,
    DEFAULT_RADIUS_KM,
    DOMAIN,
    KIND_STILL,
    KIND_STREAM,
    PREFERENCES,
    PROVIDER_ORS,
    PROVIDER_OSRM,
    SUBENTRY_CAMERA,
    SUBENTRY_PLACE,
    SUBENTRY_ROUTE,
    USER_AGENT,
)

# Norway incl. Svalbard; a sanity check, not a border.
LAT_RANGE, LON_RANGE = (57.0, 82.0), (3.0, 35.0)


def _routing_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_PROVIDER, default=defaults.get(CONF_PROVIDER, PROVIDER_ORS)): SelectSelector(
                SelectSelectorConfig(options=[PROVIDER_ORS, PROVIDER_OSRM], translation_key="provider", mode=SelectSelectorMode.DROPDOWN)
            ),
            vol.Optional(CONF_ORS_KEY, default=defaults.get(CONF_ORS_KEY, "")): TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD)
            ),
            vol.Optional(CONF_OSRM_URL, default=defaults.get(CONF_OSRM_URL, DEMO_BASE)): str,
            vol.Optional(CONF_WINDY_KEY, default=defaults.get(CONF_WINDY_KEY, "")): TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD)
            ),
        }
    )


def _routing_errors(data: dict[str, Any]) -> dict[str, str]:
    if data[CONF_PROVIDER] == PROVIDER_ORS and not data.get(CONF_ORS_KEY, "").strip():
        return {CONF_ORS_KEY: "key_required"}
    if data[CONF_PROVIDER] == PROVIDER_OSRM and not data.get(CONF_OSRM_URL, "").startswith(("http://", "https://")):
        return {CONF_OSRM_URL: "invalid_url"}
    return {}


class NoRoadWeatherConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _routing_errors(user_input)
            if not errors:
                return self.async_create_entry(title="Norway Road & Weather", data=_clean(user_input))
        return self.async_show_form(step_id="user", data_schema=_routing_schema(user_input or {}), errors=errors)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _routing_errors(user_input)
            if not errors:
                return self.async_update_reload_and_abort(entry, data=_clean(user_input))
        return self.async_show_form(step_id="reconfigure", data_schema=_routing_schema(user_input or entry.data), errors=errors)

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry: ConfigEntry) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_PLACE: PlaceSubentryFlow, SUBENTRY_ROUTE: RouteSubentryFlow, SUBENTRY_CAMERA: CameraSubentryFlow}


def _clean(data: dict[str, Any]) -> dict[str, Any]:
    """Keep only the fields of the chosen provider (never store an unused key)."""
    if data[CONF_PROVIDER] == PROVIDER_ORS:
        out = {CONF_PROVIDER: PROVIDER_ORS, CONF_ORS_KEY: data[CONF_ORS_KEY].strip()}
    else:
        out = {CONF_PROVIDER: PROVIDER_OSRM, CONF_OSRM_URL: data[CONF_OSRM_URL].strip()}
    if data.get(CONF_WINDY_KEY, "").strip():
        out[CONF_WINDY_KEY] = data[CONF_WINDY_KEY].strip()
    return out


def in_norway(lat: float, lon: float) -> bool:
    return LAT_RANGE[0] <= lat <= LAT_RANGE[1] and LON_RANGE[0] <= lon <= LON_RANGE[1]


class PlaceSubentryFlow(ConfigSubentryFlow):
    """Add or edit a place (name, coordinates, radius, optional person)."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._form("user", user_input)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._form("reconfigure", user_input)

    async def _form(self, step_id: str, user_input: dict[str, Any] | None) -> SubentryFlowResult:
        entry = self._get_entry()
        current = self._get_reconfigure_subentry().data if step_id == "reconfigure" else {}
        errors: dict[str, str] = {}
        if user_input is not None:
            name = user_input[CONF_NAME].strip()
            loc = user_input["location"]
            lat, lon = float(loc["latitude"]), float(loc["longitude"])
            own_id = self._get_reconfigure_subentry().subentry_id if step_id == "reconfigure" else None
            if not name:
                errors[CONF_NAME] = "name_required"
            elif any(s.title.casefold() == name.casefold() and s.subentry_id != own_id for s in entry.subentries.values()):
                errors[CONF_NAME] = "name_exists"
            elif not in_norway(lat, lon):
                errors["location"] = "outside_norway"
            else:
                data = {
                    CONF_LATITUDE: lat,
                    CONF_LONGITUDE: lon,
                    CONF_RADIUS_KM: float(user_input[CONF_RADIUS_KM]),
                    CONF_PERSON: user_input.get(CONF_PERSON),
                }
                if step_id == "reconfigure":
                    return self.async_update_and_abort(entry, self._get_reconfigure_subentry(), title=name, data=data)
                return self.async_create_entry(title=name, data=data)

        default_loc = {
            "latitude": current.get(CONF_LATITUDE, self.hass.config.latitude),
            "longitude": current.get(CONF_LONGITUDE, self.hass.config.longitude),
        }
        person = current.get(CONF_PERSON)
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default=(user_input or {}).get(CONF_NAME, self._title(step_id))): str,
                vol.Required("location", default=default_loc): LocationSelector(LocationSelectorConfig(radius=False)),
                vol.Required(CONF_RADIUS_KM, default=current.get(CONF_RADIUS_KM, DEFAULT_RADIUS_KM)): NumberSelector(
                    NumberSelectorConfig(min=1, max=50, step=1, unit_of_measurement="km", mode=NumberSelectorMode.BOX)
                ),
                vol.Optional(CONF_PERSON, description={"suggested_value": person}): EntitySelector(EntitySelectorConfig(domain="person")),
            }
        )
        return self.async_show_form(step_id=step_id, data_schema=schema, errors=errors)

    def _title(self, step_id: str) -> str:
        return self._get_reconfigure_subentry().title if step_id == "reconfigure" else ""


class RouteSubentryFlow(ConfigSubentryFlow):
    """A saved route. Start: a saved place, a person/tracker's live position, a point on the map or an address.
    Destination: a saved place, a point on the map or an address. Map points and addresses need no saved place."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._form("user", user_input)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._form("reconfigure", user_input)

    def _coords(self, data: dict) -> tuple[tuple[float, float], tuple[float, float]] | None:
        """Start and destination as (lat, lon), or None when the start is a tracker without a position."""
        subs = self._get_entry().subentries

        def at(point, place):
            if point:
                return point["latitude"], point["longitude"]
            return (subs[place].data[CONF_LATITUDE], subs[place].data[CONF_LONGITUDE]) if place in subs else None

        start = at(data[CONF_ORIGIN_POINT], data[CONF_ORIGIN_PLACE])
        if start is None and (st := self.hass.states.get(data[CONF_ORIGIN_ENTITY] or "")):
            lat, lon = st.attributes.get("latitude"), st.attributes.get("longitude")
            start = (float(lat), float(lon)) if lat is not None and lon is not None else None
        end = at(data[CONF_DEST_POINT], data[CONF_DESTINATION])
        return (start, end) if start and end else None

    async def async_step_road(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Optionally pin the route to one of the roads the routing service suggests (stored as a point on it)."""
        _, data = self._pending
        if user_input is None:
            data[CONF_ROAD_POINT] = self._reconf.data.get(CONF_ROAD_POINT) if self._reconf else None
            self._roads = []
            router = getattr(self._get_entry().runtime_data, "router", None) if hasattr(self._get_entry(), "runtime_data") else None
            ends = self._coords(data)
            if ends and not data[CONF_VIA_PLACE] and getattr(router, "supports_alternatives", False):
                try:
                    self._roads = await router.alternatives(*ends, data[CONF_PREFERENCE])
                except Exception:  # noqa: BLE001 - no suggestions (too long, no key, offline): keep the preference only
                    self._roads = []
        if len(self._roads) < 2:
            return self._save()
        if user_input is not None:
            choice = user_input["road"]
            if choice == "auto":
                data[CONF_ROAD_POINT] = None
            elif choice != "keep":
                lat, lon = trip.distinct_point(self._roads, int(choice))
                data[CONF_ROAD_POINT] = {"latitude": lat, "longitude": lon}
            return self._save()
        options = [SelectOptionDict(value="auto", label="Automatic: follow the preference")]
        if self._reconf and self._reconf.data.get(CONF_ROAD_POINT):
            options.insert(0, SelectOptionDict(value="keep", label="Keep the road already chosen"))
        streets = await asyncio.gather(*(self._street(i) for i in range(len(self._roads))))
        options += [
            SelectOptionDict(
                value=str(i),
                label=f"Road {i + 1}: {round(r['duration_s'] / 60)} min, {r['distance_m'] / 1000:.1f} km"
                + (f", near {streets[i]}" if streets[i] else "")
                + (" (the service's first pick)" if i == 0 else ""),
            )
            for i, r in enumerate(self._roads)
        ]
        schema = vol.Schema(
            {
                vol.Required("road", default=options[0]["value"]): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
                )
            }
        )
        return self.async_show_form(step_id="road", data_schema=schema, description_placeholders={"map": await self._map(data)})

    async def _map(self, data: dict) -> str:
        """Markdown for a map with the numbered roads; empty when it cannot be drawn."""
        try:
            base = zoom = None
            if data[CONF_BASEMAP]:
                zoom, coords = mapimage.roads_tiles(self._roads)
                base = await tiles.fetch(async_get_clientsession(self.hass), USER_AGENT, zoom, coords) or None
            badges = [trip.distinct_point(self._roads, i) for i in range(len(self._roads))]
            png = await self.hass.async_add_executor_job(mapimage.render_roads_map, self._roads, badges, base, zoom)
            return f"![Map of the suggested roads]({preview.store(self.hass, png)})"
        except Exception:  # noqa: BLE001 - the list still works without a picture
            return ""

    async def _street(self, i: int) -> str | None:
        """The street nearest to where road i differs from the others, as a hint; a failed lookup just gives no hint."""
        try:
            lat, lon = trip.distinct_point(self._roads, i)
            return await asyncio.wait_for(geocode.street_near(async_get_clientsession(self.hass), USER_AGENT, lat, lon), 8)
        except Exception:  # noqa: BLE001
            return None

    def _save(self) -> SubentryFlowResult:
        name, data = self._pending
        if self._reconf:
            return self.async_update_and_abort(self._get_entry(), self._reconf, title=name, data=data)
        return self.async_create_entry(title=name, data=data)

    async def _point(self, user_input: dict, loc_key: str, addr_key: str, errors: dict) -> dict | None:
        """A map pick or an address search as {"latitude", "longitude", "label"}; None (and an error) when the address is unknown."""
        if loc := user_input.get(loc_key):
            lat, lon = loc["latitude"], loc["longitude"]
            if not in_norway(lat, lon):
                errors[loc_key] = "not_in_norway"
                return None
            return {"latitude": lat, "longitude": lon, "label": f"{lat:.4f}, {lon:.4f}"}
        text = (user_input.get(addr_key) or "").strip()
        try:
            hits = await geocode.search(async_get_clientsession(self.hass), USER_AGENT, text, 1)
        except (aiohttp.ClientError, TimeoutError, ValueError):
            errors[addr_key] = "address_lookup_failed"
            return None
        if not hits:
            errors[addr_key] = "address_not_found"
        return hits[0] if hits else None

    async def _form(self, step_id: str, user_input: dict[str, Any] | None) -> SubentryFlowResult:
        entry = self._get_entry()
        places = [
            SelectOptionDict(value=s.subentry_id, label=s.title) for s in entry.subentries.values() if s.subentry_type == SUBENTRY_PLACE
        ]
        reconf = self._get_reconfigure_subentry() if step_id == "reconfigure" else None
        current = reconf.data if reconf else {}
        errors: dict[str, str] = {}
        if user_input is not None:
            name = user_input[CONF_NAME].strip()
            origin_place, origin_entity = user_input.get(CONF_ORIGIN_PLACE), user_input.get(CONF_ORIGIN_ENTITY)
            dest = user_input.get(CONF_DESTINATION)
            origins = [bool(user_input.get(k)) for k in (CONF_ORIGIN_PLACE, CONF_ORIGIN_ENTITY, CONF_ORIGIN_LOCATION, CONF_ORIGIN_ADDRESS)]
            dests = [bool(user_input.get(k)) for k in (CONF_DESTINATION, CONF_DEST_LOCATION, CONF_DEST_ADDRESS)]
            if not name:
                errors[CONF_NAME] = "name_required"
            elif any(
                s.title.casefold() == name.casefold()
                and s.subentry_type == SUBENTRY_ROUTE
                and (not reconf or s.subentry_id != reconf.subentry_id)
                for s in entry.subentries.values()
            ):
                errors[CONF_NAME] = "name_exists"
            elif sum(origins) != 1:
                errors["base"] = "one_origin"
            elif sum(dests) != 1:
                errors["base"] = "one_destination"
            elif origin_place and origin_place == dest:
                errors["base"] = "same_place"
            elif user_input.get(CONF_VIA_PLACE) and user_input[CONF_VIA_PLACE] in (dest, origin_place):
                errors[CONF_VIA_PLACE] = "via_same"
            else:
                o_point = d_point = None
                if user_input.get(CONF_ORIGIN_LOCATION) or user_input.get(CONF_ORIGIN_ADDRESS):
                    o_point = await self._point(user_input, CONF_ORIGIN_LOCATION, CONF_ORIGIN_ADDRESS, errors)
                if not errors and (user_input.get(CONF_DEST_LOCATION) or user_input.get(CONF_DEST_ADDRESS)):
                    d_point = await self._point(user_input, CONF_DEST_LOCATION, CONF_DEST_ADDRESS, errors)
                if not errors:
                    data = {
                        CONF_ORIGIN_PLACE: origin_place,
                        CONF_ORIGIN_ENTITY: origin_entity,
                        CONF_ORIGIN_POINT: o_point,
                        CONF_DESTINATION: dest,
                        CONF_DEST_POINT: d_point,
                        CONF_PERSON: user_input.get(CONF_PERSON),
                        CONF_VIA_PLACE: user_input.get(CONF_VIA_PLACE),
                        CONF_PREFERENCE: user_input.get(CONF_PREFERENCE, PREFERENCES[0]),
                        CONF_BASEMAP: user_input.get(CONF_BASEMAP, True),
                    }
                    self._pending, self._reconf = (name, data), reconf
                    return await self.async_step_road()
        sel = SelectSelector(SelectSelectorConfig(options=places, mode=SelectSelectorMode.DROPDOWN))
        tracker = EntitySelector(EntitySelectorConfig(domain=["person", "device_tracker"]))
        where = LocationSelector(LocationSelectorConfig(radius=False))
        text = TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT))

        def opt(key, selector):
            return {vol.Optional(key, description={"suggested_value": (user_input or {}).get(key, current.get(key))}): selector}

        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default=(user_input or {}).get(CONF_NAME, reconf.title if reconf else "")): str,
                **(opt(CONF_ORIGIN_PLACE, sel) if places else {}),
                **opt(CONF_ORIGIN_ENTITY, tracker),
                **opt(CONF_ORIGIN_LOCATION, where),
                **opt(CONF_ORIGIN_ADDRESS, text),
                **(opt(CONF_DESTINATION, sel) if places else {}),
                **opt(CONF_DEST_LOCATION, where),
                **opt(CONF_DEST_ADDRESS, text),
                **(opt(CONF_VIA_PLACE, sel) if places else {}),
                vol.Required(CONF_PREFERENCE, default=current.get(CONF_PREFERENCE, PREFERENCES[0])): SelectSelector(
                    SelectSelectorConfig(options=list(PREFERENCES), translation_key="preference", mode=SelectSelectorMode.DROPDOWN)
                ),
                vol.Required(CONF_BASEMAP, default=current.get(CONF_BASEMAP, True)): bool,
                **opt(CONF_PERSON, EntitySelector(EntitySelectorConfig(domain="person"))),
            }
        )
        return self.async_show_form(step_id=step_id, data_schema=schema, errors=errors)


STREAM_SCHEMES = ("rtsp://", "rtsps://", "rtmp://", "http://", "https://")


class CameraSubentryFlow(ConfigSubentryFlow):
    """A webcam you know the address of: a still image that refreshes, or a live stream."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._form("user", user_input)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._form("reconfigure", user_input)

    async def _form(self, step_id: str, user_input: dict[str, Any] | None) -> SubentryFlowResult:
        entry = self._get_entry()
        reconf = self._get_reconfigure_subentry() if step_id == "reconfigure" else None
        current = {**(reconf.data if reconf else {}), **(user_input or {})}
        errors: dict[str, str] = {}
        if user_input is not None:
            name, url, kind = user_input[CONF_NAME].strip(), user_input[CONF_URL].strip(), user_input[CONF_KIND]
            allowed = ("http://", "https://") if kind == KIND_STILL else STREAM_SCHEMES
            if not name:
                errors[CONF_NAME] = "name_required"
            elif any(
                s.title.casefold() == name.casefold()
                and s.subentry_type == SUBENTRY_CAMERA
                and (not reconf or s.subentry_id != reconf.subentry_id)
                for s in entry.subentries.values()
            ):
                errors[CONF_NAME] = "name_exists"
            elif not url.lower().startswith(allowed):
                errors[CONF_URL] = "invalid_url"
            elif not user_input[CONF_CREDIT].strip():
                errors[CONF_CREDIT] = "credit_required"
            else:
                data = {CONF_KIND: kind, CONF_URL: url, CONF_CREDIT: user_input[CONF_CREDIT].strip()}
                if reconf:
                    return self.async_update_and_abort(entry, reconf, title=name, data=data)
                return self.async_create_entry(title=name, data=data)
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default=current.get(CONF_NAME, reconf.title if reconf else "")): str,
                vol.Required(CONF_KIND, default=current.get(CONF_KIND, KIND_STILL)): SelectSelector(
                    SelectSelectorConfig(options=[KIND_STILL, KIND_STREAM], translation_key="camera_kind", mode=SelectSelectorMode.DROPDOWN)
                ),
                vol.Required(CONF_URL, default=current.get(CONF_URL, "")): str,
                vol.Required(CONF_CREDIT, default=current.get(CONF_CREDIT, "")): str,
            }
        )
        return self.async_show_form(step_id=step_id, data_schema=schema, errors=errors)
