import json
from unittest.mock import patch

import pytest
from fakes import FakeResponse, FakeSession
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from loader import FIXTURES
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.no_road_weather.const import DOMAIN, SUBENTRY_PLACE, SUBENTRY_ROUTE

HOME = {"latitude": 69.6492, "longitude": 18.9553, "radius_km": 10, "person": None}
WORK = {"latitude": 69.6804, "longitude": 19.2273, "radius_km": 10, "person": None}


def _entry(data=None, routes=True, extra=()):
    subs = [
        ConfigSubentryData(subentry_type=SUBENTRY_PLACE, title="Home", unique_id=None, data=HOME, subentry_id="home"),
        ConfigSubentryData(subentry_type=SUBENTRY_PLACE, title="Work", unique_id=None, data=WORK, subentry_id="work"),
    ]
    if routes:
        subs.append(
            ConfigSubentryData(
                subentry_type=SUBENTRY_ROUTE,
                title="Commute",
                unique_id=None,
                data={"origin_place": "home", "origin_entity": None, "destination": "work", "person": None},
                subentry_id="commute",
            )
        )
    subs += list(extra)
    return MockConfigEntry(domain=DOMAIN, data=data if data is not None else {"provider": "ors", "ors_api_key": "k"}, subentries_data=subs)


async def _load(hass, entry, session=None):
    entry.add_to_hass(hass)
    session = session or FakeSession()
    with patch("custom_components.no_road_weather.async_get_clientsession", return_value=session):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return session


