"""What a sheet says it is, read before anything geometric is read off it.

A drawing called `12-` was measured for half a day as if it were a plan: it has 20,174 lines, one
large hatch and 952 small closed shapes, and no band anywhere. Its title block says what it is in
two lines, and those two lines were sitting in the file the whole time. Identity first, geometry
after.

The Arabic in these files is written with a Latin code page: the draughtsman typed on an Arabic
keyboard and the file recorded the Latin keys. `r'hU vXsD` is `قطاع رأسي` - vertical section - and
that is a fact about the file, not a guess, because the eight letters map one for one.
"""

import re

#: An Arabic 101 keyboard, key for key. The file stores the Latin key; this is the letter that
#: key carries.
_KEYBOARD = {
    "q": "ض", "w": "ص", "e": "ث", "r": "ق", "t": "ف", "y": "غ", "u": "ع", "i": "ه",
    "o": "خ", "p": "ح", "a": "ش", "s": "س", "d": "ي", "f": "ب", "g": "ل", "h": "ا",
    "j": "ت", "k": "ن", "l": "م", ";": "ك", "'": "ط", "z": "ئ", "x": "ء", "c": "ؤ",
    "v": "ر", "b": "لا", "n": "ى", "m": "ة", ",": "و", ".": "ز", "[": "ج", "]": "د",
    "\\": "ذ", "`": "ذ", "/": "ظ",
}

#: What a sheet shows, by the words its own title block uses.
_SHOWS = (
    ("قطاع", "section"),
    ("مسقط", "plan"),
    ("مخطط", "plan"),
    ("تفاصيل", "details"),
    ("تفصيل", "detail"),
    ("واجهة", "elevation"),
    ("منسوب", "levels"),
    ("جدول", "schedule"),
)

#: ISO sheet sizes in millimetres, portrait and landscape.
_SHEETS = (("A4", 210.0, 297.0), ("A3", 297.0, 420.0), ("A2", 420.0, 594.0),
           ("A1", 594.0, 841.0), ("A0", 841.0, 1189.0))

#: The border a sheet carries around its drawing area. The paper is the frame plus this margin on
#: every side, and the widths here are the ones files use in practice: the answer names the one it
#: took, so a 20 mm border and a 10 mm border are two answers rather than a guess between them.
_MARGINS_MM = (10.0, 15.0, 20.0, 25.0)

#: A paper is called by its ISO name when both sides are within this many millimetres of it. Past
#: that the file keeps "no_iso_match" and the answer says which size it came closest to and by how
#: much: "closest is A1, 5.0 mm off" is something a person can act on; "no match" alone is not.
_PAPER_TOLERANCE_MM = 3.0


