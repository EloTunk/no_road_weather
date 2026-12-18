"""Windy Webcams API v3 (api.windy.com/webcams). Needs the user's own key, sent in a header only.

Terms (read 2026-12-18): show "Webcams provided by windy.com" visibly, link images to the webcam's detail page, use only API-provided
image URLs at original or smaller size, no intensive automated polling, never share the key. Free-tier image URLs expire after ~10 min.
"""

from .geo import distance_km, trunc4

BASE = "https://api.windy.com/webcams/api/v3"
ATTRIBUTION = "Webcams provided by windy.com"
MAX_RADIUS_KM = 250  # API limit
SIZE_PREFERENCE = ("preview", "thumbnail", "icon")  # free tier returns only small sizes; names beyond 'icon' are unconfirmed


class WindyClient:
    def __init__(self, session, user_agent: str, api_key: str, base: str = BASE):
        if not api_key:
            raise ValueError("Windy needs an API key")
        self._s, self._ua, self._key, self._base = session, user_agent, api_key, base.rstrip("/")

    async def nearby(self, lat: float, lon: float, radius_km: float, limit: int = 10) -> dict:
        params = {
            "nearby": f"{trunc4(lat):.4f},{trunc4(lon):.4f},{min(max(round(radius_km), 1), MAX_RADIUS_KM)}",
            "include": "images,location,urls",
            "limit": str(min(limit, 50)),
            "lang": "en",
        }
        headers = {"User-Agent": self._ua, "X-WINDY-API-KEY": self._key}
        async with self._s.get(f"{self._base}/webcams", params=params, headers=headers) as r:
            if r.status in (401, 403):
                raise PermissionError("Windy rejected the API key")
            if r.status == 429:
                raise RuntimeError("Windy rate limit reached")
            if r.status >= 400:
                raise RuntimeError(f"Windy HTTP {r.status}")
            return await r.json(content_type=None)


def _image_url(images: dict | None) -> str | None:
    cur = (images or {}).get("current") or {}
    for name in SIZE_PREFERENCE:
        if isinstance(cur.get(name), str):
            return cur[name]
    return next((v for v in cur.values() if isinstance(v, str)), None)


def parse_windy(js: dict, lat: float, lon: float) -> list[dict]:
    out = []
    for w in js.get("webcams", []):
        url = _image_url(w.get("images"))
        loc = w.get("location") or {}
        if not url or "webcamId" not in w:
            continue
        geom = {"type": "Point", "coordinates": [loc["longitude"], loc["latitude"]]} if "latitude" in loc and "longitude" in loc else None
        out.append(
            {
                "id": str(w["webcamId"]),
                "name": w.get("title") or f"Webcam {w['webcamId']}",
                "city": loc.get("city"),
                "image_url": url,
                "detail_url": (w.get("urls") or {}).get("detail"),
                "updated": w.get("lastUpdatedOn"),
                "distance_km": distance_km(lat, lon, geom),
            }
        )
    return sorted(out, key=lambda c: c["distance_km"] if c["distance_km"] is not None else 1e9)
