# SPDX-License-Identifier: GPL-3.0-or-later
"""The plan the reader understood, drawn as SVG, with the numbers printed on the frame.

The point of this drawing is comparison: put it beside the reference and the difference is
visible, so a reading can be checked by eye before it is trusted. It draws only what the
model holds - walls at their measured thickness, openings at their measured width, columns
at their block size - so a wrong reading cannot hide behind a pretty picture.

The drawing keeps the model's own orientation (y up): the geometry is drawn inside one
group with the y axis flipped, so a plan is not mirrored against the drawing it came from.
"""
from __future__ import annotations

import html
import math

PAPER = "#ffffff"
INK = "#1b1b1b"
WALL_FILL = "#f2c9c4"
WALL_LINE = "#8c1d1d"
CONCRETE_FILL = "#d9d9d9"
CONCRETE_LINE = "#3a3a3a"
MASONRY_FILL = "#d6e4c8"
MASONRY_LINE = "#2f5d2f"
OUTLINE_LINE = "#b8860b"
OUTLINE_FILL = "#fdf1d6"
COLUMN_FILL = "#5b3b8c"
DOOR = "#1f4e9c"
WINDOW = "#0b7285"
STAIR = "#a03d8c"
CURVED = "#c9761f"
GRID = "#e8c9a0"
PLATE_FILL = "#e8dcc0"
PLATE_LINE = "#8a6d1f"
ROOM_FILL = "#cfd8e3"   # a named room, from the model, under everything else
ROOM_LINE = "#7f8fa3"
#: The drawing underneath the model: every layer, thin, so coverage is visible.
_LINEWORK = {"wall": "#c8c8c8", "column": "#c8c8c8", "door": "#9fb8d8", "window": "#9fb8d8",
             "glass": "#7fa8cf", "aluminium": "#8f7fbf", "stair": "#d0a8c8", "fill": "#eef2f6",
             "axis": "#efe0c8", "dimension": "#e6e6e6", "text": "#dddddd", "frame": "#eeeeee",
             "reference": "#f0f0f0", "other": "#cfcfcf"}
ZERO_INK = "#8a5a00"   # a zero with its line: amber, not red - it is not a fault
LABEL = "#333333"



def _fit_line(text, font, width, floor=0.62):
    """The font this line needs to stay inside the frame, and whether it must wrap.

    A line that runs off the frame is a number nobody reads: the widest line the reader prints
    is the count line, and on a drawing with a curtain wall beside its masonry walls that line
    grew past the paper. It is fitted to the frame first, and split at a separator only when
    fitting it would make it unreadable.
    """
    need = len(text) * font * 0.56
    if need <= width or not width:
        return font, None
    factor = width / need
    if factor >= floor:
        return font * factor, None
    parts = text.split(" · ")
    at, best = len(parts) // 2, None
    for i in range(1, len(parts)):
        score = abs(len(" · ".join(parts[:i])) - len(" · ".join(parts[i:])))
        if best is None or score < best:
            at, best = i, score
    first, second = " · ".join(parts[:at]), " · ".join(parts[at:])
    longest = max(len(first), len(second))
    return font * min(1.0, width / (longest * font * 0.56)), (first, second)


