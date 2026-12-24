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


def _sheet_size(width_mm: float, height_mm: float) -> str:
    short, long_ = sorted((width_mm, height_mm))
    for name, w, h in _SHEETS:
        if abs(short - w) <= 8.0 and abs(long_ - h) <= 8.0:
            return name
    return f"{short:.0f}x{long_:.0f} mm"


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
                           "layer": prim.get("layer"), "inside_frame": inside})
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
    scale_source = ({"text": inside_candidates[0]["text"], "layer": inside_candidates[0]["layer"],
                     "inside_frame": inside_candidates[0]["inside_frame"],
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
        "scale_reason": (None if scale else
                         ("more than one scale is written on the sheet and the field will not "
                          "choose between them" if ambiguous
                          else "no scale is written inside the sheet's frame")),
        "sheet_size": size,
        "shows": shown,
        "shows_reason": None if shown else "no word in the sheet's own text says what it shows",
        "source": "text on the sheet's frame layer, decoded from the Latin keys the file kept",
    }
