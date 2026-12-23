"""Constants shared by the integration and the API layer."""

DOMAIN = "no_road_weather"
VERSION = "0.0.6"
# Repo URL, no personal data (MET requires an identifying User-Agent).
USER_AGENT = f"no_road_weather/{VERSION} github.com/EloTunk/no_road_weather"
ATTRIBUTION_VEGVESEN = "Data fra Statens vegvesen"
ATTRIBUTION_MET = "Weather data from MET Norway (CC BY 4.0)"

CONF_LATITUDE = "latitude"
CONF_LONGITUDE = "longitude"
CONF_PERSON = "person"
CONF_RADIUS_KM = "radius_km"
SUBENTRY_PLACE = "place"
DEFAULT_RADIUS_KM = 10
MAX_CAMERAS = 5
MAX_LIST_ATTR = 10  # keep state attributes small (recorder limit is 16 KB)

CONF_PROVIDER = "provider"
CONF_ORS_KEY = "ors_api_key"
CONF_OSRM_URL = "osrm_url"
PROVIDER_ORS, PROVIDER_OSRM = "ors", "osrm"
SUBENTRY_ROUTE = "route"
CONF_ORIGIN_PLACE = "origin_place"
CONF_ORIGIN_ENTITY = "origin_entity"
CONF_DESTINATION = "destination"
CONF_VIA_PLACE = "via_place"
CONF_PREFERENCE = "preference"
CONF_BASEMAP = "basemap"
PREFERENCES = ("fastest", "recommended", "shortest")

CONF_WINDY_KEY = "windy_api_key"
SUBENTRY_CAMERA = "camera"
CONF_KIND = "kind"
CONF_URL = "url"
CONF_CREDIT = "credit"
KIND_STILL, KIND_STREAM = "still", "stream"
MAX_WINDY_CAMERAS = 5
