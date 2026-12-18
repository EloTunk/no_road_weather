# Task List: no_road_weather

Sizes: XS=1 file, S=1-2, M=3-5. Verify for all code tasks: `pytest tests/ -q` + `ruff check .`.

## Phase 0: Spike
- [x] **T1 (S) API spike (done, see docs/apis.md) + fixtures.** Call WFS GetCapabilities for `datex_3_1`, `vegvar_1_0`, `nvdb_2_0`; query Situation, WeatherData, CcTv, TravelTimeData near Tromsø and one mountain pass; call Locationforecast, Nowcast, MetAlerts, Valhalla/OSRM. Save trimmed fixtures; write `docs/apis.md` (layer names, output formats, auth, update intervals, whether closures/detours appear, licences). *Accept:* each source has a fixture and a verdict "usable / not usable"; decision recorded whether raw Datex is needed.

## Phase 1: Foundation + weather (first working slice)
- [x] **T2 (S) Scaffold (done; CI workflow written but not yet run on GitHub).** `manifest.json`, `hacs.json`, `const.py` (attributions), `__init__.py`, test harness, ruff, CI. *Accept:* loads in dev HA.
- [x] **T3 (M) Config flow with a Place (subentries; tested).** Name + lat/lon (default HA home), optional `person`. *Accept:* add/remove from UI; validation tests.
- [x] **T4 (M) MET client wrapper + Locationforecast `weather` entity (hourly+daily forecasts; tested).**
- [x] **T5 (S) Nowcast (current values + 2 sensors; tested).**
### Checkpoint 1
- [ ] Tests green; forecast + nowcast visible in real HA; user reviews.

## Phase 2: Vegvesen road data (WFS)
- [x] **T6 (M) Vegvesen WFS client (tested; scripts/spike.sh bbox order still wrong).**
- [x] **T7 (M) Situations near a place (sensor + closure binary_sensor; tested).**
- [x] **T8 (S) Road weather + road-condition forecast sensors (tested).**
- [x] **T9 (M) Webcams (tested).**
- [x] **T10 (S) MetAlerts (binary_sensor; alert property names unverified, fixture empty).**
- [x] **T10b (M) Dev web interface** (`tools/devserver/`, aiohttp, no Home Assistant needed). A page where you enter lat/lon (or pick a place) and it shows forecast, nowcast, alerts, situations (closures highlighted), road weather, road-condition forecast, and webcam images, with raw JSON links. Requires the API clients to live in an HA-independent package (`custom_components/no_road_weather/api/`, no `homeassistant` imports). Extended after Phase 3 with a route form (A→B, duration, delay, situations on route). *Accept:* `python -m tools.devserver` serves on localhost; each panel renders from live data and from fixtures (`--offline`); a test loads every page offline.
### Checkpoint 2
- [ ] One place shows forecast, nowcast, observed road weather, situations, alerts, cameras on a stock dashboard.

## Phase 3: Routes
- [x] **T11 (M) Routing client (OSRM + OpenRouteService; ORS only tested against a hand-written fixture).** Configurable base URL; duration, distance, geometry. *Accept:* fixture tests; errors handled.
- [x] **T12 (M) Saved routes per person.** Config subentry; origin = place or person tracker. *Accept:* routes under the right person.
- [x] **T13 (M) Route delay overlay.** Situations intersecting corridor → delay estimate; sensors + closure binary_sensor. *Accept:* closure on fixture route flagged; labelled estimate.
- [x] **T14a (S) Route form in dev web interface.** *Accept:* A→B in the browser shows the same numbers as the entities.
- [x] **T14 (S) `estimate_trip` service** (ad-hoc A→B, returns response). *Accept:* schema + service test.
### Checkpoint 3
- [ ] Commute route works end-to-end in real HA.

## Phase 4: Along route + release
- [x] **T15 (M) Weather along route (sensor 'Weather at arrival' + attributes; tested)/destination.** Sample points, Yr at expected passing time; alerts on route. *Accept:* per-sample attrs; caching by truncated coords.
- [x] **T16 (S) Diagnostics (credentials redacted), translations of own UI (nb, en), README with attributions + MET privacy note.**
- [ ] **T17 (M, conditional) Raw Datex II backend + credentials/reauth flow.** Only if T1 shows WFS insufficient. *Accept:* credentials never logged/diagnosed; same entities fed.
### Checkpoint 4 (release)
- [ ] HACS validation + hassfest pass; fresh-install walkthrough; compliance list in plan.md ticked; user sign-off.

## Parallelizable
After T1+T2: MET track (T3-T5, T10) and Vegvesen track (T6-T9) are independent. T11 can start after T1.
