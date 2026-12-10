"""Labware drawn from the model the simulator uses: a schematic in place of a photo.

Every number and shape in a sketch comes from the PyLabRobot resource the simulation runs on (built from PyLabRobot's
catalog or from the lab's VENUS definition): the footprint, the well grid and each well's position, a well's or
tube's width, depth and capacity, a tip's volume and filter, a carrier's sites. So the picture is what the run was
checked against, not what a product looks like; if the model is wrong, the sketch shows it.

A labware sketch has two views side by side: from above (the footprint, and every well or tip where it is), and a cut
through one well, tube or trough (its width, its depth, and the shape of its bottom), with the numbers under them.
A carrier sketch is the carrier from above, back to the left, its positions numbered as VENUS numbers them (1 at the
back) and the labware on it named.

The bottom shape is the model's own: its bottom type where PyLabRobot gives one, else read from its volume curve
(how much a bottom slice holds against a cylinder of the same width: a cone holds a third or less, a round bottom about
two thirds, a flat one all). PyLabRobot gives many tubes neither: their bottom is drawn dashed and said to be unknown,
never guessed from a name.

    sketch(resource, kind, title)        -> {"svg", "body", "width", "height", "lines", "bottom"}
    carrier_sketch(carrier, on_it, title)
    sheet([sketch, ...], title)          -> one SVG of several, for the chat (pipeline/deck_preview.svg_to_png)
"""

import html
import math
from typing import Any, Dict, List, Optional, Tuple

W = 420  # a sketch's width, px
INK, MUTED, FAINT, PAPER, UNKNOWN = "#344054", "#667085", "#98a2b3", "#f2f4f7", "#b54708"
FONT = "font-family=\"-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif\""


def _e(s: Any) -> str:
    return html.escape(str(s), quote=True)


def _n(v: float) -> str:
    """1 decimal at most, thousands separated: 2393.04 -> 2,393; 17.0 -> 17; 43.5 -> 43.5."""
    v = float(v)
    if abs(v) >= 100:
        return f"{round(v):,}"
    return f"{round(v, 1):g}"


def _text(x: float, y: float, s: str, size: int = 11, fill: str = MUTED, anchor: str = "start", weight: str = "",
          rotate: bool = False) -> str:
    w = f' font-weight="{weight}"' if weight else ""
    r = f' transform="rotate(-90 {x:.1f} {y:.1f})"' if rotate else ""
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{fill}" text-anchor="{anchor}"{w}{r}>'
            f'{_e(s)}</text>')


# --- what the model says ---

def _enum_name(v: Any) -> Optional[str]:
    if v is None:
        return None
    name = getattr(v, "name", str(v)).split(".")[-1].upper()
    return None if name in ("UNKNOWN", "NONE") else name


def _round_section(c: Any) -> bool:
    cs = _enum_name(getattr(c, "cross_section_type", None))
    if cs:
        return cs == "CIRCLE"
    return type(c).__name__ == "Tube" or abs(c.get_size_x() - c.get_size_y()) < 1.0


def _curve(c: Any) -> Optional[Tuple[float, float]]:
    """(h, how much of a cylinder of the same width the bottom `h` mm hold) from the model's volume curve."""
    width, depth = min(c.get_size_x(), c.get_size_y()), c.get_size_z()
    h = min(width / 2, depth * 0.3)
    try:
        v = float(c.compute_volume_from_height(h))
    except Exception:  # noqa: BLE001  NotImplementedError, mostly: the model has no volume curve
        return None
    area = math.pi * (width / 2) ** 2 if _round_section(c) else c.get_size_x() * c.get_size_y()
    return (h, v / (area * h)) if h > 0 and area > 0 and v > 0 else None


