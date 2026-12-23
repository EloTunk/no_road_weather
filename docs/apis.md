# API findings (T1 spike, 2026-12-18)

Fixtures in `tests/fixtures/` (`wfs.*`, `met.*`, `osrm.*`; `*.headers` hold the HTTP headers). Re-create with `scripts/spike.sh`.

## Statens vegvesen OGC (no registration, no auth)
Base: `https://ogckart-sn1.atlas.vegvesen.no/<service>/ows`. Required credit: **"Data fra Statens vegvesen"**. Norwegian text is shown verbatim, never translated.

Query pattern (WFS 2.0.0, GeoJSON, WGS84 output as **lon,lat**):
`?service=WFS&version=2.0.0&request=GetFeature&outputFormat=application/json&typeNames=datex_3_1:SituationSimple_v2&bbox=<lonMin>,<latMin>,<lonMax>,<latMax>,EPSG:4326`
- Axis order: `EPSG:4326` in the bbox is lon,lat. The `urn:ogc:def:crs:EPSG::4326` form would be lat,lon (not tested).
- Response includes `numberMatched`, `numberReturned`, `timeStamp`. Gzip works. `count=` limits results.
- An empty bbox result is `HTTP 200` with `features: []` (not an error).

| Layer | Content | Findings |
|---|---|---|
| `datex_3_1:SituationSimple_v2` | Traffic messages | Lines/points. Northern Norway: 112 situations, 11 with `ACTIVE=1`. Check `ACTIVE`, `START_TIME`, `END_TIME` (the rest are scheduled/expired). `DESCRIPTION` is Norwegian, sub-messages joined by `\|`. |
| (same) closures | | `ROAD_OR_CARRIAGEWAY_OR_LANE_MANAGEMENT_TYPE` has `roadClosed` (7), `intermittentShortTermClosures` (2), `closedPermanentlyForTheWinter` (1), `narrowLanes`, `useOfSpecifiedLanesOrCarriagewaysAllowed`. `SECONDARY_TYPES` includes `roadClosed`, `followDiversionSigns` (detour), `strongWinds`, `damagedRoadSurface`, `temporaryTrafficLights`. `SEVERITY`: none/low/high/highest/unknown. Closure ⇒ **yes, available**. |
| `datex_3_1:CctvSimple_v2` | Webcams | Point, `STILL_IMAGE_URL` (`https://kamera.atlas.vegvesen.no/api/images/<id>`), `DESCRIPTION`, `ORIENTATION_DESCRIPTION`, `ROAD_NUMBER`. 926 nationally, 9 around Tromsø. `CctvStatus` has availability. |
| `datex_3_1:WeatherSimple_v2` | Road weather stations | Point; `AIR_TEMPERATURE`, `ROAD_SURFACE_TEMPERATURE`, `WIND_SPEED`, `PRECIPITATION_*`, `MEASUREMENT_TIME`. 474 nationally; many fields null per station. Updated every few minutes. |
| `datex_3_1:TravelTimeSimple_v2` | Segment travel times | Only 202 segments nationally (mostly urban south); none around Tromsø. `ACTUAL_TIME`, `EXPECTED_TIME`, `DELAYED_TIME/PERCENT`, `TRAFFIC_STATUS_VALUE`. Not a general delay source; use as a bonus where present. |
| `datex_3_1:ForecastPointSimple_v2` | Forecast points | 50 around Tromsø; not analysed. |
| `vegvar_1_0:vv_road_prognosis_V2` | Road-condition forecast per segment | 2.9 M rows nationally; **always use bbox**. Native CRS EPSG:25833 (bbox in 4326 works, geometry returned in 25833, so reproject). ~1100 rows for a 1 km bbox = segments × hourly steps (about 24 h ahead). Fields: `ROAD_CONDITION`, `ROAD_TEMPERATURE`, `SLIP_RISK`, `SNOW_*`, `RAIN_*`, `FORECAST_TIME`. |
| `nvdb_2_0` | Road database | Capabilities fetched; not analysed. Optional. |

Update frequency (from timestamps): situations changed within the hour, weather and travel time within minutes. Not formally documented.