class ClosureOnRoute(FakeSession):
    """Serves an active closure located on the fixture route."""

    def get(self, url, params=None, headers=None):
        r = super().get(url, params, headers)
        if "SituationSimple" in (params or {}).get("typeNames", ""):
            fc = json.loads((FIXTURES / "wfs.SituationSimple_v2.nord.json").read_text())
            f = next(
                f for f in fc["features"] if f["properties"].get("SECONDARY_TYPES") == "roadClosed" or "roadClosed" in str(f["properties"])
            )
            route = json.loads((FIXTURES / "ors.route.synthetic.json").read_text())["features"][0]["geometry"]["coordinates"]
            f["geometry"] = {"type": "Point", "coordinates": route[len(route) // 2]}
            f["properties"]["ACTIVE"] = 1
            return FakeResponse(json.dumps({"type": "FeatureCollection", "features": [f]}).encode(), headers=r.headers)
        return r


async def test_route_entities(hass):
    session = await _load(hass, _entry())
    dur = hass.states.get("sensor.commute_travel_time_estimate")
    assert float(dur.state) > 0 and "estimate" in dur.attributes["note"]
    assert "Statens vegvesen" in dur.attributes["attribution"] and "MET Norway" in dur.attributes["attribution"]
    assert float(hass.states.get("sensor.commute_distance").state) > 0
    assert hass.states.get("sensor.commute_estimated_delay").state != "unavailable"
    arrival = hass.states.get("sensor.commute_weather_at_arrival")
    assert arrival.state != "unavailable" and len(arrival.attributes["along_route"]) == 5
    assert hass.states.get("binary_sensor.commute_route_blocked").state in ("on", "off")
    ors = [c for c in session.calls if "v2/directions" in c[0]]
    assert len(ors) == 2 and all(c[2]["Authorization"] == "k" for c in ors)  # route + alternatives; key sent in header only


async def test_closure_blocks_route(hass):
    await _load(hass, _entry(), ClosureOnRoute())
    b = hass.states.get("binary_sensor.commute_route_blocked")
    assert b.state == "on" and b.attributes["closures"]
    assert hass.states.get("sensor.commute_travel_time_estimate").attributes["situations_on_route"] >= 1


async def test_routes_skipped_without_provider(hass):
    await _load(hass, _entry(data={}))
    assert hass.states.get("sensor.commute_travel_time_estimate") is None
    assert hass.states.get("weather.home") is not None  # places still work


async def test_routing_failure_only_affects_route(hass):
    class NoRoute(FakeSession):
        def get(self, url, params=None, headers=None):
            r = super().get(url, params, headers)
            if "v2/directions" in url:
                r.status = 403
            return r

    await _load(hass, _entry(), NoRoute())
    assert hass.states.get("sensor.commute_travel_time_estimate").state == "unavailable"
    assert hass.states.get("weather.home").state != "unavailable"


async def test_estimate_trip_service(hass):
    await _load(hass, _entry())
    out = await hass.services.async_call(
        DOMAIN,
        "estimate_trip",
        {"origin": {"latitude": 69.6492, "longitude": 18.9553}, "destination": {"latitude": 69.6804, "longitude": 19.2273}},
        blocking=True,
        return_response=True,
    )
    assert out["estimate"]["base_duration_s"] > 0 and len(out["weather_along_route"]) == 5
    assert "Data fra Statens vegvesen" in out["attribution"]


async def test_estimate_trip_without_provider(hass):
    await _load(hass, _entry(data={}, routes=False))
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "estimate_trip",
            {"origin": {"latitude": 69.6, "longitude": 18.9}, "destination": {"latitude": 69.7, "longitude": 19.2}},
            blocking=True,
            return_response=True,
        )


async def _route_flow(hass, entry, **data):
    r = await hass.config_entries.subentries.async_init((entry.entry_id, SUBENTRY_ROUTE), context={"source": "user"})
    if r["type"] is FlowResultType.ABORT:
        return r
    return await hass.config_entries.subentries.async_configure(r["flow_id"], {"name": "Trip"} | data)


async def test_route_flow_validation_and_create(hass):
    entry = _entry(routes=False)
    await _load(hass, entry)
    assert (await _route_flow(hass, entry, destination="work"))["errors"] == {"base": "one_origin"}
    assert (await _route_flow(hass, entry, origin_place="home", origin_entity="person.a", destination="work"))["errors"] == {
        "base": "one_origin"
    }
    assert (await _route_flow(hass, entry, origin_place="work", destination="work"))["errors"] == {"base": "same_place"}
    ok = await _route_flow(hass, entry, origin_entity="person.knut", destination="work")
    assert ok["type"] is FlowResultType.CREATE_ENTRY
    sub = next(s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_ROUTE)
    assert sub.data["origin_entity"] == "person.knut" and sub.data["destination"] == "work"


async def test_route_without_any_saved_place_from_map_point_and_address(hass):
    entry = MockConfigEntry(domain=DOMAIN, data={"provider": "ors", "ors_api_key": "k"})
    with patch("custom_components.no_road_weather.config_flow.async_get_clientsession", return_value=FakeSession()):
        await _load(hass, entry)
        # no places are saved: the form is still offered, and map point + address are enough
        r = await _route_flow(
            hass, entry, origin_location={"latitude": 69.65, "longitude": 18.96}, destination_address="Storgata 1, Tromsø"
        )
    assert r["type"] is FlowResultType.CREATE_ENTRY
    d = next(s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_ROUTE).data
    assert d["origin_point"]["latitude"] == 69.65 and d["destination_point"]["label"].startswith("Storgata 1")
    assert d["destination"] is None and d["origin_place"] is None


async def test_route_flow_point_validation(hass):
    entry = _entry(routes=False)
    with patch("custom_components.no_road_weather.config_flow.async_get_clientsession", return_value=FakeSession()):
        await _load(hass, entry)
        oslo = {"latitude": 40.0, "longitude": 3.0}
        assert (await _route_flow(hass, entry, origin_location=oslo, destination="work"))["errors"] == {"origin_location": "not_in_norway"}
        assert (await _route_flow(hass, entry, origin_place="home"))["errors"] == {"base": "one_destination"}
        both = await _route_flow(hass, entry, origin_place="home", destination="work", destination_address="Storgata 1")
        assert both["errors"] == {"base": "one_destination"}


async def test_route_flow_unknown_address(hass):
    class NoHit(FakeSession):
        def get(self, url, params=None, headers=None):
            return FakeResponse(b'{"adresser": []}') if "geonorge" in url else super().get(url, params, headers)

    entry = _entry(routes=False)
    with patch("custom_components.no_road_weather.config_flow.async_get_clientsession", return_value=NoHit()):
        await _load(hass, entry)
        r = await _route_flow(hass, entry, origin_place="home", destination_address="Nowhere 99")
    assert r["errors"] == {"destination_address": "address_not_found"}


async def test_saved_route_with_points_runs(hass):
    sub = ConfigSubentryData(
        subentry_type=SUBENTRY_ROUTE,
        title="Pts",
        unique_id=None,
        data={
            "origin_point": {"latitude": 69.65, "longitude": 18.96, "label": "Start pt"},
            "destination_point": {"latitude": 69.68, "longitude": 19.22, "label": "Storgata 1, 9008 TROMSØ"},
        },
        subentry_id="pts",
    )
    await _load(hass, _entry(routes=False, extra=[sub]))
    assert hass.states.get("sensor.pts_travel_time_estimate").state != "unavailable"


def _live(entity, person=None):
    return ConfigSubentryData(
        subentry_type=SUBENTRY_ROUTE,
        title="Live",
        unique_id=None,
        data={"origin_place": None, "origin_entity": entity, "destination": "work", "person": person},
        subentry_id="live",
    )


async def test_route_origin_from_person_position(hass):
    hass.states.async_set("person.knut", "home", {"latitude": 69.65, "longitude": 18.96})
    session = await _load(hass, _entry(routes=False, extra=[_live("person.knut", "person.knut")]))
    assert hass.states.get("sensor.live_travel_time_estimate").state != "unavailable"
    assert len([c for c in session.calls if "v2/directions" in c[0]]) == 2  # route + alternatives


async def test_route_unavailable_when_person_position_unknown(hass):
    await _load(hass, _entry(routes=False, extra=[_live("person.ghost")]))
    assert hass.states.get("sensor.live_travel_time_estimate").state == "unavailable"


async def test_person_without_gps_uses_home_zone(hass):
    hass.states.async_set("zone.home", "0", {"latitude": 69.65, "longitude": 18.96})
    hass.states.async_set("person.knut", "home", {})  # router-based tracker: zone name only
    await _load(hass, _entry(routes=False, extra=[_live("person.knut")]))
    assert hass.states.get("sensor.live_travel_time_estimate").state != "unavailable"


async def test_ors_error_message_is_surfaced(hass, caplog):
    class Snap(FakeSession):
        def get(self, url, params=None, headers=None):
            r = super().get(url, params, headers)
            if "v2/directions" in url:
                r.status, r._b = 404, b'{"error": {"code": 2010, "message": "Could not find routable point within a radius"}}'
            return r

    await _load(hass, _entry(), Snap())
    assert hass.states.get("sensor.commute_travel_time_estimate").state == "unavailable"
    assert "Could not find routable point" in caplog.text


async def test_ors_request_widens_snap_radius(hass):
    session = await _load(hass, _entry())
    assert session.bodies[0]["radiuses"] == [5000, 5000]


async def test_ors_uses_current_host_and_reports_410(hass, caplog):
    session = await _load(hass, _entry())
    url = next(c[0] for c in session.calls if "v2/directions" in c[0])
    assert url == "https://api.heigit.org/openrouteservice/v2/directions/driving-car/geojson"

    class Gone(FakeSession):
        def get(self, url, params=None, headers=None):
            r = super().get(url, params, headers)
            if "v2/directions" in url:
                r.status = 410
            return r

    await _load(hass, _entry(), Gone())
    assert "endpoint has been retired" in caplog.text