def bottom_of(c: Any) -> Tuple[Optional[str], str, Optional[float]]:
    """(shape: "flat" | "round" | "conical" | None, where it comes from, the bottom's height in mm when the model
    gives it) for a well, tube or trough. A cone of height H holds h^2 / 3H^2 of a cylinder up to h; a round bottom's
    height is its radius."""
    width, depth = min(c.get_size_x(), c.get_size_y()), c.get_size_z()
    curve = _curve(c)
    named = _enum_name(getattr(c, "bottom_type", None))
    if named:
        shape, source = {"FLAT": "flat", "U": "round", "V": "conical"}.get(named, named.lower()), "the model's bottom type"
    elif curve:
        ratio = curve[1]
        shape = "conical" if ratio < 0.45 else "round" if ratio < 0.85 else "flat"
        source = "the model's volume curve"
    else:
        return None, "not in the model", None
    rise = None
    if shape == "round":
        rise = min(width / 2, depth)
    elif shape == "flat":
        rise = 0.0
    elif shape == "conical" and curve and curve[1] < 0.45:
        rise = min(depth, curve[0] / math.sqrt(3 * curve[1]))
    return shape, source, rise


def _grid(r: Any) -> bool:
    return hasattr(r, "num_items_x") and hasattr(r, "get_item")


# --- the two views ---

def _top_view(r: Any, kind: str, x0: float, y0: float, w: float, h: float) -> List[str]:
    sx, sy = r.get_size_x(), r.get_size_y()
    k = min(w / sx, h / sy)
    ox, oy = x0 + (w - sx * k) / 2, y0 + (h - sy * k) / 2
    out = []
    if type(r).__name__ == "Tube" or (kind == "container" and _round_section(r) and not _grid(r)):
        rad = min(min(sx, sy) * k / 2, 40.0)  # a lone tube fills the view otherwise
        cx, cy = ox + sx * k / 2, oy + sy * k / 2
        out.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{rad:.1f}" fill="{PAPER}" stroke="{INK}" stroke-width="1.2"/>')
        out.append(_text(cx, cy + rad + 14, f"Ø {_n(min(sx, sy))} mm", 10, MUTED, "middle"))
        return out
    out.append(f'<rect x="{ox:.1f}" y="{oy:.1f}" width="{sx * k:.1f}" height="{sy * k:.1f}" rx="3" fill="{PAPER}" '
               f'stroke="{INK}" stroke-width="1.2"/>')
    if not _grid(r):
        return out
    for item in r.children:
        loc = item.location
        iw, ih = item.get_size_x(), item.get_size_y()
        cx, cy = ox + (loc.x + iw / 2) * k, oy + (sy - loc.y - ih / 2) * k  # back at the top
        if kind == "tip_rack":
            rad = max(1.2, min(iw, ih) * k * 0.42)
            out.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{rad:.1f}" fill="#fff" stroke="{FAINT}" stroke-width="0.8"/>'
                       f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{rad * 0.35:.1f}" fill="{FAINT}"/>')
        elif _round_section(item):
            out.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{max(1.0, min(iw, ih) * k / 2):.1f}" fill="#fff" '
                       f'stroke="{FAINT}" stroke-width="0.8"/>')
        else:
            out.append(f'<rect x="{cx - iw * k / 2:.1f}" y="{cy - ih * k / 2:.1f}" width="{iw * k:.1f}" '
                       f'height="{ih * k:.1f}" fill="#fff" stroke="{FAINT}" stroke-width="0.8"/>')
    return out


