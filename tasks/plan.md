# Implementation Plan: NO Weather & Road Conditions (HA custom integration)

## Overview
HACS custom integration `no_road_weather` for Home Assistant, Norway only. Combines MET Norway (Locationforecast, Nowcast, MetAlerts), Statens vegvesen open OGC services (WFS: Datex-derived situations, weather, webcams, travel times; Vegvær road-condition forecasts; NVDB), and A→B travel time (open routing engine + situation overlay). Places and routes are stored per HA `person`.

## Architecture Decisions
- **HACS custom integration** (`custom_components/no_road_weather/`), config flow + options flow, no YAML. Custom Lovelace card out of scope for v1.
- **One DataUpdateCoordinator per data source** (forecast, nowcast, alerts, situations, road-weather, webcams, routes): different intervals, isolated failures. HA's shared `aiohttp` session.
- **Vegvesen: OGC WFS first, no registration.** Base `https://ogckart-sn1.atlas.vegvesen.no/`: `datex_3_1` (Situation, TravelTimeData, WeatherData, CcTv/CcTvStatus), `vegvar_1_0` (road weather + forecasts of weather and road conditions), `nvdb_2_0` (road attributes, optional). Server-side bbox filtering, so no large XML parsing. Layer names and real-time behaviour are unverified until T1.
- **Raw Datex II = optional later backend** (user has requested credentials). Only added if WFS proves insufficient (freshness, missing closures). Behind the same internal interface, so no entity changes.
- **MET Norway**: `locationforecast/2.0/complete` (forecast, `altitude` param), `nowcast/2.0` (2 h, 5 min, radar precip, Nordic), `metalerts/2.0` (warnings by lat/lon). Optional: `sunrise/3.0`, Frost observations (terms unread).
- **Routing**: two providers returning one normalised route: **OpenRouteService (default, user's own free API key, 10-min cache to protect quota)** and OSRM-compatible with configurable base URL (public demo is testing only). User has no self-hosted server; registered at openrouteservice. Route geometry → corridor → situations on the route → delay = base duration + penalties. Labelled *estimate*.
- **Per-user model**: places/routes as config subentries keyed to a `person`; origin may be the person's device_tracker. Ad-hoc `no_road_weather.estimate_trip` service with response.
- **Entities**: `weather` per place; sensors (situations, road weather, road-condition forecast, alerts, route duration/delay/distance); `binary_sensor` (closure nearby / on route, active warning); `camera` per webcam.
- **HA-independent API layer** (`api/` subpackage, no `homeassistant` imports) so a small dev web server (`tools/devserver`, aiohttp) can exercise every source before HA is involved.
- **Testing**: `pytest-homeassistant-custom-component`, recorded fixtures, no live calls in CI.
- **Overlap**: HA core already has `met`; don't duplicate its basic weather entity beyond what road context needs.

## Compliance Requirements (each has an acceptance test or doc check)
**Statens vegvesen (open data, Norwegian licence; Datex terms)**
- Credit "Data fra Statens vegvesen" in README, integration docs, and entity attribution (`attribution` attribute) on every Vegvesen-derived entity.
- Do not distort information; pass descriptions through as published.
- **Never translate Norwegian messages.** Show Datex/Vegvesen text verbatim. Translating only our own UI strings (nb/en) is fine; if building text from Datex *codes*, use an own code→Norwegian table.
- **Datex credentials are confidential:** each user enters their own; stored in the config entry only; never bundled, logged, shown in diagnostics (redact), or shared.
- If re-publishing in Datex format, always name Statens vegvesen as source.
**MET Norway (CC BY 4.0)**
- User-Agent identifies the app with the repo URL (no personal email); gzip, HTTPS.
- Coordinates truncated to 4 decimals; honour `Expires` / `If-Modified-Since`; no HEAD+GET.
- < 20 req/s; random offset, never on the hour; MetAlerts poll ≥ 10 min; download each CAP once.
- Attribution to MET Norway; don't use "Yr"/"NRK"/MET logos in names.
- Note in README that MET logs IP and coordinates.

## Task List
Tracked in `tasks/todo.md`.

## Risks and Mitigations
| Risk | Impact | Mitigation |
|------|--------|------------|
| WFS layers differ from expectation (no closures, stale data, bad update interval) | High | T1 spike measures it; raw Datex backend as fallback (T15) |
| Datex credentials delayed | Low now | WFS-first removes the blocker |
| Norwegian-only messages shown to English users | Low | Intentional; document it |
| Routing delay estimate crude | Med | Label estimate; swappable client |
| MET ToS breach (UA, precision, rate) | Med | Central client wrapper with tests for each rule |
| Open-data schema changes | Low | Fixtures + defensive parsing + redacting diagnostics |
| Ferries/mountain passes/convoy driving | Med | Surface as situations; v2 for special handling |

## Open Questions
- Wanted extras not yet in scope: commute-closure notifications, "leave at X" suggestion, NVE Varsom avalanche/flood warnings, winter-tyre rules, EV charging on route.
- Add Frost observations for observed weather? Need to read its terms first.