## MET Norway (requires User-Agent; all checked with a generic UA)
- `locationforecast/2.0/complete`: works. `Expires` ≈ +30 min. `altitude` param used.
- `nowcast/2.0/complete`: works, `radar_coverage: ok` at Tromsø; `Expires` ≈ +3 min.
- `metalerts/2.0/current.json?lat=&lon=`: works; empty feature list today; `Expires` ≈ +2 min (ToS: poll no more than every 10 min).
- Not tested: Sunrise, Frost.

## Routing demo
`router.project-osrm.org/route/v1/driving/lon,lat;lon,lat?overview=...&geometries=geojson`: works (Tromsø centre → airport 10.7 km, 1828 s). Demo server only; a configurable base URL is required.

## Verdict
- **Raw Datex II is not needed for v1.** Closures, detours, webcams, weather, and travel times are all reachable through WFS without credentials. T17 stays conditional (e.g. if users want push or full DATEX payloads).
- Travel-time delay estimate must rely on situations on the route (and the Vegvær prognosis), not on the TravelTime layer.
- Spike script axis order is fixed in the findings above; `scripts/spike.sh` still uses lat,lon (fix in T6).

## OpenRouteService host change (found 2026-12-18)
`api.openrouteservice.org` was deprecated on 2026-04-28 and shut down (a user's Home Assistant got `410 Gone` from `/v2/directions/driving-car/geojson`). Per HeiGIT's announcement the replacement is `https://api.heigit.org/openrouteservice/v2/directions/{profile}/geojson`; existing API keys work there and the request/response format is stated to be unchanged. The announcement does not say how the key is sent; the client keeps the `Authorization: <key>` header. Not yet confirmed against the live service.

## Windy Webcams API v3 (read from their docs 2026-12-18; never called, no key)
`GET https://api.windy.com/webcams/api/v3/webcams?nearby=lat,lon,radiusKm&include=images,location,urls&limit=..` with header `X-WINDY-API-KEY`. Max radius 250 km, limit 50. Free-tier image links expire after ~10 min (pricing page says 15), only small sizes; free-tier size names beyond `icon` are unconfirmed (the parser prefers `preview`, `thumbnail`, `icon`, then any URL). Terms: show "Webcams provided by windy.com", link images to `urls.detail`, no stretching, no key sharing, no intensive automated polling. Not stated: numeric quota, caching, server-side fetching. The fixture `tests/fixtures/windy.nearby.synthetic.json` is hand-written from the documented shape, not a recording.

## Vegvesen image service (checked 2026-12-18)
`https://kamera.atlas.vegvesen.no/api/images/{cameraCode}` (spec at `/v3/api-docs`) returned HTTP 500 with an empty body for every camera, including nonexistent codes, from two machines.

## NVDB speed limits (implemented, v0.0.7)

- `GET https://nvdbapiles.atlas.vegvesen.no/vegobjekter/api/v4/vegobjekter/105?kartutsnitt=minlon,minlat,maxlon,maxlat&inkluder=egenskaper,geometri&srid=4326&geometritoleranse=5&antall=800`, headers `User-Agent` and `X-Client`. Verified 2026-12-23 from the dev machine; no key. `/vegobjekttyper/105` answers 404 in v4, not needed.
- Property 2021 is the limit in km/h. With `srid=4326` the WKT geometry is **lat lon z** (axis order is lat first). 800 objects a page; the answer carries `metadata.neste.href` for the next page (we follow up to 5).
- Matching: route vertices are matched to limit lines densified to 10 m within 25 m; unmatched stretches use ORS's own average speed; below 80 % coverage the ORS time is kept.
- Fixture `tests/fixtures/nvdb.speedlimits.tromso.json` is a trimmed real recording (first page only).

## Address search (implemented, verified 2026-12-23)

- `GET https://ws.geonorge.no/adresser/v1/sok?sok=...&treffPerSide=5` (Kartverket, open, CC BY 4.0). Read `adresser[].adressetekst, postnummer, poststed, representasjonspunkt{lat,lon}`. Fixture `geonorge.adresser.tromso.json` is a trimmed real recording.