def _cut(c: Any, x0: float, y0: float, w: float, h: float, label: str) -> Tuple[List[str], Optional[str], str]:
    """A cut through one well, tube or trough, to scale: its walls, its bottom, its width and depth."""
    width, depth = c.get_size_x(), c.get_size_z()
    shape, source, rise_mm = bottom_of(c)
    k = min((w - 70) / width, (h - 26) / depth)
    pw, pd = width * k, depth * k
    left, top = x0 + 46 + (w - 70 - pw) / 2, y0 + 4
    bottom_y = top + pd
    if shape == "round":
        rise = min(pw / 2, pd)
        path = (f"M{left:.1f},{top:.1f} V{bottom_y - rise:.1f} A{pw / 2:.1f},{rise:.1f} 0 0 0 "
                f"{left + pw:.1f},{bottom_y - rise:.1f} V{top:.1f}")
    elif shape == "conical":
        rise = rise_mm * k if rise_mm is not None else min(pw * 0.9, pd * 0.45)
        path = f"M{left:.1f},{top:.1f} V{bottom_y - rise:.1f} L{left + pw / 2:.1f},{bottom_y:.1f} L{left + pw:.1f},{bottom_y - rise:.1f} V{top:.1f}"
    elif shape == "flat":
        path = f"M{left:.1f},{top:.1f} V{bottom_y:.1f} H{left + pw:.1f} V{top:.1f}"
    else:
        path = f"M{left:.1f},{top:.1f} V{bottom_y:.1f} M{left + pw:.1f},{bottom_y:.1f} V{top:.1f}"
    out = [f'<path d="{path}" fill="#eaf2ff" stroke="{INK}" stroke-width="1.4" stroke-linejoin="round"/>']
    if shape is None:
        out.append(f'<line x1="{left:.1f}" y1="{bottom_y:.1f}" x2="{left + pw:.1f}" y2="{bottom_y:.1f}" '
                   f'stroke="{UNKNOWN}" stroke-width="1.4" stroke-dasharray="3 3"/>')
        out.append(_text(left + pw + 6, bottom_y - 2, "bottom?", 10, UNKNOWN))
    # depth, to the left; width, below
    dx = left - 10
    out.append(f'<path d="M{dx:.1f},{top:.1f} V{bottom_y:.1f} M{dx - 3:.1f},{top:.1f} H{dx + 3:.1f} '
               f'M{dx - 3:.1f},{bottom_y:.1f} H{dx + 3:.1f}" stroke="{MUTED}" stroke-width="0.8"/>')
    out.append(_text(dx - 4, (top + bottom_y) / 2, f"{_n(depth)} mm", 10, MUTED, "middle", rotate=True))
    out.append(_text(left + pw / 2, bottom_y + 14, f"{_n(width)} mm", 10, MUTED, "middle"))
    out.append(_text(x0 + w / 2, y0 + h + 12, label, 10, MUTED, "middle"))
    if shape and rise_mm is None:
        source += "; drawn as a shape, its height not in the model"
    return out, shape, source


def _bottom_words(shape: Optional[str], source: str, what: str) -> str:
    if shape is None:
        return f"bottom shape: not in the model (PyLabRobot gives this {what} none; not guessed from its name)"
    return f"bottom: {shape} ({source})"


def sketch(r: Any, kind: str, title: str = "", subtitle: str = "") -> Dict[str, Any]:
    """A labware's schematic, from its PyLabRobot resource. `kind`: plate, tip_rack or container."""
    sx, sy, sz = r.get_size_x(), r.get_size_y(), r.get_size_z()
    parts: List[str] = []
    lines: List[str] = []
    shape: Optional[str] = None
    top = (44 if subtitle else 32) if title else 10
    view_h = 120
    if kind == "tip_rack":
        tip = r.get_item("A1").get_tip()
        parts += _top_view(r, kind, 12, top, W - 24, view_h)
        parts.append(_text(W / 2, top + view_h + 14, "From above (back at the top)", 10, MUTED, "middle"))
        lines.append(f"{_n(sx)} × {_n(sy)} mm · {r.num_items} tips of {_n(tip.maximal_volume)} µL"
                     + (", with filter" if getattr(tip, "has_filter", False) else ", no filter"))
    else:
        parts += _top_view(r, kind, 12, top, 190, view_h)
        parts.append(_text(107, top + view_h + 14, "From above (back at the top)", 10, MUTED, "middle"))
        if _grid(r):
            well = r.get_item("A1")
            cut, shape, source = _cut(well, 214, top, W - 226, view_h, "One well, cut through")
            parts += cut
            cs = "round" if _round_section(well) else "square"
            lines.append(f"{_n(sx)} × {_n(sy)} × {_n(sz)} mm · {r.num_items} wells ({r.num_items_y} × "
                         f"{r.num_items_x}) · {_n(well.max_volume)} µL per well")
            lines.append(f"Wells {cs}, {_n(well.get_size_x())} mm across, {_n(well.get_size_z())} mm deep · "
                         + _bottom_words(shape, source, "well"))
        else:
            tube = type(r).__name__ == "Tube" or _round_section(r)
            cut, shape, source = _cut(r, 214, top, W - 226, view_h, "Cut through")
            parts += cut
            cap = getattr(r, "max_volume", None)
            size = (f"Tube Ø {_n(min(sx, sy))} mm, {_n(sz)} mm tall" if tube else
                    f"{_n(sx)} × {_n(sy)} mm, {_n(sz)} mm deep")
            lines.append(size + (f" · {_n(cap)} µL" if cap and math.isfinite(float(cap)) else ""))
            lines.append(_bottom_words(shape, source, "tube" if tube else "container"))
    return _wrap(parts, lines, title, subtitle, top + view_h + 34, {"bottom": shape})


