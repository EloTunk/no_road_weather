# Norway Road & Weather (Home Assistant)

[![Open your Home Assistant instance and open this repository inside the Home Assistant Community Store (HACS).](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=EloTunk&repository=no_road_weather&category=integration)
[![Open your Home Assistant instance and start setting up this integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=no_road_weather)

Custom integration for Home Assistant, **Norway only**. Per place and route you get:

- **Weather** from MET Norway: forecast (hourly, daily), current conditions from the 2-hour radar nowcast, precipitation sensors, and weather warnings (MetAlerts).
- **Road information** from Statens vegvesen: active road messages (closures, detours, roadworks), a "road closure nearby" sensor, road weather stations (road/air temperature), a road-condition forecast (slip risk), and public **webcams**.
- **Travel time** between saved places (or a person's live position), with closures and roadworks on the route, a "route blocked" sensor, and the forecast along the route and at arrival.
- **More webcams:** add cameras you know the address of (still image or live stream) and, optionally, nearby cameras from Windy with your own API key.
- Service `no_road_weather.estimate_trip` for ad-hoc A→B estimates (returns a response).

> The travel time is an **estimate**: the routing provider's normal driving time plus fixed allowances for roadworks/traffic lights on the route. It uses no live traffic. A closure on the route is reported as *Route blocked*; the routing provider does not know about closures, so it does not suggest a detour.

## Install
1. Click the first button above (opens the repository in HACS on your Home Assistant), then **Download** and restart Home Assistant. Without the button: HACS → ⋮ → Custom repositories → add `https://github.com/EloTunk/no_road_weather` (type *Integration*).
2. Click the second button above, or go to Settings → Devices & services → Add integration → **Norway Road & Weather**.
3. Choose a routing provider:
   - **OpenRouteService** (recommended): paste your own free API key (from your HeiGIT/openrouteservice.org account). The integration calls `api.heigit.org`, because the old `api.openrouteservice.org` host was retired in 2026. The key is stored only in the config entry.
   - **OSRM**: your own server URL. The public demo server is for testing only.
4. Optional: paste a Windy Webcams API key (free, from api.windy.com/webcams) in the setup form.
5. On the integration page: **Add place** (name, location, search radius, optional person), then **Add route** (start: saved place *or* a person/tracker, destination: saved place), and **Add webcam** for any camera you know (see below).

## Entities (per place / route)
Place: `weather`, precipitation rate and next 2 h, road messages, closure nearby, weather warning, road surface and station air temperature, road-condition forecast, up to 5 webcams.
Route: travel time, estimated delay, distance, **recommended travel time** (the detour's time when the route is blocked), weather at arrival (attributes: weather along the route), **route blocked** (attributes: closures and detour details), and a **route map** image.

## Route map, detours and notifications
- **Route map:** every route has an `image` entity ("Route map") with a schematic picture: the route, the detour (green), closures (red), roadworks, start/end, scale and a summary line. It is drawn over Kartverket's grey topographic map (*Map background* option on the route, on by default; switch it off for a plain schematic). Credit: © Kartverket (CC BY 4.0). Tiles are fetched only when the picture is drawn and are not stored. Kartverket says zoom levels 12–20 of its tile service contain Geovekst data that may not be copied or reused without permission; this integration only displays it, and `MAX_ZOOM` in `api/tiles.py` can be lowered to 11 if you want to stay clear of that range. Show it with a normal *Picture* card.
- **Detours:** when a closure lies on the route, the integration asks OpenRouteService for a route that avoids the closed stretch (and repeats up to 3 times if the detour runs into another closure). The result shows in *Route blocked* (`detour_status`, `detour_duration_min`, `detour_extra_min`, `detour_distance_km`), in *Recommended travel time*, and on the map. `detour_status` is `found`, `none` (reason in `detour_reason`), `unsupported` (OSRM cannot avoid areas) or `not_needed`. OpenRouteService's free API only supports this for routes up to 150 km; longer ones report `none`. A detour is a computed suggestion, not an official one: check signs and the road situation, especially for mountain passes and ferries.
- **Routes without saving places:** start and destination can each be a saved place, a point you pick on the map, or an address (start can also be a person/tracker). Addresses are looked up once, when you save the route, with Kartverket's open address API (the text you type is sent to `ws.geonorge.no`); only the coordinates and the matched address are stored, and the matched address is shown on the map. Check it, and edit the route if the wrong address was chosen.
- **Speed limits:** travel times are corrected with the real speed limits from Statens vegvesen's road database (NVDB) when they cover at least 80 % of a route, at 85 % of the limit to allow for junctions and queues (a guess, not calibrated). The sensor attribute `speed_source` says `nvdb` or `routing`; `routing_duration_s` always keeps OpenRouteService's own figure. Routes and alternatives are only compared like with like. Free-flow only: no live traffic.
- **Choosing the road:** a route has a *Route preference* (OpenRouteService: fastest, recommended, shortest) and an optional *Pass through* place. When you save a route (OpenRouteService, no pass-through place) a second step lists the roads the service suggests ("Road 1: 16 min, 8.7 km" …). Pick one to make it your normal road, or leave it on *Automatic* to follow the preference. The pick is stored as a point on that road, so it stays put even if the service's own favourite changes; the other roads then become the alternatives and *Better route available* still compares against them. Compare minutes and kilometres with the route map. Alternatively, save a place on the road you prefer (e.g. a bridge or tunnel entrance) and set it as "pass through". Travel times use speed limits, not live traffic.
- **Alternatives:** for routes up to 100 km (OpenRouteService, no pass-through place) the integration also fetches up to 3 other roads, checks each against the active closures and roadworks, and draws them in purple. *Better route available* turns on when your normal route is blocked or another road is at least 3 minutes faster; its attributes give the minutes saved, and *Recommended travel time* lists every alternative. Alternatives are cached for 30 minutes (one extra ORS request per route). Times still come from OpenStreetMap speed limits, not live traffic.
- **Notifications:** use the *Route blocked* sensor as a trigger, or import the blueprint:

  [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2FEloTunk%2Fno_road_weather%2Fmain%2Fblueprints%2Fautomation%2Fno_road_weather%2Froute_blocked_notify.yaml)

  A second blueprint, `better_route_notify.yaml`, gives a heads-up when a better route exists: [![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2FEloTunk%2Fno_road_weather%2Fmain%2Fblueprints%2Fautomation%2Fno_road_weather%2Fbetter_route_notify.yaml)

  Or write it yourself:
  ```yaml
  triggers:
    - trigger: state
      entity_id: binary_sensor.commute_route_blocked
      from: "off"
      to: "on"
  actions:
    - action: notify.mobile_app_phone
      data:
        message: >-
          Route blocked: {{ state_attr('binary_sensor.commute_route_blocked', 'closures') | join('; ') }}.
          {% if is_state_attr('binary_sensor.commute_route_blocked', 'detour_status', 'found') %}
          Detour +{{ state_attr('binary_sensor.commute_route_blocked', 'detour_extra_min') }} min.
          {% endif %}
        data:
          image: /api/image_proxy/image.commute_route_map
  ```

## Webcams
- **Statens vegvesen** road webcams within each place's radius (up to 5).
- **Your own cameras** (*Add webcam*): a still-image URL that refreshes (http/https) or a live stream (rtsp, rtmp or http(s)/HLS). You enter the credit text the camera's owner asks for; it is shown as the entity's attribution. Check the owner's terms before using a camera; addresses containing passwords are hidden in diagnostics.
- **Windy** (optional, your own free API key): up to 5 nearby webcams per place, refreshed about every 8 minutes because Windy's image links expire within minutes. Windy's terms require that their credit is shown ("Webcams provided by windy.com", set as the entity attribution), that images link to the webcam's page (`webcam_page` attribute), that images are not stretched, that the key is not shared, and that automated polling is not intensive. Windy's terms do not say whether a server such as Home Assistant may fetch the images, so use this at your own discretion.

## Data sources and credit
- **Data fra Statens vegvesen** — open data, Norwegian licence. Messages are shown exactly as published (Norwegian) and are never translated or altered.
- Weather data from **MET Norway**, licensed CC BY 4.0. This project is not affiliated with Yr or NRK.
- Routes: OpenRouteService (or your OSRM server), OpenStreetMap data.

## Privacy and limits
- MET and Vegvesen receive your places' coordinates (and your IP address) in requests. Routing providers receive route start/end coordinates; a person-based start sends that person's position to the provider.
- Requests follow MET's terms: identifying User-Agent, coordinates truncated to 4 decimals, no requests before `Expires`, jittered schedules, MetAlerts polled at most every 12 minutes.
- Routes are refreshed about every 10 minutes and cached ~100 m / 10 min to protect the OpenRouteService free quota.
- Webcam set is fixed when the integration loads; reload it to pick up changes.

## Development
```
python -m venv .venv && .venv/bin/pip install -r requirements_test.txt
.venv/bin/pytest -q            # offline tests (recorded fixtures in tests/fixtures)
.venv/bin/ruff check . && .venv/bin/ruff format --check .
python -m tools.devserver --offline      # browser test page, no Home Assistant needed
ORS_API_KEY=... python -m tools.devserver --provider ors   # live
```
`custom_components/no_road_weather/api/` has no Home Assistant imports so it can be exercised on its own. API notes: `docs/apis.md`.

## Licence
MIT, see [LICENSE](LICENSE). The data keeps its own terms: Statens vegvesen open data (credit "Data fra Statens vegvesen") and MET Norway (CC BY 4.0).
