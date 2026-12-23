"""Schematic route map as a PNG (Pillow): route, detour, closures, start/end, scale. No basemap, so no map-tile licence is involved."""

import math
from io import BytesIO

from . import tiles as tiles_mod

BG, GRID = (243, 244, 246), (226, 229, 233)
BLUE, GREEN, RED, ORANGE, DARK = (25, 118, 210), (46, 125, 50), (211, 47, 47), (245, 124, 0), (38, 50, 56)
PURPLE, TEAL = (123, 31, 162), (0, 137, 123)
ROAD_COLORS, ROAD_WIDTHS = (BLUE, PURPLE, TEAL), (14, 9, 5)  # wider first, so roads sharing a stretch stay visible
NICE_M = (100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000, 200000, 500000)


def _lines(geom):
    t, c = geom["type"], geom["coordinates"]
    return [[c, c]] if t == "Point" else [c] if t == "LineString" else list(c) if t == "MultiLineString" else []


def view(
    pts: list, size: tuple[int, int], zoom: float | None = None, integer: bool = True, margin: int = 40, top: int = 90
) -> tuple[float, float, float]:
    """Zoom (a whole number when tiles are drawn) that fits the points, and the world-pixel position of the image's top-left corner."""
    W, H = size
    lat0 = sum(p[1] for p in pts) / len(pts)
    xs = [tiles_mod.world(p[0], p[1], 0) for p in pts]
    min_span = 300 / (40_075_017 * math.cos(math.radians(lat0)))  # a tiny route still gets a useful view
    sx = max(max(x for x, _ in xs) - min(x for x, _ in xs), min_span * tiles_mod.TILE)
    sy = max(max(y for _, y in xs) - min(y for _, y in xs), min_span * tiles_mod.TILE)
    if zoom is None:
        zoom = math.log2(min((W - 2 * margin) / sx, (H - top - margin) / sy) * 0.92)
        zoom = max(0, min(tiles_mod.MAX_ZOOM, math.floor(zoom) if integer else zoom))
    cx = (max(x for x, _ in xs) + min(x for x, _ in xs)) / 2 * 2**zoom
    cy = (max(y for _, y in xs) + min(y for _, y in xs)) / 2 * 2**zoom
    return zoom, cx - W / 2, cy - (top + (H - top) / 2)