def carrier_sketch(c: Any, on_it: Optional[Dict[int, str]] = None, title: str = "", subtitle: str = "",
                   tracks: Optional[int] = None) -> Dict[str, Any]:
    """A carrier from above, back to the left: its positions (VENUS's numbers, 1 at the back) and what is on them
    (`on_it`: {PyLabRobot site index: label})."""
    on_it = on_it or {}
    sx, sy = c.get_size_x(), c.get_size_y()
    top = (44 if subtitle else 32) if title else 10
    k = (W - 90) / sy
    band = max(14.0, sx * k)
    left, y0 = 40.0, top + 10
    parts = [f'<rect x="{left:.1f}" y="{y0:.1f}" width="{sy * k:.1f}" height="{band:.1f}" rx="3" fill="{PAPER}" '
             f'stroke="{INK}" stroke-width="1.2"/>',
             _text(left - 6, y0 + band / 2 + 4, "back", 10, MUTED, "end"),
             _text(left + sy * k + 6, y0 + band / 2 + 4, "front", 10, MUTED)]
    sites = list(getattr(c, "sites", {}).items())
    n = len(sites)
    for slot, site in sites:
        loc = site.location
        w, h = site.get_size_y() * k, max(4.0, site.get_size_x() * (band / sx if sx else k))
        x = left + (sy - loc.y - site.get_size_y()) * k
        y = y0 + (band - h) / 2
        filled = slot in on_it
        fill, stroke = ("#d1e7dd", "#2f7d57") if filled else ("#fff", FAINT)
        if abs(site.get_size_x() - site.get_size_y()) < 1 and n > 8:
            parts.append(f'<circle cx="{x + w / 2:.1f}" cy="{y0 + band / 2:.1f}" r="{max(2.0, min(w, h) / 2 - 0.5):.1f}" '
                         f'fill="{fill}" stroke="{stroke}" stroke-width="0.8"/>')
        else:
            parts.append(f'<rect x="{x + 1:.1f}" y="{y:.1f}" width="{max(2.0, w - 2):.1f}" height="{h:.1f}" rx="2" '
                         f'fill="{fill}" stroke="{stroke}" stroke-width="0.9"/>')
        pos = n - slot
        if n <= 8 or pos == 1 or pos % 4 == 0:
            parts.append(_text(x + w / 2, y0 + band + 12, str(pos), 9, MUTED, "middle"))
        if filled and n <= 8 and w > 30:
            parts.append(_text(x + w / 2, y0 + band / 2 + 4, on_it[slot][:int(w / 6)], 9, INK, "middle"))
    used = [f"{n - s}: {label}" for s, label in sorted(on_it.items(), key=lambda kv: -kv[0])]
    site_sizes = sorted({(round(s.get_size_x(), 1), round(s.get_size_y(), 1)) for _, s in sites})
    lines = [f"{_n(sx)} × {_n(sy)} mm" + (f" · {tracks} track{'s' if tracks != 1 else ''}" if tracks else "")
             + f" · {n} positions (1 at the back)"
             + (f" for {_n(site_sizes[0][0])} × {_n(site_sizes[0][1])} mm" if len(site_sizes) == 1 else "")]
    if used:
        lines.append("On it: " + "; ".join(used[:6]) + (f"; and {len(used) - 6} more" if len(used) > 6 else ""))
    return _wrap(parts, lines, title, subtitle, y0 + band + 24, {})


def _fold(line: str, width: int = 66) -> List[str]:
    """A line broken at spaces to fit the sketch (about 66 characters at 11 px)."""
    out, cur = [], ""
    for word in line.split(" "):
        if cur and len(cur) + 1 + len(word) > width:
            out.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}" if cur else word
    return out + [cur]