def _registration_marks(drawing) -> list:
    """Where two short lines cross: the registration crosses at a sheet's four corners.

    A sheet is printed with a cross outside each corner of the drawing frame, and the crosses are
    the paper's own edge - measured, not inferred from a border width. Each cross is two short
    lines, 2 to 80 mm, so a wall or a border line is not one, and only a crossing counts.
    """
    verticals, horizontals = [], []
    for prim in drawing.prims:
        if prim.get("type") != "line":
            continue
        pts = prim.get("pts") or []
        if len(pts) < 2:
            continue
        (ax, ay), (bx, by) = pts[0], pts[1]
        length = ((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5
        if length < 2.0 or length > 80.0:
            continue
        if abs(ax - bx) < 0.01:
            verticals.append((ax, min(ay, by), max(ay, by)))
        elif abs(ay - by) < 0.01:
            horizontals.append((ay, min(ax, bx), max(ax, bx)))
    marks = []
    for x, y0, y1 in verticals:
        for y, x0, x1 in horizontals:
            if x0 - 0.5 <= x <= x1 + 0.5 and y0 - 0.5 <= y <= y1 + 0.5:
                marks.append((x, y))
    return marks


def _measured_paper(box, marks, reach: float = 100.0):
    """The paper the registration crosses draw around one frame, or None.

    One cross sits outside each corner of the frame, so each corner's quadrant holds that corner's
    cross and the four of them are the paper. The farthest mark in a quadrant is the one taken: a
    mark close to the corner is a title-block tick, and the paper's corner is the one at the
    outside. A quadrant with no mark is not measured, and the frame-plus-border path answers.
    """
    x0, y0, x1, y1 = box
    corners = []
    for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
        near = []
        for mx, my in marks:
            dx = (x0 - mx) if sx < 0 else (mx - x1)
            dy = (y0 - my) if sy < 0 else (my - y1)
            if dx <= 0 or dy <= 0:
                continue
            if max(dx, dy) > reach:
                continue
            near.append((max(dx, dy), mx, my))
        if not near:
            return None
        near.sort()
        corners.append((near[-1][1], near[-1][2]))
    xs = [corner[0] for corner in corners]
    ys = [corner[1] for corner in corners]
    return (min(xs), min(ys), max(xs), max(ys))


def _closest_iso(short: float, long_: float):
    """The ISO size nearest a measured paper, and how far off it is in millimetres."""
    best = min(_SHEETS, key=lambda s: max(abs(short - s[1]), abs(long_ - s[2])))
    return best[0], max(abs(short - best[1]), abs(long_ - best[2])), best[1], best[2]


def _paper_for(box, marks, mm_per_unit):
    """The paper one frame was printed on: its size in millimetres, its name, and the witness.

    The paper does not depend on the scale. A sheet that carries a plan at 1:100 and a detail at
    1:1 is one sheet, and the views inside it are not the sheet: a sheet's size is its size
    whatever is drawn on it. Two witnesses, in order: the registration crosses at its corners,
    which are the paper's own edge; and failing those, the frame plus a border of the widths
    files use. Whichever lands closer is the answer, and the answer says which one it was.
    """
    if mm_per_unit is None:
        return {"paper": None, "paper_width_mm": None, "paper_height_mm": None,
                "paper_orientation": None, "paper_box": None, "paper_source": None,
                "paper_reason": (f"the frame measures {box[2] - box[0]:.1f} x "
                                 f"{box[3] - box[1]:.1f} units and nothing in the file says what "
                                 f"a unit is worth on paper, so no size in millimetres follows")}
    best = None
    measured = _measured_paper(box, marks)
    if measured:
        # The sheet's own axes: width is the side along x, height the side along y. A list of two
        # numbers sorted small-to-large is how a landscape sheet and a portrait sheet become the
        # same two numbers, and how a sheet gets drawn turned ninety degrees.
        width, height = ((measured[2] - measured[0]) * mm_per_unit,
                         (measured[3] - measured[1]) * mm_per_unit)
        short, long_ = sorted((width, height))
        name, off, _, _ = _closest_iso(short, long_)
        best = {"width": width, "height": height, "name": name, "off": off,
                "box": measured,
                "source": (f"the registration crosses at the sheet's corners, "
                           f"{width:.2f} x {height:.2f} mm apart")}
        # A measurement that lands on a sheet size is the answer: the border below is a guess that
        # can match an ISO size by luck, and luck does not outrank the paper's own edge.
        if off <= _PAPER_TOLERANCE_MM:
            return {"paper": name, "paper_width_mm": round(width, 1),
                    "paper_height_mm": round(height, 1),
                    "paper_orientation": _orientation(width, height),
                    "paper_box": best["box"],
                    "paper_source": best["source"], "paper_reason": None}
    for margin in _MARGINS_MM:
        width = (box[2] - box[0]) * mm_per_unit + 2 * margin
        height = (box[3] - box[1]) * mm_per_unit + 2 * margin
        short, long_ = sorted((width, height))
        name, off, _, _ = _closest_iso(short, long_)
        if best is None or off < best["off"] - 0.001:
            grown = margin / mm_per_unit      # the margin is millimetres; the box is in units
            best = {"width": width, "height": height, "name": name, "off": off,
                    "box": (box[0] - grown, box[1] - grown, box[2] + grown, box[3] + grown),
                    "source": (f"the frame {(box[2] - box[0]) * mm_per_unit:.1f} x "
                               f"{(box[3] - box[1]) * mm_per_unit:.1f} mm plus a "
                               f"{margin:.0f} mm border")}
    # The size keeps the sheet's own orientation: a 841 x 594 sheet is landscape, and reporting it
    # as 594 x 841 turns a landscape sheet into a portrait one.
    if best["off"] <= _PAPER_TOLERANCE_MM:
        return {"paper": best["name"], "paper_width_mm": round(best["width"], 1),
                "paper_height_mm": round(best["height"], 1),
                "paper_orientation": _orientation(best["width"], best["height"]),
                "paper_box": best["box"],
                "paper_source": best["source"], "paper_reason": None}
    name, off, iso_short, iso_long = _closest_iso(*sorted((best["width"], best["height"])))
    return {"paper": "no_iso_match", "paper_width_mm": round(best["width"], 1),
            "paper_height_mm": round(best["height"], 1),
            "paper_orientation": _orientation(best["width"], best["height"]),
            "paper_box": best["box"],
            "paper_source": best["source"],
            "paper_reason": (f"closest is {name} ({iso_short:.0f} x {iso_long:.0f} mm), "
                             f"{off:.1f} mm off, from {best['source']}")}


def _orientation(width: float, height: float) -> str:
    """Which way the sheet lies, from the two sides as the sheet draws them.

    The long side is the sheet's own: 26-3's crosses are 841.00 mm apart along x and 594.00 mm
    along y, so the sheet is landscape in the file. The field is stated, not left for a reader to
    infer by comparing two numbers that may be in either order.
    """
    if abs(width - height) <= 1.0:
        return "square"
    return "landscape" if width > height else "portrait"


def _view_scales(box, viewports, units_mm, labels):
    """The area each scale covers on one sheet, measured from the viewports themselves.

    A viewport carries the scale it shows and the size of the window it shows it in, so the area a
    scale covers on the sheet is read, not guessed from the labels: 26-3 writes 1:1, 1:100 and
    1:200 in one title-block column with no rectangle separating the views they name, and a rule
    that tied an entity to its nearest label would be inventing an answer there.

    A layout's own viewport is larger than the paper and is not a view of the sheet, so a window
    that does not fit inside the frame is not counted. Two layers drawing the same window are one
    view, not two.
    """
    if not units_mm:
        return [], []
    x0, y0, x1, y1 = box
    rows, counted = {}, []
    for prim in viewports:
        width, height = prim.get("paper_width_mm"), prim.get("paper_height_mm")
        centre = prim.get("paper_center_mm") or (prim.get("pts") or [None])[0]
        custom = prim.get("custom_scale_paper_to_model")
        if not (width and height and centre and custom):
            continue
        cx, cy = centre[0], centre[1]
        if not (x0 - 2.0 <= cx - width / 2 and cx + width / 2 <= x1 + 2.0
                and y0 - 2.0 <= cy - height / 2 and cy + height / 2 <= y1 + 2.0):
            continue
        scale = f"1:{round(units_mm / custom)}"
        if labels and scale not in labels:
            continue
        key = (round(cx, 1), round(cy, 1), round(width, 1), round(height, 1), scale)
        if key in rows:
            continue
        rows[key] = {"scale": scale, "paper_area_mm2": round(width * height, 1)}
        counted.append({"scale": scale,
                        "paper_center_mm": [round(cx, 3), round(cy, 3)],
                        "paper_width_mm": round(width, 3), "paper_height_mm": round(height, 3),
                        "custom_scale_paper_to_model": custom,
                        "model_view_center_mm": prim.get("model_view_center_mm"),
                        "model_view_height_mm": prim.get("model_view_height_mm"),
                        "view_twist_deg": prim.get("view_twist_deg")})
    out = {}
    for row in rows.values():
        slot = out.setdefault(row["scale"], {"scale": row["scale"], "paper_area_mm2": 0.0,
                                            "views": 0})
        slot["paper_area_mm2"] = round(slot["paper_area_mm2"] + row["paper_area_mm2"], 1)
        slot["views"] += 1
    return sorted(out.values(), key=lambda row: (-row["paper_area_mm2"], row["scale"])), counted


def _mm_per_unit(width: float, height: float, denominator):
    """How many paper millimetres one frame unit is worth, and the evidence for it.

    The frame layer either draws the sheet itself - 26-3's frames are 796 and 558 units, a sheet,
    not a model, so a unit there is a paper millimetre - or it draws the model with a frame around
    it, and then the scale written in the frame is what turns model units into paper.
    """
    if 150.0 <= width <= 1300.0 and 150.0 <= height <= 1300.0:
        return 1.0, (f"the frame layer draws the sheet itself: {width:.1f} x {height:.1f} units "
                     f"is a sheet, not a model, so one unit is one paper millimetre")
    if denominator:
        return 1.0 / denominator, (f"the frame is drawn around the model in model units, and the "
                                   f"scale written in it, 1:{denominator:g}, is what turns model "
                                   f"units into paper millimetres")
    return None, None


def _has_arabic(text: str) -> bool:
    return any("\u0600" <= char <= "\u06ff" for char in text)


def decode_keyboard(text: str) -> str:
    """The Arabic the draughtsman typed, from the Latin keys the file kept.

    Only the characters the keyboard carries are translated; digits, punctuation and anything
    already in Arabic are left as they are, so a decoded title is still readable when it is half
    numbers.
    """
    if not text:
        return ""
    if _has_arabic(text):
        # Already Arabic: the file kept the letters, not the keys. Running the keyboard over it
        # a second time turned 26-3's title block into "ةÆف لا»ىل" - a decode applied to text
        # that never needed one is worse than no decode at all.
        return text
    out = []
    for char in text:
        out.append(_KEYBOARD.get(char.lower(), char))
    return "".join(out)


# The words that name a scale, after the keyboard decode: 08-.dwg writes "مقياس الرسم" with an
# Arabic keyboard on an English layout, so the file carries "lrdhS HgvsL" and only the decode
# reads it. Latin words are matched in any case.
_SCALE_WORDS = re.compile(r"مقياس|SCALE|PLOTSCALE|ESC\.", re.IGNORECASE)
_NUMBER = re.compile(r"\d{1,4}")


def _scale_pairs(texts: list, frame_layers: set) -> list:
    """A scale written as two numbers on one line beside the words that name it.

    08-.dwg writes "1" and "100" as separate texts, twice, under "مقياس الرسم". As free text the
    pair is invisible and the field said the sheet has no scale. As a pair it is one scale, and
    the conditions are what keep a dimension, a sheet number or two unrelated notes from being
    read as one: both numbers on the frame layer, on one line, close together, forming a ratio a
    sheet can carry, and near the words that say it is a scale.
    """
    labels = []
    for prim in texts:
        if _SCALE_WORDS.search(decode_keyboard((prim.get("text") or "").strip())):
            point = prim.get("insertion_pt") or (prim.get("pts") or [None])[0]
            if point:
                labels.append(point)
    if not labels:
        return []
    numbers = []
    for prim in texts:
        raw = (prim.get("text") or "").strip()
        if prim.get("layer") not in frame_layers or not _NUMBER.fullmatch(raw):
            continue
        point = prim.get("insertion_pt") or (prim.get("pts") or [None])[0]
        if not point:
            continue
        height = prim.get("height") or prim.get("height_mm") or 1.0
        numbers.append({"text": raw, "value": int(raw), "point": point, "height": height,
                        "layer": prim.get("layer")})
    out = []
    for i, first in enumerate(numbers):
        for second in numbers[i + 1:]:
            height = max(first["height"], second["height"]) or 1.0
            dy = abs(first["point"][1] - second["point"][1])
            gap = abs(first["point"][0] - second["point"][0])
            if dy > 0.5 * height or gap > 8.0 * height:
                continue
            low, high = sorted((first["value"], second["value"]))
            if low < 1 or high > 5000 or low > 100 or high % low:
                continue
            middle = ((first["point"][0] + second["point"][0]) / 2.0,
                      (first["point"][1] + second["point"][1]) / 2.0)
            near = min(max(abs(label[0] - middle[0]), abs(label[1] - middle[1]))
                       for label in labels)
            if near > 20.0 * height:
                continue
            out.append({"text": f"{first['text']} {second['text']}",
                        "scale": f"1:{high // low}", "layer": first["layer"],
                        "inside_frame": True, "written_as": "two adjacent numbers",
                        "label_distance_mm": round(near, 1),
                        "at": (round(middle[0], 1), round(middle[1], 1))})
    return out


def _sheet_size(width_mm: float, height_mm: float) -> str:
    short, long_ = sorted((width_mm, height_mm))
    for name, w, h in _SHEETS:
        if abs(short - w) <= 8.0 and abs(long_ - h) <= 8.0:
            return name
    return f"{short:.0f}x{long_:.0f} mm"


def _line_rectangles(drawing, frame_layers: set, tolerance: float = 2.0) -> int:
    """Rectangles a frame layer draws out of separate lines: two horizontals and two verticals
    whose ends meet at four corners. A count, not a choice - overlapping boxes are why the frame
    is not identified, and a number says how many were looked at."""
    horizontals, verticals = [], []
    for prim in drawing.prims:
        if prim.get("layer") not in frame_layers:
            continue
        points = prim.get("pts") or []
        if prim.get("type") == "line" and len(points) >= 2:
            pairs = [(points[0], points[-1])]
        elif prim.get("type") == "poly":
            pairs = list(zip(points, points[1:]))
        else:
            pairs = []
        for a, b in pairs:
            if abs(a[1] - b[1]) <= tolerance and abs(a[0] - b[0]) > tolerance:
                horizontals.append((min(a[0], b[0]), max(a[0], b[0]), a[1]))
            elif abs(a[0] - b[0]) <= tolerance and abs(a[1] - b[1]) > tolerance:
                verticals.append((min(a[1], b[1]), max(a[1], b[1]), a[0]))
    boxes = set()
    for index, first in enumerate(horizontals):
        for second in horizontals[index + 1:]:
            if abs(first[2] - second[2]) <= tolerance:
                continue
            x0, x1 = max(first[0], second[0]), min(first[1], second[1])
            if x1 - x0 <= tolerance:
                continue
            y0, y1 = min(first[2], second[2]), max(first[2], second[2])
            if (any(abs(v[2] - x0) <= tolerance and v[0] <= y0 + tolerance
                    and v[1] >= y1 - tolerance for v in verticals)
                    and any(abs(v[2] - x1) <= tolerance and v[0] <= y0 + tolerance
                            and v[1] >= y1 - tolerance for v in verticals)):
                boxes.add((round(x0), round(y0), round(x1), round(y1)))
    return len(boxes)


def sheets(drawing, units_mm=None) -> dict:
    """The paper the file was printed on, one sheet at a time.

    A file can hold more than one sheet - 08-.dwg holds two, side by side in model space - and the
    file's whole extent divided by its scale gives 2,058 mm, a sheet that does not exist. The frame
    is the unit, not the file: each frame is measured on its own, and each frame takes the scale
    written inside it and no other. A frame whose scale cannot be read says so by name; a frame
    whose paper matches no ISO size says that by name too, with its measured size, because a size
    name that is nearly right is worse than no name at all.
    """
    frame_layers = {name for name, state in (drawing.layers or {}).items()
                    if (state or {}).get("role") == "frame"}
    read = _identity_core(drawing)
    marks = _registration_marks(drawing)
    viewports = [prim for prim in drawing.prims if prim.get("type") == "viewport"]
    candidates = []
    for prim in drawing.prims:
        if prim.get("layer") not in frame_layers or not prim.get("closed"):
            continue
        points = prim.get("pts") or []
        if len(points) < 4:
            continue
        xs = [q[0] for q in points]; ys = [q[1] for q in points]
        width, height = max(xs) - min(xs), max(ys) - min(ys)
        if width < 100.0 or height < 100.0:
            continue
        candidates.append({"id": prim.get("id"), "layout": prim.get("layout"),
                           "box": (min(xs), min(ys), max(xs), max(ys)),
                           "width": width, "height": height, "area": width * height})
    if not candidates:
        # A frame drawn as four lines is a frame this reader has not identified yet, and the count
        # of what it looked at belongs in the answer: a zero here would say the file has no sheet.
        return {"count": 0, "reason": "frame_not_identified",
                "candidates": _line_rectangles(drawing, frame_layers),
                "detail": "no closed polyline on a frame layer; the frame is drawn as separate "
                          "lines and the rectangles they form overlap, so none is chosen"}
    largest = max(candidate["area"] for candidate in candidates)

    def inside(outer, inner):
        return (inner["box"][0] >= outer["box"][0] - 1 and inner["box"][1] >= outer["box"][1] - 1
                and inner["box"][2] <= outer["box"][2] + 1 and inner["box"][3] <= outer["box"][3] + 1)

    # A title block is a rectangle inside the sheet, and a sheet inside a sheet is not a sheet.
    outer = [candidate for candidate in candidates
             if candidate["area"] >= 0.2 * largest
             and not any(inside(other, candidate) and other is not candidate
                         and other["area"] > candidate["area"] for other in candidates)]
    # The sheet is the layout, not the frame. 26-3 draws two layouts - D01 and B01 - at the same
    # box, so a frame taken by position gives one sheet two names or two sheets one name, and the
    # page draws A01's sheet with D01's frame. The largest frame in a layout is that sheet's
    # frame; the inner border and the title block are rectangles inside it, not other sheets.
    grouped = {}
    for candidate in sorted(outer, key=lambda c: (-c["box"][1], c["box"][0])):
        layout = candidate.get("layout")
        grouped.setdefault(layout if layout else f"(frame:{candidate['id']})", []).append(candidate)
    chosen = [max(group, key=lambda c: c["area"]) for group in grouped.values()]
    chosen.sort(key=lambda c: (-c["box"][1], c["box"][0]))
    # A layout the file declares and draws no frame for is a sheet with no bounds, and it is named
    # rather than left out: a count that skips it is a count that looks complete and is not.
    for row in ((drawing.meta or {}).get("layouts") or []):
        name = row.get("name") if isinstance(row, dict) else None
        if name and name not in grouped:
            chosen.append({"id": None, "layout": name, "box": None, "width": None,
                           "height": None, "area": 0.0, "declared_only": True})
    sheets_out = []
    for frame in chosen:
        if frame.get("declared_only"):
            sheets_out.append({
                "layout": frame["layout"], "frame": None,
                "frame_width_mm": None, "frame_height_mm": None, "frame_box_mm": None,
                "drawn_width_mm": None, "drawn_height_mm": None,
                "scale": None,
                "scale_reason": "the layout declares no frame on a frame layer",
                "paper": None, "paper_width_mm": None, "paper_height_mm": None,
                "paper_orientation": None, "paper_box_mm": None,
                "paper_source": None,
                "paper_reason": "no frame was drawn for this layout, so it has no bounds and no "
                                "paper",
                "views": [], "views_reason": "no frame, so no window can be inside it"})
            continue
        x0, y0, x1, y1 = frame["box"]
        points = [q for prim in drawing.prims if prim.get("layer") not in frame_layers
                  for q in (prim.get("pts") or ())
                  if x0 <= q[0] <= x1 and y0 <= q[1] <= y1]
        scales = [c for c in (read.get("scale_candidates") or [])
                  if c.get("at") and x0 <= c["at"][0] <= x1 and y0 <= c["at"][1] <= y1]
        distinct = sorted({c["scale"] for c in scales}, key=lambda v: int(v.split(":")[1]))
        denominator = int(distinct[0].split(":")[1]) if len(distinct) == 1 else None
        mm_per_unit, unit_source = _mm_per_unit(frame["width"], frame["height"], denominator)
        factor = mm_per_unit if mm_per_unit is not None else 1.0
        paper = _paper_for(frame["box"], marks, mm_per_unit)
        # The paper's own bounds, in the same space as `frame_box_mm` and through the same
        # conversion: a paper box in one space and a frame box in another is a sheet drawn
        # somewhere the drawing never put it. The four registration crosses are the sheet's four
        # corners, so this is the bounds, not a single anchor point.
        box = paper.pop("paper_box", None)
        paper["paper_box_mm"] = (None if (box is None or mm_per_unit is None) else
                                 [round(box[0] * factor, 1), round(box[1] * factor, 1),
                                  round(box[2] * factor, 1), round(box[3] * factor, 1)])
        sheet = {"layout": frame.get("layout"), "frame": frame["id"],
                 "frame_width_mm": (None if mm_per_unit is None
                                    else round(frame["width"] * factor, 1)),
                 "frame_height_mm": (None if mm_per_unit is None
                                     else round(frame["height"] * factor, 1)),
                 # Where the sheet sits, in millimetres: a size alone does not say where the
                 # content goes, and a sheet drawn at the origin is a different drawing.
                 "frame_box_mm": (None if mm_per_unit is None else
                                  [round(x0 * factor, 1), round(y0 * factor, 1),
                                   round(x1 * factor, 1), round(y1 * factor, 1)])}
        if not points:
            sheet.update({"drawn_width_mm": None, "drawn_height_mm": None,
                          "scale": None, "scale_reason": "nothing is drawn inside this frame",
                          "scale_unit_source": unit_source})
            sheet.update(paper)
            sheets_out.append(sheet)
            continue
        xs = [q[0] for q in points]; ys = [q[1] for q in points]
        drawn = (max(xs) - min(xs), max(ys) - min(ys))
        sheet["drawn_width_mm"] = round(drawn[0] * factor, 1)
        sheet["drawn_height_mm"] = round(drawn[1] * factor, 1)
        sheet["scale_unit_source"] = unit_source
        views, windows = _view_scales(frame["box"], viewports, units_mm, distinct)
        sheet["views"] = windows
        if not windows:
            # A sheet with no window is a sheet with nothing to draw in it, and that is a fact
            # about the file worth naming: it is not an empty list for the shell to guess about.
            sheet["views_reason"] = ("no viewport on this sheet has a window that fits inside "
                                     "its frame")
        if len(distinct) != 1 and views:
            primary = views[0]
            runner = views[1] if len(views) > 1 else None
            if runner and (primary["paper_area_mm2"] - runner["paper_area_mm2"]) \
                    < 0.10 * primary["paper_area_mm2"]:
                # No single scale, and every scale still named: a null alone says "unknown", and
                # this is known - two views, two scales, and the area each one covers.
                sheet["scale"] = None
                sheet["scales"] = [dict(row) for row in views]
                sheet["scale_reason"] = (
                    f"no single scale: {primary['scale']} covers "
                    f"{primary['paper_area_mm2']:.0f} mm2 in {primary['views']} view(s) and "
                    f"{runner['scale']} covers {runner['paper_area_mm2']:.0f} mm2 in "
                    f"{runner['views']} view(s), within 10 percent of each other")
                sheet.update(paper)
                sheets_out.append(sheet)
                continue
            others = [row for row in views if row["scale"] != primary["scale"]]
            for label in distinct:
                if label != primary["scale"] and not any(row["scale"] == label for row in others):
                    # A scale the sheet writes and no view on it carries: named, with no area,
                    # rather than dropped or given an area it does not have.
                    others.append({"scale": label, "paper_area_mm2": None, "views": 0})
            sheet["scale"] = primary["scale"]
            sheet["scale_reason"] = None
            sheet["scale_source"] = (
                f"the viewports' own scale and paper area: {primary['scale']} covers "
                f"{primary['paper_area_mm2']:.0f} mm2 on the sheet in {primary['views']} view(s)")
            # One list of every scale on the sheet with the area it covers, the primary first:
            # `scale` names the primary, `scales` names them all, and there is no third field
            # holding the same list under another name.
            sheet["scales"] = [dict(primary)] + sorted(
                others, key=lambda row: (-(row["paper_area_mm2"] or 0.0), row["scale"]))
            sheet.update(paper)
            sheets_out.append(sheet)
            continue
        if len(distinct) != 1:
            sheet["scale"] = None
            sheet["scale_reason"] = ("no scale is written inside this frame" if not distinct
                                     else "more than one scale inside this frame: "
                                          + ", ".join(distinct))
            sheet.update(paper)
            sheets_out.append(sheet)
            continue
        sheet["scale"] = distinct[0]
        sheet["scale_reason"] = None
        sheet.update(paper)
        # The content is what is drawn inside the frame, in paper millimetres: the views are
        # already scaled to the sheet, so the content's size is the frame's unit converted once.
        sheet["content_width_mm"] = round(drawn[0] * factor, 1)
        sheet["content_height_mm"] = round(drawn[1] * factor, 1)
        sheets_out.append(sheet)
    return {"count": len(sheets_out), "sheets": sheets_out,
            "reason": None if sheets_out else "frame_not_identified",
            "candidates": len(candidates)}

def _identity_core(drawing) -> dict:
    """Project, sheet title, scale, sheet size and what the sheet shows, from its own text.

    Every field is either read from the file or absent with the reason: a sheet whose title block
    carries no scale says so, and no scale is inferred from the geometry here - that is the units
    path's job, and it has its own evidence to answer with.
    """
    frame_layers = {name for name, state in (drawing.layers or {}).items()
                    if (state or {}).get("role") == "frame"}
    texts = [prim for prim in drawing.prims
             if prim.get("type") == "text" and (prim.get("text") or "").strip()]
    on_frame = [prim for prim in texts if prim.get("layer") in frame_layers]
    titles = [decode_keyboard(prim["text"].strip()) for prim in on_frame]
    every_text = [decode_keyboard(prim["text"].strip()) for prim in texts]

    # The scale is read from its own place - inside the sheet's frame - and never from free text
    # anywhere in the file. 26-3 matched "1:1" somewhere in a note and that was reported as the
    # sheet's scale, which put a 151,400 mm sheet in the answer. Two candidates are two answers
    # and the field says so rather than choosing between them.
    frame_box = None
    frame_prims = [prim for prim in drawing.prims if prim.get("layer") in frame_layers
                   and prim.get("type") in ("line", "poly")]
    if frame_prims:
        xs = [q[0] for prim in frame_prims for q in (prim.get("pts") or ())]
        ys = [q[1] for prim in frame_prims for q in (prim.get("pts") or ())]
        if xs and ys:
            frame_box = (min(xs), min(ys), max(xs), max(ys))
    candidates = []
    for prim in texts:
        match = re.search(r"1\s*[:/]\s*(\d{1,4})\b", prim["text"].strip())
        if not match:
            continue
        point = prim.get("insertion_pt") or (prim.get("pts") or [None])[0]
        inside = None
        if frame_box and isinstance(point, (list, tuple)) and len(point) >= 2:
            inside = (frame_box[0] - 1 <= point[0] <= frame_box[2] + 1
                      and frame_box[1] - 1 <= point[1] <= frame_box[3] + 1)
        candidates.append({"text": prim["text"].strip(), "scale": f"1:{match.group(1)}",
                           "layer": prim.get("layer"), "inside_frame": inside,
                           "at": (round(point[0], 1), round(point[1], 1))
                           if isinstance(point, (list, tuple)) and len(point) >= 2 else None})
    # A scale is also written as two numbers on one line - "1" then "100" beside the words that
    # name it - which is how 08-.dwg writes its scale, twice. The pair is a candidate beside the
    # one-line scale, so two different pairs are still two answers.
    candidates.extend(_scale_pairs(texts, frame_layers))
    # The same label is read once per instance, so one "1:100" written in a title block arrived
    # four times and the count beside it said four scales were written. A candidate is one label
    # at one place: the same scale at the same point on the same layer is one, and the count
    # beside it then means what it says.
    _seen, _unique = set(), []
    for candidate in candidates:
        key = (candidate.get("scale"), candidate.get("at"), candidate.get("layer"))
        if key in _seen:
            continue
        _seen.add(key)
        _unique.append(candidate)
    candidates = _unique
    inside_candidates = [c for c in candidates if c["inside_frame"] is not False] or candidates
    # A text that IS a scale ("1:125") outranks one that mentions one in a sentence.
    exact = [c for c in inside_candidates if re.fullmatch(r"1\s*[:/]\s*\d{1,4}", c["text"])]
    if exact:
        inside_candidates = exact
    scale = None
    ambiguous = False
    _distinct = {c["scale"] for c in inside_candidates}
    if len(_distinct) == 1:
        # One scale written more than once on a sheet is still one scale; two different scales
        # are two answers, and that is what the field refuses to choose between.
        scale = inside_candidates[0]["scale"]
    elif len(_distinct) > 1:
        ambiguous = True
    # The witness travels with the answer: what the file wrote, where it wrote it, whether that
    # was inside the frame, and whether it was one text or two numbers beside the scale's words.
    scale_source = ({"text": inside_candidates[0]["text"], "layer": inside_candidates[0]["layer"],
                     "inside_frame": inside_candidates[0]["inside_frame"],
                     "written_as": inside_candidates[0].get("written_as", "one text"),
                     "candidates": len(inside_candidates)}
                    if inside_candidates else None)

    shown = sorted({label for word, label in _SHOWS
                    for text in titles + every_text[:200] if word in text})

    return {
        "project": titles[0] if titles else None,
        "sheet_title": titles[1] if len(titles) > 1 else None,
        "all_title_block_text": titles,
        "scale": scale,
        "scale_ambiguous": ambiguous,
        "scale_candidates": inside_candidates,
        "scale_source": scale_source,
        # A sheet with a general scale and a detail scale is the normal case, not a fault: the
        # reason names every scale it found and where, because "ambiguous" alone tells the reader
        # nothing they can act on.
        "scale_reason": (None if scale else
                         (f"more than one scale is written on the sheet and the field will not "
                          f"choose between them: "
                          + ", ".join(f"{value} ({sum(1 for c in inside_candidates if c['scale'] == value)}"
                                      f" written, layer(s) "
                                      f"{', '.join(sorted({str(c['layer']) for c in inside_candidates if c['scale'] == value}))})"
                                      for value in sorted({c["scale"] for c in inside_candidates},
                                                          key=lambda v: int(v.split(":")[1])))
                          if ambiguous
                          else "no scale is written inside the sheet's frame")),
        "shows": shown,
        "shows_reason": None if shown else "no word in the sheet's own text says what it shows",
        "source": "text on the sheet's frame layer, decoded from the Latin keys the file kept",
    }


def identity(drawing) -> dict:
    """The sheet's own text, and the size of the paper it was printed on.

    The size is the paper, measured once per frame - never the box around every frame in the file.
    26-3 read 688 x 879 mm that way, a size no sheet has: it was the box around four frames, two
    of them side by side. A file that holds four sheets has four papers, and it says so instead of
    answering with a size that belongs to nothing.
    """
    out = _identity_core(drawing)
    read = sheets(drawing)
    if read.get("count") == 1:
        one = read["sheets"][0]
        width, height = one.get("paper_width_mm"), one.get("paper_height_mm")
        if one.get("paper") and one["paper"] != "no_iso_match":
            out["sheet_size"] = one["paper"]
        elif width and height:
            out["sheet_size"] = f"{width:.0f}x{height:.0f} mm"
        else:
            out["sheet_size"] = None
            out["sheet_size_reason"] = one.get("paper_reason")
    else:
        out["sheet_size"] = None
        out["sheet_size_reason"] = (f"the file holds {read.get('count')} sheets; each one's paper "
                                    f"is in `sheets`, and a size for the whole file is not a thing "
                                    f"that exists")
    return out