def aci_to_rgb(index: int) -> str:
    """The drawing's own colour, from its AutoCAD colour index.

    A layer's colour is what the sheet looks like: the facade blue, the masonry green, the
    atrium orange. Drawing every layer grey loses the one thing that makes a drawing readable
    at a glance, so the index is converted rather than replaced.
    """
    index = abs(int(index or 7))
    fixed = {1: (255, 0, 0), 2: (255, 255, 0), 3: (0, 255, 0), 4: (0, 255, 255), 5: (0, 0, 255),
             6: (255, 0, 255), 7: (40, 40, 40), 8: (128, 128, 128), 9: (192, 192, 192)}
    if index in fixed:
        return "#%02x%02x%02x" % fixed[index]
    if 10 <= index <= 249:
        hue = ((index - 10) // 10) % 24          # 24 hues, 15 degrees apart
        shade = (index - 10) % 10                # 10 shades per hue
        brightness = (shade // 2 + 1) / 5.0      # 5 brightness steps
        saturation = 1.0 if shade % 2 == 0 else 0.5
        import colorsys
        red, green, blue = colorsys.hsv_to_rgb(hue / 24.0, saturation, brightness)
        return "#%02x%02x%02x" % (int(red * 255), int(green * 255), int(blue * 255))
    if index >= 250:
        level = {250: 51, 251: 91, 252: 132, 253: 173, 254: 214, 255: 255}.get(index, 128)
        return "#%02x%02x%02x" % (level, level, level)
    return "#282828"

def _fill_for(layer: str) -> tuple[str, str]:
    name = (layer or "").lower()
    if "concrete" in name:
        return CONCRETE_FILL, CONCRETE_LINE
    if "masonry" in name:
        return MASONRY_FILL, MASONRY_LINE
    return WALL_FILL, WALL_LINE


def _wall_polygon(wall):
    (x1, y1), (x2, y2) = wall["start"], wall["end"]
    half = wall["thickness"] / 2.0
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / length * half, dx / length * half
    return [(x1 + nx, y1 + ny), (x2 + nx, y2 + ny), (x2 - nx, y2 - ny), (x1 - nx, y1 - ny)]


def plan_svg(model: dict, drawing, width_px: int = 1800, title: str = "", frame: bool = True) -> str:
    """The plan as an SVG string: geometry in mm, one frame, the counts on the frame."""
    walls = model.get("walls") or []
    counts = model.get("counts") or {}
    boxes = []
    for wall in walls:
        boxes += _wall_polygon(wall)
    for column in model.get("columns") or []:
        cx, cy = column["center"]
        half = max(column.get("width") or 250.0, column.get("depth") or 250.0) / 2.0
        boxes += [(cx - half, cy - half), (cx + half, cy + half)]
    for stair in model.get("stairs") or []:
        x0s, y0s, x1s, y1s = stair["bbox"]
        boxes += [(x0s, y0s), (x1s, y1s)]
    if any(str(layer).startswith("IFC/") for layer in (getattr(drawing, "layers", {}) or {})):
        # A model carries site elements - a wall or a slab far from the building - and framing
        # on everything makes the building a thumbnail in the corner. The rooms are where the
        # building is, so the frame is the rooms.
        rooms = model.get("rooms") or []
        if rooms:
            boxes = [(room["bbox"][0], room["bbox"][1]) for room in rooms]
            boxes += [(room["bbox"][2], room["bbox"][3]) for room in rooms]
    if not boxes:
        extent = drawing.extent() or (0.0, 0.0, 1000.0, 1000.0)
        boxes = [(extent[0], extent[1]), (extent[2], extent[3])]
    xs = [p[0] for p in boxes]; ys = [p[1] for p in boxes]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    margin = max(x1 - x0, y1 - y0) * 0.03 + 400.0
    x0 -= margin; x1 += margin; y0 -= margin; y1 += margin
    span = max(x1 - x0, y1 - y0)
    header = span * 0.075 if frame else 0.0
    # A zero has to carry the line that says what was seen instead, so the footer grows with
    # the notes rather than dropping them: a frame that prints 0 and nothing else is the
    # reading this whole rebuild exists to stop.
    notes = [note.get("line") for note in (model.get("zero_notes") or []) if note.get("line")]
    footer = span * (0.115 + 0.042 * len(notes)) if frame else 0.0
    total_h = (y1 - y0) + header + footer
    height_px = int(width_px * total_h / (x1 - x0))
    font = span * 0.012
    # screen y runs the other way, so the frame is laid out in screen coordinates
    top = -(y1 + header)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width_px}" height="{height_px}" '
           f'viewBox="{x0:.1f} {top:.1f} {x1 - x0:.1f} {total_h:.1f}">',
           f'<rect x="{x0:.1f}" y="{top:.1f}" width="{x1 - x0:.1f}" height="{total_h:.1f}" fill="{PAPER}"/>',
           # The plan is the frame: drawing text and title blocks that stand outside the plan
           # ran down over the counts, so the drawing is clipped to its own box and the counts
           # keep the paper they are printed on. Nothing leaves the model - the coverage line
           # still counts every primitive in the file.
           f'<defs><clipPath id="frame-clip"><rect x="{x0:.1f}" y="{top + header:.1f}" '
           f'width="{x1 - x0:.1f}" height="{y1 - y0:.1f}"/></clipPath></defs>' if frame else "",
           '<g transform="scale(1,-1)"' + (' clip-path="url(#frame-clip)"' if frame else '') + '>']

    # the sheet: every primitive the reader read, in its own layer's colour and weight
    layer_state = getattr(drawing, "layers", {}) or {}
    # A BIM model carries thousands of solids - beams, proxies, the same wall twice - and
    # drawing every one of them over the plan turns the plan into a stack of rectangles. The
    # model's own elements are drawn below; from the file's own primitives only the rooms and
    # the slab edges are drawn here, faint, because those are what a plan shows.
    bim = any(str(layer).startswith("IFC/") for layer in layer_state)
    late = []  # walls and columns, drawn after the fabric so nothing washes them out
    for prim in getattr(drawing, "prims", ()):
        if bim:
            upper = str(prim.get("layer") or "").upper()
            if not any(kind in upper for kind in ("IFCSPACE", "IFCSLAB", "IFCWALL", "IFCCOLUMN",
                                                  "IFCBUILDINGELEMENTPROXY", "IFCBEAM", "IFCMEMBER")):
                continue
        state = layer_state.get(prim["layer"], {})
        colour = aci_to_rgb(state.get("color", 7))
        weight = state.get("lineweight", -3)
        width = span * 0.0004
        if isinstance(weight, int) and weight > 0:
            width = max(width, weight / 100.0 * 0.9)      # DXF lineweight is 1/100 mm
        pts = prim.get("pts") or []
        if prim["type"] in ("line", "poly") and len(pts) >= 2:
            points = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
            if bim:
                # The model's own outline is the element: a curved wall drawn as its outline is
                # a curved wall, and the same wall drawn as a centreline stroke of its own
                # thickness is a disc. The outline is what the file carries, so it is what the
                # plan shows.
                faint = span * 0.0004
                upper = str(prim.get("layer") or "").upper()
                if "IFCSPACE" in upper:
                    out.append(f'<polygon points="{points}" fill="{ROOM_FILL}" fill-opacity="0.16" '
                               f'stroke="{ROOM_LINE}" stroke-width="{faint:.1f}" stroke-opacity="0.35"/>')
                elif "IFCBEAM" in upper or "IFCMEMBER" in upper or "PROXY" in upper:
                    # Beams and proxies are recorded, not drawn: a thousand faint outlines
                    # over a plan of thin walls is what turned this frame into a haze.
                    continue
                elif "IFCWALL" in upper or "IFCCOLUMN" in upper:
                    # A 150 mm wall on a 60 m building is two pixels: filled and outlined at a
                    # floor width it reads as the wall it is, and it still cannot be mistaken
                    # for a room boundary.
                    # A wall 150 mm thick on a 60 m building is a fifth of a pixel: a floor of
                    # three pixels is the drawing convention that keeps a wall readable
                    # without claiming it is thicker than it is.
                    # Six pixels at the sheet's own scale: 136 mm on a 60 m building is a
                    # third of a pixel, and a wall that is not visible is not drawn.
                    weight = max(faint, span * 0.006)
                    late.append(f'<polygon points="{points}" fill="#5c5c5c" fill-opacity="0.9" '
                                f'stroke="#2a2a2a" stroke-width="{weight:.1f}"/>')
                else:
                    out.append(f'<polygon points="{points}" fill="none" stroke="{PLATE_LINE}" '
                               f'stroke-width="{faint:.1f}" stroke-opacity="0.45"/>')
                continue
            if prim.get("fill"):
                # a hatch is tone, not linework: a heavy fill turns a floor pattern into a block
                out.append(f'<polygon points="{points}" fill="{colour}" fill-opacity="0.07" '
                           f'stroke="none"/>')
            else:
                tag = "polygon" if prim.get("closed") else "polyline"
                out.append(f'<{tag} points="{points}" fill="none" stroke="{colour}" '
                           f'stroke-width="{width:.1f}"/>')
        elif prim["type"] == "circle" and prim.get("center"):
            cx, cy = prim["center"]
            out.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{prim.get("r") or 0:.1f}" fill="none" '
                       f'stroke="{colour}" stroke-width="{width:.1f}"/>')
        elif prim["type"] == "text":
            text = (prim.get("text") or "").strip()
            if not text:
                continue
            height = prim.get("height") or 0.0
            if height <= 0:
                continue
            x, y = pts[0] if pts else (0.0, 0.0)
            rotation = prim.get("rotation") or 0.0
            # The drawing is emitted inside a group that flips y so the model reads the right
            # way up. Text inside that group came out mirrored, which on a title block is
            # unreadable: the flip is undone around the text's own anchor, and the drawing's
            # rotation is applied in the model's own sense.
            spin = (f" rotate({-rotation:.1f})" if rotation else "")
            out.append(f'<text x="0" y="0" font-family="DejaVu Sans, sans-serif" '
                       f'font-size="{height:.1f}" fill="{colour}" '
                       f'transform="translate({x:.1f},{y:.1f}) scale(1,-1){spin}">'
                       f'{html.escape(text)}</text>')

    out.extend(late)
    for line in model.get("grid") or []:
        if line["o"] == "H":
            out.append(f'<line x1="{line["a"]:.1f}" y1="{line["off"]:.1f}" x2="{line["b"]:.1f}" '
                       f'y2="{line["off"]:.1f}" stroke="{GRID}" stroke-width="{span * 0.0008:.1f}"/>')
        else:
            out.append(f'<line x1="{line["off"]:.1f}" y1="{line["a"]:.1f}" x2="{line["off"]:.1f}" '
                       f'y2="{line["b"]:.1f}" stroke="{GRID}" stroke-width="{span * 0.0008:.1f}"/>')

    for ring in model.get("curved_walls") or []:
        cx, cy = ring["center"]
        out.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{ring["radius"]:.1f}" fill="none" '
                   f'stroke="{CURVED}" stroke-width="{span * 0.0018:.1f}"/>')

    for wall in walls:
        polygon = _wall_polygon(wall)
        fill, line = _fill_for(wall["layer"])
        if wall.get("form") == "closed_outline":
            fill, line = OUTLINE_FILL, OUTLINE_LINE
        if str(wall.get("layer") or "").startswith("IFC/"):
            continue  # already drawn from its own outline above, which is its real shape
        path = " ".join(f"{x:.1f},{y:.1f}" for x, y in polygon)
        out.append(f'<polygon points="{path}" fill="{fill}" fill-opacity="0.45" stroke="{line}" '
                   f'stroke-width="{span * 0.0005:.1f}"/>')

    for plate in model.get("plates") or []:
        (x1p, y1p), (x2p, y2p) = plate["start"], plate["end"]
        half = plate["thickness"] / 2.0
        dx, dy = x2p - x1p, y2p - y1p
        length = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / length * half, dx / length * half
        quad = [(x1p + nx, y1p + ny), (x2p + nx, y2p + ny), (x2p - nx, y2p - ny), (x1p - nx, y1p - ny)]
        path = " ".join(f"{x:.1f},{y:.1f}" for x, y in quad)
        out.append(f'<polygon points="{path}" fill="{PLATE_FILL}" fill-opacity="0.85" stroke="{PLATE_LINE}" '
                   f'stroke-width="{span * 0.0006:.1f}" stroke-dasharray="{span * 0.0025:.1f} {span * 0.0018:.1f}"/>')

    for opening in model.get("openings") or []:
        cx, cy = opening["center"]
        width = opening.get("width") or 0.0
        if width <= 0:
            width = 900.0
        host = next((w for w in walls if w["id"] == opening.get("host")), None)
        colour = DOOR if opening["kind"] == "door" else WINDOW
        if not host:
            # kept, and drawn as what it is: a door or a window with no wall around it
            half = width / 2.0
            out.append(f'<line x1="{cx - half:.1f}" y1="{cy:.1f}" x2="{cx + half:.1f}" y2="{cy:.1f}" '
                       f'stroke="{colour}" stroke-width="{span * 0.0018:.1f}" '
                       f'stroke-dasharray="{span * 0.004:.1f} {span * 0.0025:.1f}"/>')
            continue
        (x1w, y1w), (x2w, y2w) = host["start"], host["end"]
        length = math.hypot(x2w - x1w, y2w - y1w) or 1.0
        ux, uy = (x2w - x1w) / length, (y2w - y1w) / length
        nx, ny = -uy, ux
        half = host["thickness"] / 2.0
        a = (cx - ux * width / 2.0, cy - uy * width / 2.0)
        b = (cx + ux * width / 2.0, cy + uy * width / 2.0)
        quad = [(a[0] + nx * half, a[1] + ny * half), (b[0] + nx * half, b[1] + ny * half),
                (b[0] - nx * half, b[1] - ny * half), (a[0] - nx * half, a[1] - ny * half)]
        path = " ".join(f"{x:.1f},{y:.1f}" for x, y in quad)
        out.append(f'<polygon points="{path}" fill="{PAPER}" stroke="none"/>')
        for side in (1, -1):
            out.append(f'<line x1="{a[0] + nx * half * side:.1f}" y1="{a[1] + ny * half * side:.1f}" '
                       f'x2="{b[0] + nx * half * side:.1f}" y2="{b[1] + ny * half * side:.1f}" '
                       f'stroke="{colour}" stroke-width="{span * 0.0016:.1f}"/>')
        if opening["kind"] == "door":
            out.append(f'<path d="M {a[0]:.1f} {a[1]:.1f} L {a[0] + nx * width:.1f} '
                       f'{a[1] + ny * width:.1f} A {width:.1f} {width:.1f} 0 0 1 {b[0]:.1f} {b[1]:.1f}" '
                       f'fill="none" stroke="{DOOR}" stroke-width="{span * 0.0008:.1f}"/>')

    for column in model.get("columns") or []:
        cx, cy = column["center"]
        half = max(column.get("width") or 250.0, column.get("depth") or 250.0) / 2.0
        out.append(f'<rect x="{cx - half:.1f}" y="{cy - half:.1f}" width="{2 * half:.1f}" '
                   f'height="{2 * half:.1f}" fill="{COLUMN_FILL}" stroke="{INK}" '
                   f'stroke-width="{span * 0.0004:.1f}"/>')

    for stair in model.get("stairs") or []:
        x0s, y0s, x1s, y1s = stair["bbox"]
        out.append(f'<rect x="{x0s:.1f}" y="{y0s:.1f}" width="{x1s - x0s:.1f}" '
                   f'height="{y1s - y0s:.1f}" fill="none" stroke="{STAIR}" '
                   f'stroke-width="{span * 0.0012:.1f}"/>')
        count = max(4, int(stair.get("treads") or 8))
        for step in range(1, count):
            t = step / count
            y = y0s + (y1s - y0s) * t
            out.append(f'<line x1="{x0s:.1f}" y1="{y:.1f}" x2="{x1s:.1f}" y2="{y:.1f}" '
                       f'stroke="{STAIR}" stroke-width="{span * 0.0005:.1f}"/>')
        out.append(f'<line x1="{(x0s + x1s) / 2:.1f}" y1="{y0s:.1f}" x2="{(x0s + x1s) / 2:.1f}" '
                   f'y2="{y1s:.1f}" stroke="{STAIR}" stroke-width="{span * 0.0009:.1f}"/>')

    out.append("</g>")

    title_text = html.escape(title or f"{drawing.name} - {model.get('kind', 'plan')}")
    # The form the walls take is part of the reading, so it is printed where the counts are:
    # a frame that says "0 walls" and nothing else leaves the reader to guess whether the
    # drawing has none or the reader could not see them.
    form = model.get("wall_form")
    form_bit = {
        "two_faces": " · walls read as two faces",
        "axis_only": " · walls read as axes, thickness not in source",
        "none": " · no wall face pair in the file",
    }.get(form, "")
    axis_bit = (f" (+{counts.get('walls_axis_only', 0)} axis)"
                if counts.get("walls_axis_only") else "")
    # The bracket has to add up to the number in front of it: doors + windows in walls +
    # unclassified. A window in a curtain wall is not an opening in a wall body - the facade
    # is steel and glass, not a body - so it is a named category of its own outside the
    # bracket. Printed inside it, 12 + 0 + 32 + 84 read as 96 and no reader could trust any
    # number on the page.
    terms = [f"{counts.get('doors', 0)} doors"]
    if counts.get("windows"):
        terms.append(f"{counts['windows']} windows")
    if counts.get("openings_unclassified"):
        terms.append(f"{counts['openings_unclassified']} unclassified")
    parts = [f"{counts.get('walls', 0)} walls{axis_bit}",
             f"{counts.get('openings', 0)} openings ({' + '.join(terms)})"]
    if counts.get("windows_on_curtain_wall"):
        parts.append(f"{counts['windows_on_curtain_wall']} window symbols in curtain walls "
                     f"(not wall openings)")
    if counts.get("windows_unhosted"):
        parts.append(f"{counts['windows_unhosted']} window symbols in no wall")
    # A leaf inside its opening is counted inside it: "2 leaves" beside "1 opening" leaves the
    # reader to wonder whether they belong to it.
    if counts.get("opening_leaves"):
        leaf_bit = f"{counts['opening_leaves']} leaves"
        if counts.get("leaves_unattached"):
            leaf_bit += (f" ({counts['leaves_in_openings']} inside "
                         f"{counts['openings_with_leaves']} openings, "
                         f"{counts['leaves_unattached']} unattached)")
        elif counts.get("openings_with_leaves"):
            held = counts["openings_with_leaves"]
            leaf_bit += f" in {held} opening" + ("" if held == 1 else "s")
        parts.append(leaf_bit)
    if counts.get("grid_lines"):
        # Two counts, two names: a line of the grid and an axis primitive on the page are not
        # the same number, and calling both "grid lines" is how 16 axes went missing.
        grid_bit = (f"{counts.get('grid_lines_model', 0)} grid lines in model"
                    f" + {counts.get('grid_axes_on_paper', 0)} axes on paper")
        if counts.get("grid_axes_bent"):
            grid_bit += f" ({counts['grid_axes_bent']} bent axes counted as their line"
            if counts.get("grid_axes_leads"):
                grid_bit += f", {counts['grid_axes_leads']} bubble leads"
            grid_bit += ")"
        elif counts.get("grid_axes_leads"):
            grid_bit += f" ({counts['grid_axes_leads']} bubble leads not lines)"
        if counts.get("grid_axes_blocks"):
            grid_bit += f" + {counts['grid_axes_blocks']} axis blocks"
    else:
        grid_bit = "no grid"
    rooms_bit = f"{counts.get('rooms', 0)} rooms measured"
    if counts.get("rooms_derived"):
        rooms_bit += f" + {counts['rooms_derived']} derived"
    parts += [grid_bit, f"{counts.get('columns', 0)} columns", f"{counts.get('stairs', 0)} stairs",
              rooms_bit, f"{counts.get('plates', 0)} plates",
              f"{counts.get('curved_walls', 0)} curved{form_bit}"]
    line_one = " · ".join(parts)
    extent = (x0 + margin, y0 + margin, x1 - margin, y1 - margin)
    # A count is a count in any unit; a length is not. When the file declares no unit and its own
    # size does not decide one, the size of this frame is not a measurement and is not printed as
    # metres - 12-.dwg read at 1 mm per unit is 0.19 m across and 193 m across, and only one of
    # those can be written down, so neither is.
    units = model.get("units_detail") or {}
    size_bit = ("size unit_unknown · the file declares no unit and its size fits more than one"
                if units.get("unit_unknown") else
                f"{(extent[2] - extent[0]) / 1000.0:.2f} x {(extent[3] - extent[1]) / 1000.0:.2f} m")
    line_two = (f"{drawing.name} · {model.get('kind', 'plan')} ({model.get('confidence', '')}) · "
                f"{size_bit} · "
                f"units {'unknown' if units.get('unit_unknown') else drawing.meta.get('units', 'mm')}"
                f" · {len(drawing.layers)} layers · "
                f"{len(drawing.prims)} primitives read")
    if not frame:
        out.append("</svg>")
        return "\n".join(out)
    out.append(f'<text x="{x0:.1f}" y="{top + header * 0.55:.1f}" font-family="DejaVu Sans, sans-serif" '
               f'font-size="{font * 1.2:.1f}" fill="{INK}">{title_text}</text>')
    frame_w = x1 - x0
    one_font, wrapped = _fit_line(line_one, font, frame_w)
    rows = ([(wrapped[0], one_font, INK), (wrapped[1], one_font, INK)] if wrapped
            else [(line_one, one_font, INK)])
    two_font, _ = _fit_line(line_two, font * 0.82, frame_w)
    rows.append((line_two, two_font, LABEL))
    # Which unit these numbers are in, and where that unit came from. A unit read off the walls
    # is an inference, and an unresolved unit means no length here is a measurement.
    if units.get("unit_unknown"):
        candidates = ", ".join(units.get("geometry_candidates") or ()) or "none"
        rows.append((f"unit unknown · {units.get('choice_reason')} · candidates {candidates} · "
                     f"counts are counts, but no length, thickness or area on this frame is a "
                     f"measurement", font * 0.72, "#b00020"))
    elif units.get("unresolved"):
        rows.append((f"units unresolved · the header declares {units.get('declared_mm'):g} mm per "
                     f"unit and the walls measure another · no length on this frame is a "
                     f"measurement", font * 0.72, "#b00020"))
    elif units.get("derived_from_walls"):
        basis = ("the file declares none" if not units.get("header_conflict")
                 else f"the header says {units.get('declared_mm'):g} and makes no walls")
        rows.append((f"units {units.get('applied_mm'):g} mm per unit derived from wall thickness "
                     f"({basis}): {units.get('choice_reason')} · every length here leans on that",
                     font * 0.72, ZERO_INK))
    # the coverage ledger, on the frame: a reading that skipped something says so where the
    # numbers are, not in a log nobody opens
    ledger = model.get("ledger") or {}
    if ledger:
        types = ledger.get("types") or {}
        expansion = ledger.get("expansion") or {}
        read_total = sum(v.get("read", 0) for v in types.values())
        unread_total = sum(v.get("unread", 0) for v in types.values())
        kinds = " · ".join(f"{k} {v.get('read', 0)}/{v.get('read', 0) + v.get('unread', 0)}"
                           for k, v in types.items())
        state = ("complete: nothing unread" if ledger.get("complete")
                 else "INCOMPLETE: " + "; ".join(ledger.get("unread") or [])[:160])
        counts = model.get("counts") or {}
        if "primitives" in counts:
            # The number that answers "did anything get lost": of every primitive in the
            # file, how many carry an element in this model. `unread` counted record types
            # the decoder does not support and never said whether a primitive became
            # anything, so it read 0 over a drawing where most of the file was never modelled.
            line_three = (f"coverage · {counts['modelled']}/{counts['primitives']} primitives "
                          f"carry an element · {counts['unmodelled']} do not · "
                          f"record types {read_total}/{read_total + unread_total} read · "
                          f"blocks depth {expansion.get('max_depth', 0)} "
                          f"({expansion.get('blocks_expanded', 0)} expanded)")
            colour = LABEL if counts["unmodelled"] == 0 else "#b00020"
        else:
            line_three = (f"ledger · {read_total}/{read_total + unread_total} read ({kinds}) · "
                          f"blocks depth {expansion.get('max_depth', 0)} "
                          f"({expansion.get('blocks_expanded', 0)} expanded) · {state}")
            colour = LABEL if ledger.get("complete") else "#b00020"
        three_font, _ = _fit_line(line_three, font * 0.72, frame_w)
        rows.append((line_three, three_font, colour))
    # Every zero, with the line that says what was counted instead of it.
    for note in notes:
        note_font, _ = _fit_line(note, font * 0.72, frame_w)
        rows.append((note, note_font, ZERO_INK))
    step = 0.84 / max(len(rows), 1)
    for index, (text, size, colour) in enumerate(rows):
        out.append(f'<text x="{x0:.1f}" y="{-y0 + footer * (0.14 + step * index):.1f}" '
                   f'font-family="DejaVu Sans, sans-serif" font-size="{size:.1f}" '
                   f'fill="{colour}">{html.escape(text)}</text>')
    out.append("</svg>")
    return "\n".join(out)