def _wrap(parts: List[str], lines: List[str], title: str, subtitle: str, text_y: float,
          extra: Dict[str, Any]) -> Dict[str, Any]:
    head = []
    if title:
        head.append(_text(12, 20, title, 13, INK, weight="600"))
    if subtitle:
        head.append(_text(12, 35, subtitle, 11, MUTED))
    rows = [(row, i == 0) for i, line in enumerate(lines) for row in _fold(line)]
    foot = [_text(12, text_y + 14 * i, row, 11, INK if first else MUTED) for i, (row, first) in enumerate(rows)]
    height = int(text_y + 14 * len(rows) + 4)
    body = "".join(head + parts + foot)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{height}" viewBox="0 0 {W} {height}" {FONT}>'
           f'<rect width="{W}" height="{height}" fill="#fff"/>{body}</svg>')
    return {"svg": svg, "body": body, "width": W, "height": height, "lines": lines, **extra}


def sheet(sketches: List[Dict[str, Any]], title: str = "", columns: int = 2) -> str:
    """Several sketches on one SVG, `columns` across, for one picture in the chat."""
    gap, head = 16, (34 if title else 8)
    rows = [sketches[i:i + columns] for i in range(0, len(sketches), columns)]
    width = columns * W + (columns + 1) * gap
    y, parts = head, []
    for row in rows:
        for j, s in enumerate(row):
            x = gap + j * (W + gap)
            parts.append(f'<g transform="translate({x},{y})"><rect width="{W}" height="{s["height"]}" rx="6" '
                         f'fill="#fff" stroke="#e4e7ec"/>{s["body"]}</g>')
        y += max(s["height"] for s in row) + gap
    title_svg = _text(gap, 24, title, 15, INK, weight="600") if title else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{y}" viewBox="0 0 {width} {y}" {FONT}>'
            f'<rect width="{width}" height="{y}" fill="#f8f9fb"/>{title_svg}{"".join(parts)}</svg>')


def resource_for(type_name: str, kind: str, source: Optional[str] = None) -> Any:
    """A labware's PyLabRobot resource from its type, as the deck builder would build it: from the lab's VENUS
    library or PyLabRobot's catalog (`source`: venus, plr, ahc; both tried when not given). `kind`: tube, plate,
    reservoir or tip_rack."""
    from pipeline import deck_builder
    from pipeline.deck import make_resource
    for src in ([source] if source else ["plr", "venus"]):
        entry = next((e for e in deck_builder.catalog(source=src) if e["venus_type"] == type_name), None)
        if entry is not None:
            spec = deck_builder._labware_spec(entry, "sketch", 0, kind)
            return make_resource({k: v for k, v in spec.items() if k not in ("carrier", "slot")}, "sketch")
    raise KeyError(f"no labware type {type_name!r} in the {source or 'plr or venus'} catalog")


DECK_KIND = {"tube": "container", "reservoir": "container", "plate": "plate", "tip_rack": "tip_rack"}


def sketch_type(type_name: str, kind: str, source: Optional[str] = None, title: str = "",
                subtitle: str = "") -> Dict[str, Any]:
    return sketch(resource_for(type_name, kind, source), DECK_KIND.get(kind, kind), title or type_name, subtitle)


def write(svg: str, name: str, width_px: int = 1600) -> Dict[str, Any]:
    """The SVG and, where macOS can render it, a PNG, in build/previews/labware/ of the working folder, for the agent
    to open in the chat ("show": absolute paths)."""
    import re
    from pathlib import Path
    from pipeline import paths
    from pipeline.deck_preview import svg_to_png
    out = paths.BUILD / "previews" / "labware"
    out.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)[:80] or "labware"
    svg_path = out / f"{stem}.svg"
    svg_path.write_text(svg)
    png = svg_to_png(svg_path, out / f"{stem}.png", width_px=width_px)
    answer: Dict[str, Any] = {"sketch_svg": paths.in_work(svg_path), "show": [str(png or svg_path)]}
    if png:
        answer["sketch_png"] = paths.in_work(Path(png))
    else:
        answer["sketch_note"] = "no PNG (qlmanage is macOS only): open the SVG"
    return answer
