"""Kartverket background tiles (WMTS, Web Mercator) for the route map.

Terms (https://www.kartverket.no/en/api-and-data/terms-of-use): CC BY 4.0, credit "(c) Kartverket". Zoom 12-20 of the cache services
contains Geovekst data that may not be copied or reused without permission, so tiles are only fetched to draw one image on demand, are not
stored, and MAX_ZOOM can be lowered to 11 to stay clear of that range.
"""

import asyncio
import math

URL = "https://cache.kartverket.no/v1/wmts/1.0.0/topograatone/default/webmercator/{z}/{y}/{x}.png"  # WMTS order: zoom/row/column
TILE = 256
MAX_ZOOM = 13
ATTRIBUTION = "Map: (c) Kartverket"


def world(lon: float, lat: float, z: float) -> tuple[float, float]:
    """lon/lat -> Web Mercator pixel coordinates at zoom z."""
    n = TILE * 2**z
    return (lon + 180) / 360 * n, (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n


def needed(ox: float, oy: float, w: int, h: int, z: int, top: int = 0) -> list[tuple[int, int]]:
    """Tile (x, y) indexes covering the view whose top-left world pixel is (ox, oy)."""
    n = 2**z
    xs = range(math.floor(ox / TILE), math.floor((ox + w) / TILE) + 1)
    ys = range(math.floor((oy + top) / TILE), math.floor((oy + h) / TILE) + 1)
    return [(x, y) for x in xs for y in ys if 0 <= x < n and 0 <= y < n]


async def fetch(session, user_agent: str, z: int, coords: list[tuple[int, int]]) -> dict[tuple[int, int], bytes]:
    """Missing or failing tiles are left out; the map then simply has a blank patch there."""
    sem = asyncio.Semaphore(6)

    async def one(x: int, y: int):
        async with sem:
            try:
                async with asyncio.timeout(10), session.get(URL.format(z=z, x=x, y=y), headers={"User-Agent": user_agent}) as r:
                    if r.status == 200:
                        return (x, y), await r.read()
            except (TimeoutError, OSError, ValueError):  # aiohttp.ClientError is an OSError
                pass
        return None

    return dict(r for r in await asyncio.gather(*(one(x, y) for x, y in coords)) if r)
