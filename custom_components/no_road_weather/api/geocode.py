"""Address search with Kartverket's open address API (Geonorge). Used once, when a route is saved; the result is stored as coordinates.

Format verified against the live service 2026-12-23. Data CC BY 4.0, credit Kartverket.
"""

BASE = "https://ws.geonorge.no/adresser/v1/sok"


def parse_addresses(js: dict) -> list[dict]:
    out = []
    for a in js.get("adresser", []):
        p = a.get("representasjonspunkt") or {}
        if "lat" in p and "lon" in p:
            label = f"{a.get('adressetekst', '')}, {a.get('postnummer', '')} {a.get('poststed', '')}".strip(" ,")
            out.append({"label": label, "latitude": float(p["lat"]), "longitude": float(p["lon"])})
    return out


async def search(session, user_agent: str, text: str, limit: int = 5) -> list[dict]:
    params = {"sok": text, "treffPerSide": str(limit), "utkoordsys": "4258"}  # 4258 = ETRS89 lat/lon, equal to WGS84 for this use
    async with session.get(BASE, params=params, headers={"User-Agent": user_agent}) as r:
        r.raise_for_status()
        return parse_addresses(await r.json(content_type=None))


async def street_near(session, user_agent: str, lat: float, lon: float, radius_m: int = 500) -> str | None:
    """Name of the street of the nearest address, to tell suggested roads apart; None when nothing is near (tunnels, bridges)."""
    params = {"lat": f"{lat:.5f}", "lon": f"{lon:.5f}", "radius": str(radius_m), "treffPerSide": "1", "utkoordsys": "4258"}
    async with session.get(BASE.replace("/sok", "/punktsok"), params=params, headers={"User-Agent": user_agent}) as r:
        r.raise_for_status()
        hits = (await r.json(content_type=None)).get("adresser") or []
    return hits[0].get("adressenavn") if hits else None
