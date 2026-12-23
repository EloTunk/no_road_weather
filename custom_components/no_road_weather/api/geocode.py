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