def render_route_map(
    title: str,
    subtitle: str,
    route: list,
    detour: list | None = None,
    closures: list[dict] | None = None,
    others: list[dict] | None = None,
    start_label: str = "Start",
    end_label: str = "End",
    size: tuple[int, int] = (900, 620),
    basemap: dict | None = None,
    zoom: int | None = None,
    alternatives: list | None = None,
    numbered: list[dict] | None = None,
) -> bytes:
    from PIL import Image, ImageDraw, ImageFont  # core dependency of Home Assistant

    W, H = size
    margin, top = 40, 90
    closures, others = closures or [], others or []
    alternatives, numbered = alternatives or [], numbered or []
    pts = (
        [p for n in numbered for p in n["geometry"]]
        + [p for p in route]
        + [p for p in (detour or [])]
        + [p for a in alternatives for p in a]
    )
    for g in closures:
        pts += [p for line in _lines(g) for p in line]
    z, ox, oy = view(pts, size, zoom, integer=bool(basemap))
    lat0 = sum(p[1] for p in pts) / len(pts)
    scale = tiles_mod.TILE * 2**z / (40_075_017 * math.cos(math.radians(lat0)))  # pixels per metre at the map's latitude

    def px(p):
        x, y = tiles_mod.world(p[0], p[1], z)
        return (x - ox, y - oy)

    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    f_title, f_sub, f_small = (ImageFont.load_default(size=s) for s in (24, 17, 14))
    step = next((n for n in NICE_M if n * scale >= 80), NICE_M[-1])  # scale-bar length; also the faint grid spacing
    if basemap:
        for (tx, ty), data in basemap.items():
            try:
                img.paste(Image.open(BytesIO(data)).convert("RGB"), (round(tx * tiles_mod.TILE - ox), round(ty * tiles_mod.TILE - oy)))
            except OSError:  # a corrupt tile leaves a blank patch
                continue
    else:
        for i in range(-60, 61):
            g = i * step * scale
            for gx in (W / 2 + g,):
                d.line([(gx, top), (gx, H)], fill=GRID)
            gy = top + (H - top) / 2 + g
            if gy >= top:
                d.line([(0, gy), (W, gy)], fill=GRID)

    def line(coords, color, width):
        xy = [px(p) for p in coords]
        d.line(xy, fill=color, width=width, joint="curve")
        for x, y in (xy[0], xy[-1]):
            d.ellipse((x - width / 2, y - width / 2, x + width / 2, y + width / 2), fill=color)

    for a in alternatives:
        line(a, PURPLE, 6)
    for i, n in enumerate(numbered):
        line(n["geometry"], ROAD_COLORS[i % 3], ROAD_WIDTHS[min(i, 2)])
    if not numbered:
        line(route, BLUE, 8)
    if detour:
        line(detour, GREEN, 8)
    for g in others:
        x, y = px(g["coordinates"] if g["type"] == "Point" else _lines(g)[0][0])
        d.ellipse((x - 6, y - 6, x + 6, y + 6), fill=ORANGE, outline="white")
    for g in closures:
        for ln in _lines(g):
            if len(ln) > 1 and ln[0] != ln[-1]:
                line(ln, RED, 12)
        ln = _lines(g)[0]
        x, y = px(ln[len(ln) // 2])
        d.ellipse((x - 13, y - 13, x + 13, y + 13), fill=RED, outline="white", width=3)
        d.text((x, y), "!", fill="white", font=f_sub, anchor="mm")

    for i, n in enumerate(numbered):  # a numbered badge where each road differs from the others
        if n["badge"]:
            x, y = px((n["badge"][1], n["badge"][0]))
            d.ellipse((x - 14, y - 14, x + 14, y + 14), fill=ROAD_COLORS[i % 3], outline="white", width=3)
            d.text((x, y), str(i + 1), fill="white", font=f_small, anchor="mm")
    for p, letter, name, color in ((route[0], "A", start_label, GREEN), (route[-1], "B", end_label, DARK)):
        x, y = px(p)
        d.text((x + 22, y), name, fill=DARK, font=f_small, anchor="lm", stroke_width=3, stroke_fill="white")
        d.ellipse((x - 15, y - 15, x + 15, y + 15), fill=color, outline="white", width=3)
        d.text((x, y), letter, fill="white", font=f_small, anchor="mm")

    d.rectangle((0, 0, W, top - 8), fill="white")
    d.text((margin, 14), title, fill=DARK, font=f_title)
    d.text((margin, 50), subtitle, fill=(84, 110, 122), font=f_sub)
    d.text((W - margin, 24), "N", fill=DARK, font=f_sub, anchor="ra")  # default font has no arrow glyph

    if basemap:
        d.text((W - margin, 52), tiles_mod.ATTRIBUTION.replace("(c)", "\u00a9"), fill=(84, 110, 122), font=f_small, anchor="ra")
    d.rectangle((W - margin - step * scale - 10, H - 52, W - margin + 10, H - 12), fill="white")  # keep the scale readable on a map
    bx, by = W - margin - step * scale, H - 28  # scale bar
    d.line([(bx, by), (bx + step * scale, by)], fill=DARK, width=3)
    d.text((bx, by - 8), f"{step / 1000:g} km" if step >= 1000 else f"{step} m", fill=DARK, font=f_small, anchor="ld")
    d.rectangle((margin - 10, H - 40, margin + 270 + (110 if alternatives or numbered else 0), H - 8), fill="white")
    lx, ly = margin, H - 24  # legend
    legend = [("Route", BLUE), *([("Alternative", PURPLE)] if alternatives else []), *([("Detour", GREEN)] if detour else [])]
    if numbered:
        legend = [(f"Road {i + 1}", ROAD_COLORS[i % 3]) for i in range(len(numbered))]
    for label, color in legend + ([("Closure", RED)] if closures else []):
        d.rectangle((lx, ly - 4, lx + 26, ly + 4), fill=color)
        d.text((lx + 34, ly), label, fill=DARK, font=f_small, anchor="lm")
        lx += int(34 + d.textlength(label, font=f_small) + 22)
    out = BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


def trip_subtitle(d: dict) -> str:
    rec, est = d["recommended"], d["estimate"]
    if rec["via"] == "original":
        extra = f", {est['situation_count']} situation(s) on route" if est["situation_count"] else ""
        better = d.get("better_alternative")
        extra += f", better route saves {round(-better['extra_s'] / 60)} min" if better else ""
        return f"{round(rec['duration_s'] / 60)} min, {rec['distance_km']} km{extra}"
    if rec["via"] == "alternative":
        return f"Better route: {round(rec['duration_s'] / 60)} min ({round(rec['extra_s'] / 60):+d} min), {rec['distance_km']} km"
    if rec["via"] == "detour":
        return f"BLOCKED - detour {round(rec['duration_s'] / 60)} min (+{round(rec['extra_s'] / 60)} min), {rec['distance_km']} km"
    return f"BLOCKED - no detour: {rec.get('reason', 'unknown')}"[:90]


def _trip_parts(result: dict):
    det = result["detour"]
    detour = det["route"]["geometry"] if det and det["status"] == "found" else None
    on = result["situations"]
    closures = [s["geometry"] for s in on if s["closed"] and s.get("geometry")]
    others = [s["geometry"] for s in on if not s["closed"] and s.get("geometry")]
    alts = [a["route"]["geometry"] for a in result.get("alternatives", {}).get("routes", [])]
    return result["route"]["geometry"], detour, closures, others, alts


def trip_tiles(result: dict, size: tuple[int, int] = (900, 620), top: int = 90) -> tuple[int, list[tuple[int, int]]]:
    """Zoom and tile indexes the map for this result needs, so the caller can fetch them (async) before rendering."""
    route, detour, closures, _, alts = _trip_parts(result)
    pts = [*route, *(detour or []), *(p for a in alts for p in a), *(p for g in closures for line in _lines(g) for p in line)]
    z, ox, oy = view(pts, size)
    return z, tiles_mod.needed(ox, oy, size[0], size[1], z, top)


def render_trip_map(result: dict, title: str, names: tuple[str, str], basemap: dict | None = None, zoom: int | None = None) -> bytes:
    """Map for a plan_trip() result (must still contain the route geometry). `basemap` maps tile (x, y) to PNG bytes at `zoom`."""
    route, detour, closures, others, alts = _trip_parts(result)
    return render_route_map(
        f"{title}: {names[0]} to {names[1]}",
        trip_subtitle(result),
        route,
        detour,
        closures,
        others,
        *names,
        basemap=basemap,
        zoom=zoom,
        alternatives=alts,
    )


def roads_tiles(roads: list[dict], size: tuple[int, int] = (900, 620), top: int = 90) -> tuple[int, list[tuple[int, int]]]:
    z, ox, oy = view([p for r in roads for p in r["geometry"]], size)
    return z, tiles_mod.needed(ox, oy, size[0], size[1], z, top)


def render_roads_map(roads: list[dict], badges: list, basemap: dict | None = None, zoom: int | None = None) -> bytes:
    """The suggested roads between two points, numbered like the list the user picks from. badges[i] is (lat, lon) or None."""
    numbered = [{"geometry": r["geometry"], "badge": b} for r, b in zip(roads, badges, strict=True)]
    return render_route_map(
        "Choose the road", f"{len(roads)} suggested roads", roads[0]["geometry"], basemap=basemap, zoom=zoom, numbered=numbered
    )
