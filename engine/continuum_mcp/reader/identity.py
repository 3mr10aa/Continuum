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


def sheets(drawing) -> dict:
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
    read = identity(drawing)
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
        candidates.append({"id": prim.get("id"), "box": (min(xs), min(ys), max(xs), max(ys)),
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
    sheets_out = []
    for frame in sorted(outer, key=lambda c: (-c["box"][1], c["box"][0])):
        x0, y0, x1, y1 = frame["box"]
        points = [q for prim in drawing.prims if prim.get("layer") not in frame_layers
                  for q in (prim.get("pts") or ())
                  if x0 <= q[0] <= x1 and y0 <= q[1] <= y1]
        if not points:
            sheets_out.append({"frame": frame["id"], "size_mm": None,
                               "scale": None, "scale_reason": "nothing is drawn inside this frame",
                               "paper": "no_iso_match",
                               "paper_width_mm": None, "paper_height_mm": None})
            continue
        xs = [q[0] for q in points]; ys = [q[1] for q in points]
        drawn = (max(xs) - min(xs), max(ys) - min(ys))
        scales = [c for c in (read.get("scale_candidates") or [])
                  if c.get("at") and x0 <= c["at"][0] <= x1 and y0 <= c["at"][1] <= y1]
        distinct = sorted({c["scale"] for c in scales}, key=lambda v: int(v.split(":")[1]))
        if len(distinct) != 1:
            sheets_out.append({
                "frame": frame["id"],
                "frame_width_mm": round(frame["width"], 1),
                "frame_height_mm": round(frame["height"], 1),
                "drawn_width_mm": round(drawn[0], 1),
                "drawn_height_mm": round(drawn[1], 1),
                "scale": None,
                "scale_reason": ("no scale is written inside this frame" if not distinct
                                 else f"more than one scale inside this frame: {', '.join(distinct)}"),
                "paper": "no_iso_match",
                "paper_width_mm": None, "paper_height_mm": None})
            continue
        denominator = int(distinct[0].split(":")[1])
        # The frame is the sheet's edge, so the frame divided by the scale is the paper. The
        # drawing inside it is not the paper: a sheet has margins and a title block, and calling
        # the content's size the sheet's size is how 08-.dwg would read 522 mm instead of 820.
        paper = (frame["width"] / denominator, frame["height"] / denominator)
        short, long_ = sorted(paper)
        iso = next((name for name, w, h in _SHEETS
                    if abs(short - w) <= 8.0 and abs(long_ - h) <= 8.0), None)
        sheets_out.append({
            "frame": frame["id"],
            "frame_width_mm": round(frame["width"], 1),
            "frame_height_mm": round(frame["height"], 1),
            "drawn_width_mm": round(drawn[0], 1),
            "drawn_height_mm": round(drawn[1], 1),
            "scale": distinct[0], "scale_reason": None,
            "paper": iso or "no_iso_match",
            # The name carries the order: a list of two numbers in a row is how 820 x 710 and
            # 710 x 820 get read as the same thing. Width first, then height, both named.
            "paper_width_mm": round(short, 1), "paper_height_mm": round(long_, 1),
            "content_width_mm": round(drawn[0] / denominator, 1),
            "content_height_mm": round(drawn[1] / denominator, 1)})
    return {"count": len(sheets_out), "sheets": sheets_out,
            "reason": None if sheets_out else "frame_not_identified",
            "candidates": len(candidates)}

def identity(drawing) -> dict:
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

    size = None
    frame = [prim for prim in drawing.prims if prim.get("layer") in frame_layers
             and prim.get("type") in ("line", "poly")]
    if frame:
        xs = [q[0] for prim in frame for q in (prim.get("pts") or ())]
        ys = [q[1] for prim in frame for q in (prim.get("pts") or ())]
        if xs and ys:
            size = _sheet_size(max(xs) - min(xs), max(ys) - min(ys))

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
        "sheet_size": size,
        "shows": shown,
        "shows_reason": None if shown else "no word in the sheet's own text says what it shows",
        "source": "text on the sheet's frame layer, decoded from the Latin keys the file kept",
    }
