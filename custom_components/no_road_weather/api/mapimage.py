"""Schematic route map as a PNG (Pillow): route, detour, closures, start/end, scale. No basemap, so no map-tile licence is involved."""

import math
from io import BytesIO

BG, GRID = (243, 244, 246), (226, 229, 233)
BLUE, GREEN, RED, ORANGE, DARK = (25, 118, 210), (46, 125, 50), (211, 47, 47), (245, 124, 0), (38, 50, 56)
NICE_M = (100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000, 200000, 500000)


def _lines(geom):
    t, c = geom["type"], geom["coordinates"]
    return [[c, c]] if t == "Point" else [c] if t == "LineString" else list(c) if t == "MultiLineString" else []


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
) -> bytes:
    from PIL import Image, ImageDraw, ImageFont  # core dependency of Home Assistant

    W, H = size
    margin, top = 40, 90
    closures, others = closures or [], others or []
    pts = [p for p in route] + [p for p in (detour or [])]
    for g in closures:
        pts += [p for line in _lines(g) for p in line]
    lat0 = sum(p[1] for p in pts) / len(pts)
    lon0 = sum(p[0] for p in pts) / len(pts)
    kx, ky = 111_320 * math.cos(math.radians(lat0)), 110_540

    def m(p):  # lon/lat -> metres from the centre
        return ((p[0] - lon0) * kx, (p[1] - lat0) * ky)

    mp = [m(p) for p in pts]
    span_x = max(max(x for x, _ in mp) - min(x for x, _ in mp), 300)
    span_y = max(max(y for _, y in mp) - min(y for _, y in mp), 300)
    cx = (max(x for x, _ in mp) + min(x for x, _ in mp)) / 2
    cy = (max(y for _, y in mp) + min(y for _, y in mp)) / 2
    scale = min((W - 2 * margin) / span_x, (H - top - margin) / span_y) * 0.92  # pixels per metre

    def px(p):
        x, y = m(p)
        return (W / 2 + (x - cx) * scale, top + (H - top) / 2 - (y - cy) * scale)

    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    f_title, f_sub, f_small = (ImageFont.load_default(size=s) for s in (24, 17, 14))
    step = next((n for n in NICE_M if n * scale >= 80), NICE_M[-1])  # faint grid at the scale-bar spacing
    for i in range(-40, 41):
        gx, gy = W / 2 + (i * step - cx) * scale, top + (H - top) / 2 - (i * step - cy) * scale
        d.line([(gx, top), (gx, H)], fill=GRID)
        if gy >= top:
            d.line([(0, gy), (W, gy)], fill=GRID)

    def line(coords, color, width):
        xy = [px(p) for p in coords]
        d.line(xy, fill=color, width=width, joint="curve")
        for x, y in (xy[0], xy[-1]):
            d.ellipse((x - width / 2, y - width / 2, x + width / 2, y + width / 2), fill=color)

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

    for p, letter, name, color in ((route[0], "A", start_label, GREEN), (route[-1], "B", end_label, DARK)):
        x, y = px(p)
        d.text((x + 22, y), name, fill=DARK, font=f_small, anchor="lm", stroke_width=3, stroke_fill="white")
        d.ellipse((x - 15, y - 15, x + 15, y + 15), fill=color, outline="white", width=3)
        d.text((x, y), letter, fill="white", font=f_small, anchor="mm")

    d.rectangle((0, 0, W, top - 8), fill="white")
    d.text((margin, 14), title, fill=DARK, font=f_title)
    d.text((margin, 50), subtitle, fill=(84, 110, 122), font=f_sub)
    d.text((W - margin, 24), "N", fill=DARK, font=f_sub, anchor="ra")  # default font has no arrow glyph

    bx, by = W - margin - step * scale, H - 28  # scale bar
    d.line([(bx, by), (bx + step * scale, by)], fill=DARK, width=3)
    d.text((bx, by - 8), f"{step / 1000:g} km" if step >= 1000 else f"{step} m", fill=DARK, font=f_small, anchor="ld")
    lx, ly = margin, H - 24  # legend
    for label, color in (("Route", BLUE),) + ((("Detour", GREEN),) if detour else ()) + ((("Closure", RED),) if closures else ()):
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
        return f"{round(rec['duration_s'] / 60)} min, {rec['distance_km']} km{extra}"
    if rec["via"] == "detour":
        return f"BLOCKED - detour {round(rec['duration_s'] / 60)} min (+{round(rec['extra_s'] / 60)} min), {rec['distance_km']} km"
    return f"BLOCKED - no detour: {rec.get('reason', 'unknown')}"[:90]


def render_trip_map(result: dict, title: str, names: tuple[str, str]) -> bytes:
    """Map for a plan_trip() result (must still contain the route geometry)."""
    det = result["detour"]
    detour = det["route"]["geometry"] if det and det["status"] == "found" else None
    on = result["situations"]
    closures = [s["geometry"] for s in on if s["closed"] and s.get("geometry")]
    others = [s["geometry"] for s in on if not s["closed"] and s.get("geometry")]
    return render_route_map(
        f"{title}: {names[0]} to {names[1]}", trip_subtitle(result), result["route"]["geometry"], detour, closures, others, *names
    )
