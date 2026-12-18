#!/usr/bin/env bash
# T1 spike: save raw API responses as fixtures. Run from repo root. Read-only GETs.
set -u
OUT=tests/fixtures; mkdir -p "$OUT"
UA="no-road-weather-spike/0.1 github.com/EloTunk/no_road_weather" 
OGC=https://ogckart-sn1.atlas.vegvesen.no
LAT=69.6492 LON=18.9553            # Tromsø
get() { # name url
  printf '%-28s ' "$1"; curl -sS -m 40 -H "User-Agent: $UA" -H "Accept-Encoding: gzip" --compressed \
    -D "$OUT/$1.headers" -o "$OUT/$1.body" -w '%{http_code} %{content_type} %{size_download}B\n' "$2" || echo FAIL
}
for s in datex_3_1 vegvar_1_0 nvdb_2_0; do
  get "$s.caps" "$OGC/$s/ows?service=WFS&request=GetCapabilities"
done
# Feature type names come from the capabilities; list them, then query by bbox (~10 km) per type.
for s in datex_3_1 vegvar_1_0; do
  grep -o '<Name>[^<]*</Name>' "$OUT/$s.caps.body" | sed 's/<[^>]*>//g' | sort -u > "$OUT/$s.types.txt"
  echo "$s types:"; cat "$OUT/$s.types.txt"
done
# Simple numeric bbox (lon/lat, EPSG:4326 axis order per WFS 2.0: lat,lon — try both if empty)
B1="18.85,69.60,19.05,69.70"; B2="69.60,18.85,69.70,19.05"
for s in datex_3_1 vegvar_1_0; do
  while read -r t; do
    [ -z "$t" ] && continue; n=$(echo "$t" | tr ':/ ' '___')
    get "$s.$n" "$OGC/$s/ows?service=WFS&version=2.0.0&request=GetFeature&typeNames=$t&count=20&outputFormat=application/json&srsName=EPSG:4326&bbox=$B2,EPSG:4326"
  done < "$OUT/$s.types.txt"
done
# MET Norway
get met.locationforecast "https://api.met.no/weatherapi/locationforecast/2.0/complete?lat=69.6492&lon=18.9553&altitude=10"
get met.nowcast          "https://api.met.no/weatherapi/nowcast/2.0/complete?lat=69.6492&lon=18.9553&altitude=10"
get met.metalerts        "https://api.met.no/weatherapi/metalerts/2.0/current.json?lat=69.6492&lon=18.9553"
# Routing demo (not for production)
get osrm.route "https://router.project-osrm.org/route/v1/driving/18.9553,69.6492;19.2273,69.6804?overview=simplified&geometries=geojson"
echo "Done. Headers (Expires, Last-Modified) are in $OUT/*.headers"
