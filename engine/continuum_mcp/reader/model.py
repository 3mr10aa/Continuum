# SPDX-License-Identifier: GPL-3.0-or-later
"""One drawing in, one model out: the numbers, the ledger, and the drawing of what was read.

This is the single entry point the Core page and the MCP tools both call, so a drawing has
one reading and one set of numbers. `build_model` returns a dict with the canonical model
(`canonical-bim/1`), what the drawing was classified as and why, the counts printed on the
page, the coverage ledger, and the SVG of the plan the reader understood.
"""
from __future__ import annotations

import math
import statistics
from collections import defaultdict

from .classify_plan import classify
from .plan import opening_rung
from .drawing import open_drawing
from .plan import recognise
from .render import plan_svg
from .solid import view3d_svg

SCHEMA = "canonical-bim/1"



import re  # noqa: E402  (the height patterns sit above the rest of the imports)

_HEIGHT_PATTERNS = (
    # A level marker is signed and usually carries two decimals ("+18.00", "±0.00", "-0.20").
    # A bare number is a dimension, not a height, and is left out.
    ("level", re.compile(r"^\s*([±+\-]\s*\d+(?:[.,]\d{1,3})?)\s*$")),
    # "7 m clear" is the clear height; "15 m internal" in the same sentence is the width. The
    # keyword has to follow the metres, and "clear" is tried before the weaker words.
    ("clear", re.compile(r"(?i)(\d+(?:[.,]\d+)?)\s*m\s+clear")),
    ("clear", re.compile(r"(?i)(\d+(?:[.,]\d+)?)\s*m\s+(?:high|internal)")),
    ("stage", re.compile(r"(?i)stage\s*(\d+(?:[.,]\d+)?)\s*m")),
)


def _declared_levels(annotations):
    """The distinct elevations a drawing states, each with its own name or none."""
    seen = {}
    for entry in annotations or ():
        elevation = entry.get("elevation_mm")
        if elevation is None:
            continue
        name = entry.get("name") or "unnamed_level"
        source = entry.get("name_source") or "none"
        if elevation in seen:
            if seen[elevation]["name"] == "unnamed_level" and name != "unnamed_level":
                seen[elevation] = {"elevation_mm": elevation, "name": name, "name_source": source}
            continue
        seen[elevation] = {"elevation_mm": elevation, "name": name, "name_source": source}
    return [seen[key] for key in sorted(seen)]


def _level_from_the_drawing(drawing, texts):
    """The level this drawing is of, in the drawing's own words.

    The model carried one hard-coded level called "Level 1", and 26-3 is the fourth floor: every
    sheet says "Level 4_ D _ Floor Covering Plan" and every sheet code says F04. A name the
    reader made up is worse than no name - an engineer reading "Level 1" on a fourth-floor plan
    has to doubt everything else on the screen.
    """
    import re as _re
    named = _re.compile(r"\bLevel\s*([0-9]+)", _re.I)
    for entry in texts or ():
        text = entry.get("text") if isinstance(entry, dict) else entry
        match = named.search(str(text or ""))
        if match:
            return f"Level {match.group(1)}", "sheet_title"
    coded = _re.compile(r"[\-_ ]([A-Z][0-9]{2})[\-_ ]")
    for layout in (getattr(drawing, "meta", {}) or {}).get("layouts") or ():
        name = layout.get("name") or ""
        match = coded.search(name)
        if match:
            return match.group(1), "sheet_code"
    return None, "none"


def _heights(texts):
    """Every height the drawing states, with the words it was read from and where it sits."""
    found = []
    for text in texts or ():
        body = (text.get("text") or "").strip()
        if not body or len(body) > 90:
            continue
        for kind, pattern in _HEIGHT_PATTERNS:
            match = pattern.search(body)
            if not match:
                continue
            try:
                value = float(match.group(1).replace(",", ".").replace("±", "").replace("+", "").replace(" ", ""))
            except (TypeError, ValueError):
                continue
            # Every height on a drawing is written in metres - "±0.00", "+16.43", "7 m" - and
            # this field is named value_mm, so every one of them is converted here. A level was
            # the exception, and that is how the model came to hold -0.2 and 16.4 under a name
            # that promises millimetres: the shell received 0.2-7.7 where it expected 200-7660,
            # a thousand times too small, and nothing in the field said so.
            value *= 1000.0
            found.append({"kind": kind, "value_mm": round(value, 1), "text": body,
                          "layer": text.get("layer") or "",
                          "at": [round(v, 1) for v in
                                 (text.get("pts") or [text.get("at") or [0.0, 0.0]])[0][:2]]})
            break
    return found



def _elevations(heights):
    """Every elevation the drawing states, grouped by value, with the marks that said it."""
    grouped = {}
    for item in heights or ():
        if item.get("kind") != "level":
            continue
        key = round(float(item.get("value_mm") or 0.0), 2)
        entry = grouped.setdefault(key, {"value_mm": key, "marks": 0, "texts": [], "layers": []})
        entry["marks"] += 1
        if item.get("text") not in entry["texts"]:
            entry["texts"].append(item.get("text"))
        if item.get("layer") and item["layer"] not in entry["layers"]:
            entry["layers"].append(item["layer"])
    return sorted(grouped.values(), key=lambda row: row["value_mm"])


_FLOOR_LEVEL_LAYER = re.compile(r"bodenspiegel|floor.?level|niveau|ffb|fok", re.I)


def _floor_levels(heights):
    """The floor levels, taken only from a layer that names itself for floors.

    An elevation mark on a detail layer states a height; it does not declare a storey. The two
    are counted apart, and a file with no floor-level layer says so instead of presenting its
    elevation marks as floors - or one hard-coded level.
    """
    marks = [item for item in (heights or ()) if item.get("kind") == "level"]
    on_floor_layers = [item for item in marks if _FLOOR_LEVEL_LAYER.search(item.get("layer") or "")]
    if not on_floor_layers:
        return {"levels": [], "reason": (
            f"no layer in the file is named for floor levels: {len(marks)} elevation marks "
            f"over {len({round(float(i.get('value_mm') or 0.0), 2) for i in marks})} values, all "
            f"on detail layers")}
    values = sorted({round(float(item.get("value_mm") or 0.0), 2) for item in on_floor_layers})
    return {"levels": [{"elevation": value, "marks": sum(1 for item in on_floor_layers
                                                         if round(float(item.get('value_mm') or 0.0), 2) == value)}
                       for value in values],
            "reason": "read from the layers named for floor levels"}


def _origin_suspects(prims):
    """A primitive with a corner at the drawing's origin while it reaches far across the sheet.

    That is not a shape a draughtsman draws: it is the signature of a transform that started
    from an unset point, and it stretches any frame fitted to the content. Such a primitive is
    marked and named, never passed on silently.
    """
    diagonals = []
    for prim in prims or ():
        points = prim.get("pts") or ()
        if len(points) < 2:
            continue
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        diagonals.append(math.hypot(max(xs) - min(xs), max(ys) - min(ys)))
    if not diagonals:
        return []
    # The drawing's own origin corner is shared: several primitives meet at (0, 0) because that
    # is where the building is. A corner no other primitive shares is the suspicious one.
    touching = sum(1 for prim in prims or ()
                   if any(abs(p[0]) < 1e-9 and abs(p[1]) < 1e-9 for p in (prim.get("pts") or ())))
    if touching > 1:
        return []
    diagonals.sort()
    median = diagonals[len(diagonals) // 2] or 1.0
    found = []
    for prim in prims or ():
        points = prim.get("pts") or ()
        if len(points) < 2:
            continue
        if not any(abs(p[0]) < 1e-9 and abs(p[1]) < 1e-9 for p in points):
            continue
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        diagonal = math.hypot(max(xs) - min(xs), max(ys) - min(ys))
        if diagonal > 10.0 * median:
            prim["suspect_origin_vertex"] = True
            found.append({"reason": "suspect_origin_vertex", "handle": prim.get("handle"),
                          "layer": prim.get("layer"), "type": prim.get("type"),
                          "diagonal_mm": round(diagonal, 1), "median_mm": round(median, 1)})
    return found


def _reader_commit(folder) -> str | None:
    """The commit that last changed the reader's own files.

    `git rev-parse HEAD` is the tree's commit, not the reader's: it moves when anything in the
    repository changes, and it says nothing about the code that read the file. On 25 December the
    shell reported the shell's own commit under the name `reader_commit`, and two runs of two
    different readers could not be told apart on the same file with the same bytes. The reader's
    last commit is asked for by path, so it changes when the reader changes and stays when
    something else does.
    """
    import subprocess

    try:
        answer = subprocess.run(["git", "log", "-1", "--format=%h", "--", "."],
                                cwd=str(folder), capture_output=True, text=True, timeout=2)
    except Exception:  # noqa: BLE001 - a missing git is not a reading failure
        return None
    return answer.stdout.strip() or None


#: The closure is a property of the code on disk, not of the call: the walk parses every module it
#: reaches, and doing that on every read turned a suite of four hundred tests from a hundred
#: seconds into a timeout. The closure is cached per folder; the hash is not, because a reader that
#: changes by one line must be a different reader within the same process - caching the hash made
#: the cache key ignore a changed file, which is the one thing the key exists to catch.
_READER_FILES_CACHE: dict = {}


def _reader_files(folder=None):
    """Every module the reader loads, named from the package root that holds it.

    The stamp used to be the reader folder's own top-level .py files, and the hole was invisible:
    `programs/unified/dxf_reader.py` produces every primitive the counts divide and never moved
    it. This is the import closure instead - the reader's own files, then whatever they import
    from inside this package - so a change in a module the reader actually runs moves the stamp,
    and the list says which modules those are.
    """
    import ast
    from pathlib import Path

    folder = Path(folder) if folder else Path(__file__).resolve().parent
    cached = _READER_FILES_CACHE.get(folder)
    if cached is not None:
        return cached
    # The package root: the directory that holds `continuum_mcp`.
    root = folder.parent.parent
    package = folder.parent
    seen, queue = {}, list(sorted(folder.glob("*.py")))
    while queue:
        file = queue.pop(0)
        key = file.resolve()
        if key in seen:
            continue
        seen[key] = file
        try:
            tree = ast.parse(file.read_text(encoding="utf-8", errors="replace"))
        except (OSError, SyntaxError):
            continue
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.ImportFrom):
                base = file.parent
                for _ in range(max(node.level - 1, 0)):
                    base = base.parent
                if node.level:
                    target = base / (node.module or "").replace(".", "/")
                    names = [target]
                elif node.module and node.module.split(".")[0] == package.name:
                    names = [root / node.module.replace(".", "/")]
            elif isinstance(node, ast.Import):
                names = [root / alias.name.replace(".", "/") for alias in node.names
                         if alias.name.split(".")[0] == package.name]
            for target in names:
                for candidate in (target.with_suffix(".py"), target / "__init__.py"):
                    try:
                        inside = candidate.resolve().is_relative_to(package)
                    except (OSError, ValueError):
                        inside = False
                    if inside and candidate.is_file() and candidate.resolve() not in seen:
                        queue.append(candidate)
    files = sorted(seen.values(), key=lambda file: str(file.resolve()))
    _READER_FILES_CACHE[folder] = files
    return files


def _module_name_of(file, folder) -> str:
    """The dotted name a file has inside the package, whatever directory it is unpacked in.

    `continuum_mcp/reader/plan.py` is `continuum_mcp.reader.plan` whether the tree sits at
    /tmp/t21 or /tmp/old. A file outside the package (nothing in the closure should be) falls
    back to its own name, which is still stable across directories.
    """
    from pathlib import Path

    file = Path(file).resolve()
    parts = list(file.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    for index in range(len(parts) - 1, -1, -1):
        if parts[index] == "continuum_mcp":
            return ".".join(parts[index:])
    return file.name


def _reader_fingerprint(folder=None) -> str | None:
    """A hash of the reader's own source: the files, not the commit.

    A commit id is a fact about a repository's history, not about the code: a merge in someone
    else's tree names the merge, a rebase renames the same reader, and two identical readers in two
    trees have two commits. On 25 December the shell's tree reported its merge commit as the
    reader's. The content is what read the file, so the content is the identity: the same files in
    another repository hash the same, a different commit hashes the same, and one changed line
    hashes differently.
    """
    import hashlib
    from pathlib import Path

    folder = Path(folder) if folder else Path(__file__).resolve().parent
    files = _reader_files(folder)
    if not files:
        return None
    digest = hashlib.sha256()
    root = folder.parent.parent
    for file in files:
        try:
            # The name the payload publishes beside the stamp, and no other. The hash used the
            # dotted module name while `reader_stamp_files` published the file's path, so the list
            # could not recompute the number it sat next to: two fields describing one thing. The
            # path here is relative to the package root, so it is the same in every tree that holds
            # the same files - hashing the absolute path was the thing that made two copies differ.
            try:
                name = str(file.resolve().relative_to(root))
            except ValueError:
                name = _module_name_of(file, folder)
            digest.update(name.encode("utf-8"))
            digest.update(file.read_bytes())
        except (OSError, ValueError):
            continue
    return digest.hexdigest()


def _reader_identity() -> dict:
    """Which reader produced this model: the fingerprint of its files, then the commit.

    A number without the code that made it is not comparable with another number. The fingerprint
    is the primary identity - it is the same in every tree that holds the same files - and the
    commit is the secondary one, for a person who wants to find the history behind it.
    """
    import os
    from pathlib import Path

    version = "1.0"
    folder = Path(__file__).resolve().parent
    commit = os.environ.get("CONTINUUM_READER_COMMIT")
    source = "the CONTINUUM_READER_COMMIT environment" if commit else None
    if not commit:
        commit = _reader_commit(folder)
        source = "the last commit that changed the reader's own files" if commit else None
    root = folder.parent.parent
    files = [str(file.resolve().relative_to(root)) for file in _reader_files(folder)]
    return {"reader_version": version,
            "reader_stamp": _reader_fingerprint(folder),
            # The files the stamp is taken over, named beside it. A stamp that does not say what it
            # covered cannot be checked by the person comparing two of them - the hole is not
            # visible in the number, and "the reader" is a bigger claim than this list makes. Until
            # `9b4612d` this list was the reader folder alone and `programs/unified/dxf_reader.py`,
            # which produces every primitive the counts divide, was outside it; the list is the
            # import closure now, so it is in it, and what is outside is nothing the reader loads.
            "reader_stamp_files": files,
            "reader_stamp_source": "sha256 of reader_stamp_files: each name, then its bytes",
            "reader_commit": commit, "reader_commit_source": source}


#: The layer roles whose primitives are supposed to end up on a body. Everything else is the
#: drawing's ink - dimensions, text, hatch and fill, the sheet's frame and its references - and ink
#: that is on no body has not failed to be a body. On 26-3 that is 19,900 of 20,669 primitives, and
#: reading that number as a failure verdict was reading a civil drawing as a broken one.
_GEOMETRY_ROLES = frozenset({"wall", "steel", "door", "glass", "aluminium", "facing", "stone",
                             "insulation", "stair", "window"})


def _coverage_verdict(drawing, walls, openings, columns, stairs, rooms, slabs,
                     concrete_areas=None, piers=None) -> dict:
    """How much of the geometry reached a body, and how much of the file is ink.

    Two questions, two answers, and neither is the other's reason: `geometry_coverage` is about the
    primitives on layers that should become a body, and `annotation_share` is about the rest, named
    by role. A drawing whose plan is fully read and whose dimensions are not walls is a drawing,
    not a failure.
    """
    carried = set()
    # A pier is a body: a piece of wall or concrete the reader took out of the walls and draws
    # under its own category. It was outside this union, so when a short wall became a pier its
    # faces stopped counting as carried and `in_a_body` fell by three with nothing named - the
    # floor under the coverage test then read as a regression in the reading.
    for collection in (walls, openings, columns, stairs, rooms, slabs, concrete_areas, piers):
        for item in collection or ():
            carried.update(item.get("prims") or [])
            # A door's drawing is its symbol: the leaves are primitives the file carries, and a
            # body that names them owns them.
            carried.update(item.get("symbol") or [])
            carried.update(item.get("leaves") or [])
            # A hatched wall carries the fill that is drawn inside it, and that fill is named in
            # `hatch_prims`. It was outside this union, so a wall's own hatch counted as ink on no
            # body: 1,745 primitives over 187 walls on 26-3.
            carried.update(item.get("hatch_prims") or [])
    # A body that is drawn as a block reference is one INSERT and the block's primitives: a column
    # on 26-3 is a single `insert` primitive whose children are the column. The children were
    # outside the count too, so a column owned one shape and the wall that a person sees owned two.
    # What a body draws is its own, at every depth the file nests it.
    children = {}
    for prim in drawing.prims:
        parent = prim.get("parent")
        if parent:
            children.setdefault(parent, set()).add(prim.get("id"))
    # `parent` names the block reference by its handle, not by the primitive id: keyed on ids the
    # map matched nothing and a column went on owning one shape.
    handle_of = {prim.get("id"): prim.get("handle") for prim in drawing.prims}
    frontier = {handle_of.get(pid, pid) for pid in carried}
    while frontier:
        reached = set()
        for pid in frontier:
            for child in children.get(pid, ()):
                if child not in carried:
                    carried.add(child)
                    reached.add(handle_of.get(child, child))
        frontier = reached
    # The sheet is not the building, and the two counts must not be read as one: paper-space
    # primitives are the sheet's own linework, they are named here, and they are not part of the
    # model-space total the ledger divides. On 26-3 that was 22,910 against 20,549 - the same file
    # counted twice under one name.
    paper = [prim for prim in drawing.prims if prim.get("space") == "paper"]
    model_space = [prim for prim in drawing.prims if prim.get("space") != "paper"]
    missing = [prim for prim in model_space if prim.get("id") not in carried]
    by_layer = defaultdict(lambda: defaultdict(int))
    for prim in missing:
        by_layer[prim.get("layer") or ""][prim.get("type") or "unknown"] += 1
    layers = [{"layer": name, "primitives": sum(kinds.values()),
               "types": dict(sorted(kinds.items(), key=lambda kv: -kv[1]))}
              for name, kinds in by_layer.items()]
    layers.sort(key=lambda row: -row["primitives"])
    total = len(model_space)
    roles = {name: (state or {}).get("role") for name, state in (drawing.layers or {}).items()}
    geometry = [prim for prim in model_space if roles.get(prim.get("layer")) in _GEOMETRY_ROLES]
    ink = [prim for prim in model_space if roles.get(prim.get("layer")) not in _GEOMETRY_ROLES]
    geometry_missing = [prim for prim in geometry if prim.get("id") not in carried]
    geometry_by_layer = defaultdict(lambda: defaultdict(int))
    for prim in geometry_missing:
        geometry_by_layer[prim.get("layer") or ""][prim.get("type") or "unknown"] += 1
    geometry_layers = [{"layer": name, "primitives": sum(kinds.values()),
                        "types": dict(sorted(kinds.items(), key=lambda kv: -kv[1]))}
                       for name, kinds in geometry_by_layer.items()]
    geometry_layers.sort(key=lambda row: -row["primitives"])
    ink_by_role = defaultdict(int)
    for prim in ink:
        ink_by_role[roles.get(prim.get("layer")) or "no role"] += 1
    return {"primitives": total, "scope": "model space", "paper_space_primitives": len(paper),
            # The geometry: the primitives on a layer that is supposed to become a body. This is
            # the number that says whether the plan was read.
            "geometry_coverage": {
                # The population, stated: the model-space primitives whose layer role says they
                # should become a body. `ratio` is the number to report, and it is meaningless
                # without `primitives` beside it: 670 of 10,735 is 6.2 percent, and 12,673 of
                # 18,738 is 67.6 percent - two readings whose denominators are not the same
                # population are not two readings of one thing.
                "primitives": len(geometry),
                "in_a_body": len(geometry) - len(geometry_missing),
                "not_in_a_body": len(geometry_missing),
                "ratio": (round((len(geometry) - len(geometry_missing)) / len(geometry), 3)
                          if geometry else None),
                "of_model_space": total,
                "complete": not geometry_missing,
                "roles": sorted(_GEOMETRY_ROLES & set(roles.values())),
                "reason": None if not geometry_missing else
                          (f"{len(geometry_missing)} of {len(geometry)} primitives on a layer that "
                           f"should become a body are on no body; they are counted by layer and "
                           f"type in `not_in_a_body_by_layer`"),
                "not_in_a_body_by_layer": geometry_layers},
            # The ink: everything else, by role, named. Dimensions, text, hatch and fill, the
            # sheet's frame and its references are the drawing's annotation, and counting them as
            # geometry that failed is the mistake this field exists to stop.
            "annotation_share": {
                "primitives": len(ink),
                "of": total,
                "share": (round(len(ink) / total, 3) if total else None),
                "of_model_space": total,
                "by_role": dict(sorted(ink_by_role.items(), key=lambda kv: -kv[1])),
                "note": ("the drawing's ink - dimensions, text, hatch and fill, the sheet's frame "
                         "and its references - and not geometry that failed to become a body")}}


def _unclassified(drawing) -> list:
    """Layers no rule named, with how much of the drawing sits on them.

    "other" is a role like any other and a reader that stops there is hiding its own blind
    spot: a drawing in a language the rules do not know reads as zero walls with no reason.
    """
    counts = defaultdict(int)
    kinds = defaultdict(lambda: defaultdict(int))
    for prim in drawing.prims:
        counts[prim["layer"]] += 1
        kinds[prim["layer"]][prim.get("type") or "unknown"] += 1
    rows = []
    for name, state in drawing.layers.items():
        if (state or {}).get("role") not in (None, "other"):
            continue
        # What is on the layer, not only how much: "35 primitives" says nothing a person can
        # check, "35 primitives: 29 line, 6 poly" says whether the layer holds furniture, a fill
        # pattern, or a wall drawn in a way no rule knows.
        rows.append({"layer": name, "primitives": counts.get(name, 0),
                     "types": dict(sorted(kinds.get(name, {}).items(), key=lambda kv: -kv[1]))})
    rows.sort(key=lambda row: -row["primitives"])
    return rows


def _contract_elements(model: dict, unit: str = "mm") -> list:
    """The same elements in the shape the platform's contract asks for.

    One vocabulary for what a thing is (category), the polygon a wall occupies (footprint,
    built from the two faces the reader already paired - never from the axis plus a thickness
    it did not measure), and the numbers under the names the contract uses. Nothing here is
    recomputed: every value is the one the reading produced, renamed and shaped.

    `unit` is the unit those numbers are in. A file that declares no unit and whose own size does
    not decide one keeps its numbers - a reading that produced 0.2 produced 0.2 - and each element
    says `unit: unit_unknown` beside them. The number is not nulled: null reads as "there is no
    thickness", which is a different and false claim, and a blank in a table reads as zero.
    """
    def point(value):
        if not value or len(value) < 2:
            return None
        return [round(float(value[0]), 1), round(float(value[1]), 1)]

    elements = []
    for wall in model.get("walls") or ():
        left, right = wall.get("face_left"), wall.get("face_right")
        footprint = None
        reason = wall.get("thickness_reason") or "no_faces"
        if left and right and len(left) >= 2 and len(right) >= 2:
            ring = [point(left[0]), point(left[-1]), point(right[-1]), point(right[0])]
            if all(ring) and len({tuple(p) for p in ring}) >= 3:
                footprint = ring
                reason = None
        elements.append({
            "id": wall.get("id"), "category": "wall",
            "properties": {"thickness": wall.get("thickness"),
                           "start": point(wall.get("start")), "end": point(wall.get("end")),
                           "length": wall.get("length"), "height": wall.get("height"),
                           "layer": wall.get("layer"), "form": wall.get("form")},
            "footprint": footprint,
            "footprint_reason": reason,
            "geometry": {"axis": wall.get("axis"), "face_left": left, "face_right": right},
            "source": wall.get("source"), "certainty": wall.get("certainty"),
            "unit": unit,
        })
    # A pier left the wall count because it is not a wall. It is still a body the drawing carries,
    # and a body the table counts while the page does not draw it is a screen that disagrees with
    # the numbers - the failure the gate exists to catch. It is drawn here under its own name and
    # not folded back into the walls it left, so the sum of the categories is the element count.
    for pier in model.get("piers") or ():
        left, right = pier.get("face_left"), pier.get("face_right")
        footprint = None
        reason = pier.get("thickness_reason") or "no_faces"
        if left and right and len(left) >= 2 and len(right) >= 2:
            ring = [point(left[0]), point(left[-1]), point(right[-1]), point(right[0])]
            if all(ring) and len({tuple(p) for p in ring}) >= 3:
                footprint = ring
                reason = None
        elements.append({
            "id": pier.get("id"), "category": "pier",
            "properties": {"thickness": pier.get("thickness"),
                           "start": point(pier.get("start")), "end": point(pier.get("end")),
                           "length": pier.get("length"), "height": pier.get("height"),
                           "layer": pier.get("layer"), "form": pier.get("form"),
                           "taken_out_of": "walls: shorter than twice its own thickness"},
            "footprint": footprint,
            "footprint_reason": reason,
            "geometry": {"axis": pier.get("axis"), "face_left": left, "face_right": right},
            "source": pier.get("source"), "certainty": pier.get("certainty"),
            "unit": unit,
        })
    for opening in model.get("openings") or ():
        elements.append({
            "id": opening.get("id"),
            "category": "door" if opening.get("kind") == "door" else "window",
            "properties": {"thickness": None, "width": opening.get("width"),
                           "clear_width": opening.get("clear_width_mm"),
                           "start": point(opening.get("center")), "end": None,
                           "host": opening.get("host"), "host_type": opening.get("host_type"),
                           "inside_wall": opening.get("inside_wall")},
            "footprint": None,
            "footprint_reason": "an opening is a hole in a wall, not a solid of its own",
            "geometry": {"center": point(opening.get("center")), "axis": opening.get("axis")},
            "source": opening.get("source"), "certainty": opening.get("certainty"),
            "unit": unit,
        })
    for column in model.get("columns") or ():
        elements.append({
            "id": column.get("id"), "category": "column",
            "properties": {"thickness": column.get("width"),
                           "start": point(column.get("center")), "end": None},
            "footprint": column.get("outline") or None,
            "footprint_reason": None if column.get("outline") else "no_outline_read",
            "source": column.get("source"), "certainty": column.get("certainty"),
            "unit": unit,
        })
    for stair in model.get("stairs") or ():
        elements.append({
            "id": stair.get("id"), "category": "stair",
            "properties": {"thickness": None, "start": point(stair.get("start")),
                           "end": point(stair.get("end"))},
            "footprint": stair.get("outline") or None,
            "footprint_reason": None if stair.get("outline") else "no_outline_read",
            "source": stair.get("source"), "certainty": stair.get("certainty"),
            "unit": unit,
        })
    for room in model.get("rooms") or ():
        boundary = room.get("boundary") or []
        elements.append({
            "id": room.get("id"), "category": "space",
            "properties": {"thickness": None, "area_m2": room.get("area_m2"),
                           "start": None, "end": None, "walls": room.get("walls")},
            "footprint": [point(p) for p in boundary] if len(boundary) >= 3 else None,
            "footprint_reason": None if len(boundary) >= 3 else "no_closed_boundary",
            "source": "derived", "certainty": room.get("certainty"),
            "unit": unit,
        })
    for slab in model.get("slabs") or ():
        elements.append({
            "id": slab.get("id"), "category": "slab",
            "properties": {"thickness": slab.get("thickness"), "start": None, "end": None},
            "footprint": [point(p) for p in (slab.get("pts") or [])] or None,
            "footprint_reason": None, "source": slab.get("source"),
            "certainty": slab.get("certainty"),
            "unit": unit,
        })
    return elements


def _meta_with_wall_form(meta: dict, plan: dict) -> dict:
    """The drawing's own meta, with the form its walls take written into it once.

    The form is a property of the file, not of one frame: two faces paired, one line per wall,
    or none. It is written here as well as at the top of the model so that anything reading the
    file's meta - a shell, a report, the next reader - gets it without knowing where to look,
    and gets the reason with it.
    """
    out = dict(meta or {})
    out["wall_form"] = plan.get("wall_form")
    out["wall_form_reason"] = plan.get("wall_form_reason")
    # The scale the drawing was read at, with the evidence that chose it: a file read at 1:100
    # and a file read at 1:1 give different numbers for the same lines, and a number that does
    # not say which reading it came from cannot be checked.
    scale = plan.get("plot_scale") or {}
    out["plot_scale"] = scale.get("plot_scale_value", scale.get("factor", 1.0))
    out["plot_scale_source"] = scale.get("source")
    out["plot_scale_signals"] = scale.get("signals") or {}
    out["plot_scale_ambiguous"] = bool(scale.get("ambiguous"))
    # Where the unit came from: the file's header or the geometry. The header is a claim - one
    # model arrived as inches and as metres and read differently - so when they disagree the
    # geometry is the source and the table of what was tried travels with it.
    out["units_source"] = scale.get("units_source") or "file_header"
    out["assumed_unit_mm"] = scale.get("assumed_unit")
    if scale.get("units_evidence"):
        out["units_evidence"] = scale["units_evidence"]
    return out


def _distance_to_walls(point, walls):
    """How far a point stands from the nearest wall body's surface, in mm."""
    best = None
    for wall in walls:
        ax, ay = wall["start"]; bx, by = wall["end"]
        dx, dy = bx - ax, by - ay
        length = dx * dx + dy * dy
        t = 0.0 if length <= 1e-12 else max(0.0, min(1.0, ((point[0] - ax) * dx + (point[1] - ay) * dy) / length))
        gap = math.hypot(point[0] - (ax + t * dx), point[1] - (ay + t * dy)) - (wall.get("thickness") or 0.0) / 2.0
        if best is None or gap < best:
            best = gap
    return best


def _zero_notes(drawing, plan, counts, heights=()):
    """Every count that came out zero, with what was seen and counted in its place.

    A zero printed alone reads as "the file has none of these". When the file carries the
    thing in a form the rule did not accept, the reader has to say what it looked at: how
    many primitives, on which layer, and how far they stood from what would have made them
    count. Otherwise a rule change reads as a loss, and nobody can tell which it was.
    """
    notes = []
    roles = {name: (value or {}).get("role") for name, value in (drawing.layers or {}).items()}
    walls = plan.get("walls") or []
    leaves = plan.get("opening_leaves") or []

    def prims_with_role(role):
        return [p for p in drawing.prims if roles.get(p.get("layer")) == role]

    if not counts.get("walls"):
        layers = sorted({p.get("layer") or "(no layer)" for p in drawing.prims})
        notes.append({
            "count": "walls", "value": 0, "seen": len(drawing.prims),
            "line": (f"0 walls · form {plan.get('wall_form')} ({plan.get('wall_form_reason') or 'no reason recorded'})"
                     f" · {len(layers)} layers read, none carrying a face pair"),
        })
    if not counts.get("openings"):
        # No wall to be cut: the symbols are on the page, the wall they belong to is not.
        symbols = [l for l in leaves if (l.get("kind") or "").lower() in ("door", "window")]
        by_layer = {}
        for leaf in symbols:
            by_layer[leaf.get("layer") or "(no layer)"] = by_layer.get(leaf.get("layer") or "(no layer)", 0) + 1
        named = ", ".join(f"{count} on {layer}" for layer, count in
                          sorted(by_layer.items(), key=lambda kv: -kv[1])[:4])
        notes.append({
            "count": "openings", "value": 0, "seen": len(symbols),
            "line": (f"0 openings · {counts.get('walls', 0)} wall bodies and "
                     f"{counts.get('walls_axis_only', 0)} wall axes in the file · "
                     + (f"{len(symbols)} door/window symbols left as leaves ({named})"
                        if symbols else "no door or window symbol on the page")),
        })
    if not counts.get("windows"):
        win = prims_with_role("window")
        if not win:
            # No window layer at all is a fact too: it is not the same as a window layer the
            # rule could not accept, and a bare 0 does not say which one this is.
            window_layers = sorted({p.get("layer") or "(no layer)" for p in drawing.prims
                                    if roles.get(p.get("layer")) == "window"})
            notes.append({
                "count": "windows", "value": 0, "seen": 0, "layers": window_layers,
                "line": (f"0 windows · no window layer in the file: {len(drawing.layers)} layers read, "
                         f"{len(window_layers)} of them named for windows"),
            })
        else:
            arcs = sum(1 for p in win if p.get("r"))
            layers = sorted({p.get("layer") for p in win})
            paired = [l for l in leaves if (l.get("kind") or "").lower() == "window"]
            gaps = [d for d in (_distance_to_walls(l.get("center") or (0.0, 0.0), walls) for l in paired)
                    if d is not None]
            nearest = f"{min(gaps):.0f} mm" if gaps else "no wall to measure to"
            median = f"{statistics.median(gaps):.0f} mm" if gaps else "no wall to measure to"
            inside = sum(1 for d in gaps if d <= 300.0)
            notes.append({
                "count": "windows", "value": 0, "seen": len(win),
                "arcs": arcs, "pieces": len(win) - arcs, "symbols": len(paired),
                "layers": layers, "inside_wall": inside,
                "nearest_wall_mm": round(min(gaps), 1) if gaps else None,
                "median_wall_mm": round(statistics.median(gaps), 1) if gaps else None,
                "line": (f"0 windows in a wall · {', '.join(layers)} carries {len(win)} primitives "
                         f"= {max(arcs, len(win) - arcs)} window symbols ({arcs} arcs + {len(win) - arcs} pieces), "
                         f"paired into {len(paired)} by the tick rule, {inside} inside a wall body, "
                         f"nearest {nearest}, median {median}"),
            })
    if not counts.get("doors"):
        door = prims_with_role("door")
        layers = sorted({p.get("layer") for p in door})
        door_leaves = sum(1 for l in leaves if (l.get("kind") or "").lower() == "door")
        # A door symbol that fills an opening is that opening's leaf, so the note names the
        # opening it went into: "0 doors" alone reads as "the door is missing".
        held = sorted({f"L{l.get('opening_index')}" for l in leaves if l.get("opening_index")})
        in_openings = counts.get("leaves_in_openings", 0)
        notes.append({
            "count": "doors", "value": 0, "seen": len(door), "layers": layers,
            "line": (f"0 doors in a gap · {len(door)} door-layer primitives on "
                     f"{', '.join(layers) or 'no door layer'} = {door_leaves} door symbols, "
                     f"{in_openings} leaves inside {counts.get('openings_with_leaves', 0)} "
                     f"opening{'' if counts.get('openings_with_leaves', 0) == 1 else 's'} "
                     f"({counts.get('leaves_unattached', 0)} unattached)"),
        })
    if not counts.get("columns"):
        notes.append({"count": "columns", "value": 0, "seen": 0,
                      "line": "0 columns · no column block or column outline on any column layer"})
    if not counts.get("stairs"):
        notes.append({"count": "stairs", "value": 0, "seen": 0,
                      "line": "0 stairs · no stair run or stair block on any stair layer"})
    if not counts.get("rooms"):
        derived = counts.get("rooms_derived", 0)
        notes.append({
            "count": "rooms", "value": 0, "seen": derived,
            "line": (f"0 rooms measured · {derived} spaces derived from walls closing on each other, "
                     f"0 closed floor outlines to measure"),
        })
    floors = _floor_levels(heights)
    marks = _elevations(heights)
    if not floors.get("levels") and marks:
        notes.append({
            "count": "levels", "value": 0, "seen": sum(row["marks"] for row in marks),
            "line": ("0 floor levels · " + str(sum(row["marks"] for row in marks))
                     + " elevation marks over " + str(len(marks)) + " values ("
                     + ", ".join("%+.2f" % row["value_mm"] for row in marks[:4])
                     + (" ..." if len(marks) > 4 else "")
                     + ") · " + str(floors.get("reason"))),
        })
    if not counts.get("plates"):
        notes.append({"count": "plates", "value": 0, "seen": 0,
                      "line": "0 plates · no wall body closed at both ends by its own caps"})
    return notes


def _walls_are_structure(walls, min_walls: int = 1) -> tuple[bool, str]:
    """Whether another recogniser's walls are a building or an accident.

    The second recogniser in this tree pairs each line with its nearest parallel partner and
    accepts the pair with no further test. On the ASCII museum sheet that is five walls at
    112.3, 111.5, 149.2, 151.2 and 340.0 mm, on a drawing whose own reader found no wall form
    at all and whose subject is 36 door symbols. A building agrees on its thicknesses and its
    walls meet each other; five pairs that share neither are lines that happen to run side by
    side, and adopting them puts walls on a page that has none.

    The test is the one the primary reader applies to a named wall layer: enough walls to be
    structure, most of them at one thickness, and most of them joined to another wall.
    """
    if len(walls) < min_walls:
        return False, f"{len(walls)} walls is fewer than {min_walls}: not a building"
    # A drawing can hold one wall - a wall drawn around its own centre line is one wall - and one
    # wall cannot disagree with itself. The thickness and joining tests need neighbours to mean
    # anything, so they are asked only where there are neighbours to ask about.
    ts = sorted(float(w["thickness"]) for w in walls)
    median = ts[len(ts) // 2]
    agree = sum(1 for t in ts if abs(t - median) <= 0.2 * max(median, 1.0))
    if len(ts) >= 3 and agree < 0.7 * len(ts):
        return False, (f"{agree} of {len(ts)} walls agree on a thickness (median {median:.1f} mm); "
                       f"thicknesses {', '.join(f'{t:.1f}' for t in ts)}")
    joined = 0
    for i, a in enumerate(walls):
        for j, b in enumerate(walls):
            if i == j:
                continue
            if (abs(a["start"][0] - b["start"][0]) <= 50.0 and abs(a["start"][1] - b["start"][1]) <= 50.0) \
                    or (abs(a["start"][0] - b["end"][0]) <= 50.0 and abs(a["start"][1] - b["end"][1]) <= 50.0) \
                    or (abs(a["end"][0] - b["start"][0]) <= 50.0 and abs(a["end"][1] - b["start"][1]) <= 50.0) \
                    or (abs(a["end"][0] - b["end"][0]) <= 50.0 and abs(a["end"][1] - b["end"][1]) <= 50.0):
                joined += 1
                break
    if len(walls) >= 3 and joined < 0.4 * len(walls):
        return False, f"{joined} of {len(walls)} walls meet another wall: they stand alone"
    return True, f"{len(walls)} walls, {agree} at one thickness, {joined} joined"


def _curved_walls_with_length(curved_walls):
    """A curved wall carries the length of its arc, and the angle it was measured over.

    A schedule of quantities stops at a curved wall that has two radii and a thickness and no
    length: r and theta are both in the file, and the length is r x theta. The sweep is stated
    with where it came from - a ring that closes on itself sweeps 360 degrees, and that is a
    reading of the drawing (it is closed), not an assumption about it.
    """
    out = []
    for wall in curved_walls or []:
        item = dict(wall)
        sweep = item.get("sweep_deg")
        source = item.get("sweep_source")
        if sweep is None:
            if item.get("closed") or item.get("closed_ring"):
                sweep, source = 360.0, "closed_ring"
            elif (item.get("arcs") or 0) >= 3 and (item.get("faces") or 0) == 2:
                # Two faces, each drawn as three arcs or more, with no angle stated anywhere: a
                # ring that closes on itself. Four arcs make the full circle on 26-3's WC01.
                sweep, source = 360.0, "closed_ring_of_arcs"
            elif item.get("start_deg") is not None and item.get("end_deg") is not None:
                sweep, source = (float(item["end_deg"]) - float(item["start_deg"])) % 360.0, "stated_angles"
            else:
                sweep, source = None, "not_stated"
        item["sweep_deg"] = sweep
        item["sweep_source"] = source
        r_inner, r_outer = item.get("r_inner"), item.get("r_outer")
        if sweep is not None and r_inner is not None and r_outer is not None:
            radius = (float(r_inner) + float(r_outer)) / 2.0
            item["radius_mm"] = round(radius, 1)
            item["arc_length_mm"] = round(radius * math.radians(float(sweep)), 1)
        else:
            item["arc_length_mm"] = None
        out.append(item)
    return out


def face_span_of(wall, prims_by_id):
    """The span of the faces a wall was read from, and how many hatch lines were left out.

    A hatch line is fill the reader generated from a HATCH, not a face of the wall. One of them
    runs past the wall's own line - on the merged tree W020 carries a hatch line from 18,440 to
    19,022.9 on a_bu_concrete_xxx-u1, which made face_span_mm 6,722.9 instead of 6,140 - so the
    face span is measured from the faces only, and every one left out is counted. A filter that
    says nothing is how that number reached a test with nothing in the output naming its cause.
    """
    (x1, y1), (x2, y2) = wall["start"], wall["end"]
    dx, dy = x2 - x1, y2 - y1
    axis_length = math.hypot(dx, dy) or 1.0
    ux, uy = dx / axis_length, dy / axis_length
    reach = []
    ignored = 0
    for prim_id in wall.get("prims") or ():
        prim = prims_by_id.get(prim_id) or {}
        if prim.get("type") == "hatch_line":
            ignored += 1
            continue
        for q in prim.get("pts") or ():
            reach.append((q[0] - x1) * ux + (q[1] - y1) * uy)
    span = round(max(reach) - min(reach), 1) if reach else round(wall.get("length") or 0.0, 1)
    return span, ignored


def _band_evidence(drawing) -> dict:
    """How many bands a drawing offers: parallel pairs, and how many are closed at both ends.

    A wall is a pair of parallel faces closed at both ends by a cap that crosses both of them.
    Counting only the pairs is not enough - 12-.dwg offers 95,148 of them - and counting only a
    perpendicular line somewhere inside the overlap is worse, because any line in the drawing
    sits inside any span. The cap has to span the two faces itself.
    """
    from . import plan as _plan

    segs = _plan._segments(drawing, {prim.get("layer") for prim in drawing.prims
                                     if prim.get("layer")})
    by_orientation = {}
    for seg in segs:
        by_orientation.setdefault(seg["o"], []).append(seg)
    pairs = capped = 0
    for orientation, group in by_orientation.items():
        group.sort(key=lambda seg: seg["off"])
        others = by_orientation.get("V" if orientation == "H" else "H", ())
        for index, first in enumerate(group):
            for second in group[index + 1:]:
                gap = second["off"] - first["off"]
                if gap < 50:
                    continue
                if gap > 600:
                    break
                lo, hi = max(first["a"], second["a"]), min(first["b"], second["b"])
                if hi - lo < 0.5 * min(first["b"] - first["a"], second["b"] - second["a"]):
                    continue
                pairs += 1
                ends = sum(1 for cap in others
                           if lo - 1 <= cap["off"] <= hi + 1
                           and cap["a"] <= first["off"] + 1 and cap["b"] >= second["off"] - 1)
                if ends >= 2:
                    capped += 1
    return {"segments": len(segs), "pairs_50_600_mm": pairs, "closed_at_both_ends": capped}


STAIR_LEVEL_REACH_MM = 6000.0
STAIR_RISER_MIN_MM, STAIR_RISER_MAX_MM = 100.0, 250.0


def _stair_levels(stair, annotations):
    """The level marks drawn beside a flight, and the rise the drawing does not state.

    A stair's bbox is planar - 26-3 carries no third coordinate on any primitive, measured - so
    there is no top of a bbox to match against an elevation. What the drawing does carry is the
    level marks drawn beside each flight, and those are linked by distance: the marks whose point
    sits within `STAIR_LEVEL_REACH_MM` of the flight's own box.

    The rise is only taken when the marks say which two levels are this flight's ends: exactly two
    distinct elevations beside it, and the step between them over the treads it carries is a riser
    a stair can have. 26-3 marks six levels beside every flight (+0.00, -0.20, +16.43, +16.50,
    +17.93, +18.00), which names no flight's ends, so nothing is invented there - 18,000 mm over
    31 treads would be a 581 mm riser and 1,500 mm would be 48 mm, and neither is a stair.
    """
    x0, y0, x1, y1 = stair["bbox"]
    beside = {}
    for mark in annotations or ():
        at = mark.get("at") or ()
        if len(at) < 2:
            continue
        dx = max(x0 - at[0], 0.0, at[0] - x1)
        dy = max(y0 - at[1], 0.0, at[1] - y1)
        if math.hypot(dx, dy) <= STAIR_LEVEL_REACH_MM:
            beside.setdefault(round(float(mark["elevation_mm"]), 1), set()).add(mark.get("text"))
    levels = sorted(beside)
    treads = int(stair.get("treads") or 0)
    if len(levels) == 2 and treads:
        rise = round(levels[1] - levels[0], 1)
        riser = rise / treads
        if STAIR_RISER_MIN_MM <= riser <= STAIR_RISER_MAX_MM:
            return {"levels_beside_mm": levels, "rise_mm": rise,
                    "to_level_mm": levels[1], "rise_source": "drawing",
                    "rise_reason": (f"the two level marks beside this flight are {levels[0]:g} and "
                                    f"{levels[1]:g}; {rise:g} mm over {treads} treads is a "
                                    f"{riser:.1f} mm riser")}
        return {"levels_beside_mm": levels, "rise_mm": None, "to_level_mm": None,
                "rise_source": "absent",
                "rise_reason": (f"the two marks beside this flight are {rise:g} mm apart over "
                                f"{treads} treads, a {riser:.1f} mm riser, which is not a stair")}
    return {"levels_beside_mm": levels, "rise_mm": None, "to_level_mm": None,
            "rise_source": "absent",
            "rise_reason": (f"{len(levels)} level mark(s) sit beside this flight and the drawing "
                            "does not say which two are its ends"
                            if levels else
                            "no level mark sits within "
                            f"{STAIR_LEVEL_REACH_MM:g} mm of this flight")}


def _geometry_source(drawing) -> dict:
    """Where the primitives came from: model space or paper, direct or inside a block.

    Two surveys were counted with this function, and every number from them is quoted with its
    denominator, because the same data gives two different-looking figures on two denominators
    (12 of 36 distinct drawings is 22 of 74 file rows):

    - files on this machine: 98 DWG files -> 44 distinct by sha256 (27 duplicate groups) ->
      36 read + 8 refused by the reader's size limit.
    - the university Drive account (amr65918@engmet.edu.eg; the default account holds no DWG):
      392 files over 372 folders -> 277 distinct by sha256 (86 duplicate groups) ->
      178 read + 99 refused by size -> of the 178, 163 mixed and 15 model_space, and 30 carry
      half or more of their model-space geometry through blocks. The denominator is model-space
      geometry, not all geometry: 41 of the 178 also carry paper space, and counting the sheet in
      gives 29 rather than 30, with none at 99% (the one at 99.5% is model space only).

    "Refused by size" is not a fact about the drawing: the reader loads the whole file into memory,
    so a converted DXF over the configured limit is refused rather than read. The measurement that
    says where that memory goes is an artifact, not a number in this comment: run
    `python3 -m continuum_mcp.reader.measure_memory <dxf>` and read the JSON it writes.
    """
    prims = drawing.prims

    def from_a_block(prim):
        # The reader gives a primitive read out of a block definition the handle of its insert,
        # a slash, then its own handle, so the origin is on the primitive and not inferred.
        return "/" in str(prim.get("handle") or "")

    in_model = [p for p in prims if (p.get("space") or "model") != "paper"]
    from_blocks = sum(1 for p in prims if from_a_block(p))
    model_from_blocks = sum(1 for p in in_model if from_a_block(p))
    model_direct = len(in_model) - model_from_blocks
    if model_from_blocks and not model_direct:
        source = "block_definitions"
    elif model_from_blocks:
        source = "mixed"
    else:
        source = "model_space"
    blocks = _block_partition(drawing, from_blocks)
    # A verdict computed on a reading that failed is not a verdict. When the file's blocks could
    # not be counted, "model_space" would assert the very thing the failed reading cannot support,
    # and a reader who looks at `source` alone would take it as the answer.
    if blocks["partition"] in ("census_unreadable", "placed_but_not_expanded"):
        # Both are readings that failed, and both say so in their own reason. A file that places
        # inserts the reader never expanded has no block parts either - but that is a hole in the
        # reader, and calling it model_space would report the hole as a fact about the drawing.
        source = "unknown"
    return {
        "source": source,
        "model_space_entities": len(in_model),
        "paper_space_entities": len(prims) - len(in_model),
        "from_block_definitions": from_blocks,
        "direct": len(prims) - from_blocks,
        "model_space_from_blocks": model_from_blocks,
        "model_space_direct": model_direct,
        "blocks": blocks,
        "question": ("where the linework these numbers read lives: model space or block "
                     "definitions; `unknown` means the file's blocks could not be counted, so the "
                     "question is not answered rather than answered 'model space'"),
    }


def _block_partition(drawing, from_blocks: int) -> dict:
    """Why there are no block parts, when there are none, and how many were never opened.

    "Nothing came out of a block" has two causes that look identical in a count: the file carries
    no block definition, or it carries them and the reading never expanded them. The first is a
    fact about the drawing, the second is a hole in the reader, and a survey that reports both as
    zero asks the user to build on a number nobody can interpret. So the file's own block names
    are counted, the names the reading placed are counted, and the difference is named.
    """
    from .drawing import UNNAMED_RECORDS, block_names_in_file, entity_type_census

    found = block_names_in_file(drawing.path)
    definitions = found["definitions"]
    placed = [name for name in (drawing.meta.get("blocks_placed") or ())
              if not name.startswith("*")]
    census = entity_type_census(drawing.path) or {}
    inserts = census.get("INSERT", 0)
    unnamed = census.get(UNNAMED_RECORDS, 0)
    named = None if definitions is None else [n for n in definitions if not n.startswith("*")]
    # A name the reader placed and the section does not name is a disagreement between the two
    # readings, not something to round away: it is listed, and the count below stays the file's.
    placed_not_named = [n for n in placed if named is not None and n not in set(named)]
    unopened = None if named is None else [n for n in named if n not in set(placed)]
    # A drawing can be a library: definitions holding entities, none of them placed.
    # "model space holds 2 primitives" then reads as an empty sheet, when the sheet is full of
    # symbols nobody drew. The count travels with the partition so the zero is not read alone.
    inside_unplaced = None
    if unopened is not None:
        from .drawing import unused_block_records
        records = unused_block_records(drawing.path, placed) or {}
        # A VERTEX or a SEQEND is part of a POLYLINE, not an entity in its own right. Both
        # numbers travel: the records are what the file holds, the entities are what a reader
        # means by "how much is in this block", and a name that says "entities" while counting
        # records is a name that lies.
        inside_unplaced = {
            "records": sum(records.values()),
            "entities": sum(count for kind, count in records.items()
                            if kind not in ("VERTEX", "SEQEND")),
        }
    common = {
        "blocks_in_file": None if named is None else len(named),
        "blocks_expanded": len(placed),
        "inserts_in_file": inserts,
        "primitives_from_blocks": from_blocks,
    }
    common["blocks_not_expanded"] = None
    common["blocks_placed_not_named"] = placed_not_named
    # Two names, two numbers: a record is what the file holds, an entity is what a reader means by
    # how much is in a block, and VERTEX and SEQEND are parts of a POLYLINE rather than entities.
    common["records_in_unplaced_definitions"] = (inside_unplaced or {}).get("records")
    common["entities_in_unplaced_definitions"] = (inside_unplaced or {}).get("entities")
    if named is None:
        return {**common, "partition": "census_unreadable",
                "reason": (f"the file's block definitions could not be named ({found['reason']}), "
                           "so 'the file carries no blocks' cannot be told from 'the blocks were "
                           "not read'")}
    if unnamed:
        common["blocks_in_file"] = None
        return {**common, "partition": "census_unreadable",
                "reason": (f"{unnamed} record names could not be read as names, so the file's "
                           "block count is not a number that can be trusted")}
    listed = unopened[:20]
    common["blocks_not_expanded"] = {"count": len(unopened), "listed": len(listed),
                                     "names": listed,
                                     "note": ("names beyond the first 20 are counted and not "
                                              "listed; the count is the whole set")}
    if from_blocks:
        return {**common, "partition": "expanded",
                "reason": (f"{from_blocks} primitives were read out of {len(placed)} block "
                           "definition(s) the file places")}
    if not named:
        return {**common, "partition": "no_blocks",
                "reason": "the file defines no block at all"}
    if unopened and inserts:
        return {**common, "partition": "placed_but_not_expanded",
                "reason": (f"the file defines {len(named)} block(s) and places {inserts} INSERT "
                           f"record(s), and the reading expanded none of the {len(unopened)} "
                           "definition(s) - a hole in the reader, not a fact about the drawing")}
    return {**common, "partition": "defined_not_placed",
            "reason": (f"the file defines {len(named)} block(s) and places none of them; "
                       f"{len(unopened)} definition(s) are never drawn")}


UNSTATED_SOURCES = ("unstated", "unknown", "absent", "not_stated", "unread", "not_read")


def zeroes_without_a_source(node, path=""):
    """Every number that is zero while its own source says the value was never stated.

    A zero is a measurement that came out zero. A field whose source says "unstated" or "unknown"
    was not measured at all, and writing zero there reports an absence as a reading - the defect
    that has come back most often in this tree. The source is matched to its own number: `walls`
    is judged by `walls_source`, not by a source belonging to a neighbour, because a guard that
    fires on the wrong field is as useless as no guard.
    """
    found = []
    if isinstance(node, dict):
        numbers = [key for key, value in node.items()
                   if isinstance(value, (int, float)) and not isinstance(value, bool)]
        for key in numbers:
            if node[key] != 0:
                continue
            reasons = []
            for suffix in ("_source", "_reason", "_basis"):
                value = node.get(key + suffix)
                if isinstance(value, str) and value.strip().lower() in UNSTATED_SOURCES:
                    reasons.append(f"{key}{suffix}={value}")
            # A block with one number may state its source once, without naming the field.
            if len(numbers) == 1:
                for generic in ("source", "reason", "basis"):
                    value = node.get(generic)
                    if isinstance(value, str) and value.strip().lower() in UNSTATED_SOURCES:
                        reasons.append(f"{generic}={value}")
            if reasons:
                found.append({"path": f"{path}/{key}", "value": 0, "because": reasons})
        for key, value in node.items():
            found.extend(zeroes_without_a_source(value, f"{path}/{key}"))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found.extend(zeroes_without_a_source(value, f"{path}[{index}]"))
    return found


def build_model(path, wall_height: float | None = None, svg_path: str | None = None,
                pdf_scale: float | None = None, keep: bool = False,
                svg3d_path: str | None = None):
    """A drawing's path -> the model, the counts, the ledger and (optionally) the SVG file."""
    drawing = open_drawing(path, pdf_scale=pdf_scale)
    # A printed sheet is read and drawn, but it is not the building: the same plan printed at
    # 1:100 has its own frame, its own title block and its own copies of the walls, and a wall
    # read off the sheet is a wall on a sheet. The model is recognised from model space alone,
    # and the sheet's share of the read is said out loud rather than quietly dropped.
    on_sheet = [p for p in drawing.prims if p.get("space") == "paper"]
    if on_sheet:
        from .drawing import Drawing

        drawing.notes.append(
            f"{len(on_sheet)} of {len(drawing.prims)} primitives sit on the printed sheet "
            f"(paper space): they are drawn with the sheet, and the model is built from the "
            f"{len(drawing.prims) - len(on_sheet)} in model space")
        model_only = Drawing(drawing.path, [p for p in drawing.prims if p.get("space") != "paper"],
                             drawing.layers, drawing.meta, drawing.notes)
        model_only.sheet_prims = on_sheet
    else:
        model_only = drawing
    plan = recognise(model_only, wall_height=wall_height)
    if not plan.get("walls"):
        # Two recognisers read a plan in this tree. When the one this page draws from finds no
        # wall at all and the other one reads the same lines into walls, the drawing is not
        # empty - and a page that says "nothing to build" over a plan full of walls is the
        # worse of the two answers. The model says which one drew it.
        from ..programs.autodesk.tools import model as autodesk_model

        fallback = {}
        try:
            # The two readers name the same shapes differently - one says "line", the other
            # "LINE" - and a recogniser fed the wrong names finds nothing and blames the file.
            names = {"line": "LINE", "poly": "LWPOLYLINE", "circle": "CIRCLE", "text": "TEXT",
                     "insert": "INSERT", "point": "POINT", "solid": "SOLID"}
            other = autodesk_model.recognize(
                [{**dict(prim), "type": names.get(str(prim.get("type")).lower(), str(prim.get("type")).upper())}
                 for prim in model_only.prims])
        except Exception as exc:  # a reader that fails is a fact, not a silence
            other = {}
            fallback = {"failed": f"{type(exc).__name__}: {exc}"}
        if other:
            fallback.update({"segments_read": other.get("segments_read"),
                             "layers_searched": other.get("layers_searched"),
                             "walls_read": len(other.get("walls") or ())})
        if other.get("walls"):
            # The file-level test first: a drawing with hundreds of walls and no dimension
            # primitive anywhere is a lattice, not a building. example_r13 (a table of slats)
            # read 603 walls this way; 26-3 carries 5,316 dimension primitives. The wall-level
            # structural test below is the second net, and the model-level refusal the third.
            _dims = sum(1 for prim in drawing.prims
                        if (drawing.layers.get(prim.get("layer")) or {}).get("role") == "dimension")
            if len(other["walls"]) > 50 and _dims == 0:
                plan["recogniser_rejected"] = {
                    "recogniser": "programs/autodesk/tools/model.py",
                    "source": "fallback",
                    "walls": len(other["walls"]),
                    "reason": "walls_without_a_dimension_anywhere",
                    "detail": (f"{len(other['walls'])} walls from a file with no dimension "
                               f"primitive: a lattice, a grid or a hatch, not a building")}
                drawing.notes.append(
                    f"{len(other['walls'])} walls were read by the fallback and refused: the "
                    f"file carries no dimension primitive")
                other = {}
        if other.get("walls"):
            _ok, _why = _walls_are_structure(other["walls"])
            if not _ok:
                # The fallback exists so a page never says "nothing to build" over a plan
                # full of walls. It must not say "five walls" over a plan full of door
                # symbols: a fallback with no structural test trades one wrong answer for
                # a worse one, because a wrong zero is visible and a wrong wall is not.
                plan["recogniser_rejected"] = {
                    "recogniser": "programs/autodesk/tools/model.py",
                    "walls": len(other["walls"]), "reason": _why}
                drawing.notes.append(
                    f"programs/autodesk/tools/model.py read {len(other['walls'])} walls in "
                    f"this file and they were not adopted: {_why}")
                other = {}
            if _ok:
                # The form says which reader drew these walls. Left as "none" it would tell
                # the page there are no walls while the model carries them.
                plan["wall_form"] = "fallback_two_faces"
                plan["wall_form_reason"] = (
                    f"{len(other['walls'])} walls read by programs/autodesk/tools/model.py: "
                    f"{_why}")
                plan["walls"] = [
                    {"id": w["id"], "level": "L1", "start": tuple(w["start"]), "end": tuple(w["end"]),
                     "thickness": w["thickness"], "height": wall_height,
                      "height_source": _height_source(wall_height), "layer": w["layer"],
                     "form": "straight", "path": [tuple(w["start"]), tuple(w["end"])],
                     "length": math.hypot(w["end"][0] - w["start"][0], w["end"][1] - w["start"][1]),
                     "source": {"layer": w["layer"], "form": "straight"}}
                    for w in other["walls"]]
                plan["openings"] = [
                    {"id": o["id"], "kind": o["kind"], "host": o.get("host"), "axis_coordinate_mm": o.get("axis_coordinate_mm"),
                     "width": o["width"], "height": o.get("height"),
                     "height_source": "declared" if o.get("height") is not None else "none",
                     "sill": o.get("sill"),
                     "sill_source": "declared" if o.get("sill") is not None else "none",
                     "level": "L1", "layer": o.get("layer", ""),
                     # The page marks an opening at the point it was drawn at; an opening read
                     # without one is placed at the middle of the wall it sits in.
                     "center": o.get("center") or ((o.get("host_wall") or {}).get("center") if isinstance(o.get("host_wall"), dict) else None)
                               or (0.0, 0.0),
                     "symbol": o.get("symbol")}
                    for o in (other.get("openings") or [])]
                plan["recogniser"] = "programs/autodesk/tools/model.py"
                drawing.notes.append(
                    f"{len(plan['walls'])} walls and {len(plan['openings'])} openings were read by "
                    f"programs/autodesk/tools/model.py: the page's own recogniser found none in this file")
    verdict = classify(drawing, plan)

    walls = [{"id": w["id"], "level": "L1", "start": w["start"], "end": w["end"],
              "axis": w.get("axis"), "face_left": w.get("face_left"),
              "face_right": w.get("face_right"),
              "thickness": w["thickness"], "height": wall_height,
                      "height_source": _height_source(wall_height), "layer": w["layer"],
              "form": w["form"], "path": w.get("path") or [w["start"], w["end"]],
              "length": w.get("length") or math.hypot(w["end"][0] - w["start"][0],
                                                      w["end"][1] - w["start"][1]),
              "prims": w.get("prims") or [],
              # The file's own handles for those primitives. `prims` holds ids this reading made
              # up, and a made-up number is a position in a list: two readings of the same
              # drawing number the same face differently, so a wall could only be compared
              # between them by position - and position is the one thing that moves.
              "prim_handles": w.get("prim_handles") or [],
              # A wall exists because two faces were paired, not because the file says "wall",
              # so an unmarked wall is derived - the rung the ladder in the plan counts it on. The
              # word was written here as the constant "observed", so the payload and the count said
              # two things about the same wall; a wall whose thickness the drawing does not settle
              # is assumed, and that mark now survives instead of being overwritten.
              "certainty": w.get("certainty") or "derived",
              "measure_certainty": w.get("measure_certainty"),
              "thickness_source": w.get("thickness_source"),
              # The fill drawn inside the wall. The plan associates it (1,733 primitives on 26-3)
              # and this dict is a hand-written list of keys, so the association was thrown away
              # at the model boundary: `hatched` said a wall had a fill and `hatch_prims` was
              # never there to name it, and the fill counted as geometry on no body.
              "hatch_prims": w.get("hatch_prims") or [],
              # How far an opening reached past this wall's own end. The wall is not stretched to
              # cover it any more, so the number that used to be hidden inside `length` is here,
              # on the wall it happened to, and on the opening that asked for it.
              "opening_overhang_mm": w.get("opening_overhang_mm"),
              "source": {"layer": w["layer"], "form": w["form"]}}
             for w in plan["walls"]]
    # The bodies taken out of the walls as piers, in the same shape as a wall: the page draws them
    # under their own category, so the screen and the table carry one number between them.
    piers = [{"id": w["id"], "level": "L1", "start": w["start"], "end": w["end"],
              "axis": w.get("axis"), "face_left": w.get("face_left"),
              "face_right": w.get("face_right"),
              "thickness": w["thickness"], "height": wall_height,
                      "height_source": _height_source(wall_height), "layer": w["layer"],
              "form": w.get("form"), "path": w.get("path") or [w["start"], w["end"]],
              "length": w.get("length") or math.hypot(w["end"][0] - w["start"][0],
                                                      w["end"][1] - w["start"][1]),
              "prims": w.get("prims") or [], "prim_handles": w.get("prim_handles") or [],
              "certainty": w.get("certainty") or "derived",
              "source": {"layer": w["layer"], "form": w.get("form")}}
             for w in (plan.get("piers") or [])]
    # A record's span and the span of the lines it was read from are two numbers, and on 26-3
    # the record is shorter than its own line on 101 of 185 walls: the body takes one face's
    # extent - the shorter of the two - while the other face of the same wall runs past it
    # (W180: faces 3,525 and 7,200, body 3,525). Neither number is dropped - `span_mm` is the
    # body, `face_span_mm` is the longest line it was read from.
    # A wall outside the drawing's own stated extent is named, not dropped from a coverage figure
    # that quietly measures the header instead of the drawing. The header extent is in the file's
    # declared units and the walls are in millimetres, so the extent is scaled to match them.
    _hdr_min, _hdr_max = drawing.meta.get("extmin"), drawing.meta.get("extmax")
    _unit_scale = drawing.meta.get("scale_mm") or 1.0
    if _hdr_min and _hdr_max and None not in list(_hdr_min) + list(_hdr_max):
        _x0, _y0 = _hdr_min[0] * _unit_scale, _hdr_min[1] * _unit_scale
        _x1, _y1 = _hdr_max[0] * _unit_scale, _hdr_max[1] * _unit_scale
        _outside = []
        for wall in walls:
            points = [wall.get("start"), wall.get("end")] + list(wall.get("path") or ())
            points = [point for point in points if point]
            if points and not any(_x0 - 1 <= point[0] <= _x1 + 1 and _y0 - 1 <= point[1] <= _y1 + 1
                                  for point in points):
                _outside.append({"id": wall["id"], "layer": wall.get("layer")})
        plan["walls_outside_header_extent"] = {"count": len(_outside),
                                              "named": _outside[:20],
                                              "extent_mm": [round(_x1 - _x0, 1), round(_y1 - _y0, 1)]}
    else:
        plan["walls_outside_header_extent"] = {"count": None,
                                              "reason": "the file states no extent in its header"}
    _prims_by_id = {prim.get("id"): prim for prim in drawing.prims if prim.get("id")}
    _ignored_hatch_lines = 0
    for wall in walls:
        wall["span_mm"] = round(wall.get("length") or 0.0, 1)
        wall["face_span_mm"], ignored = face_span_of(wall, _prims_by_id)
        wall["face_span_ignored_hatch_lines"] = ignored
        _ignored_hatch_lines += ignored
    hosts_on_the_final_walls(plan["openings"], walls)
    openings = [{"id": f"{'D' if o['kind'] == 'door' else 'O'}{index:03d}",
                 "kind": o["kind"], "host": o.get("host"), "axis_coordinate_mm": o.get("axis_coordinate_mm"),
                 "host_type": o.get("host_type"), "station_mm": o.get("station_mm"),
                 "axis_point": o.get("axis_point"), "lateral_mm": o.get("lateral_mm"),
                 "clear_width_mm": o.get("clear_width_mm"),
                 # Which rule read the clear width, or why there is none. A width without its
                 # rule is a number a table cannot check.
                 "clear_width_source": o.get("clear_width_source"),
                 "inside_wall": o.get("inside_wall", False),
                 # A plan states no head height and no sill: an opening is drawn in plan only.
                 # 2100 for a door, 1200 for a window and 900 for a window's sill were constants
                 # this reader wrote as though it had read them, and a number invented here
                 # reaches every table and every solid as if it had been measured.
                 "width": o["width"], "height": None, "height_source": "none",
                 "height_reason": "a plan carries no head height and no elevation was read",
                 "sill": None, "sill_source": "none",
                 "sill_reason": "a plan carries no sill height and no section was read",
                 "center": o["center"], "layer": o["layer"], "symbol": o.get("symbol"),
                 "gap_between": o.get("gap_between"),
                 # The two walls a gap-opening is cut between, and its station measured on the
                 # pair rather than on one of them: the gap is the part neither wall covers, so
                 # a station measured on one wall alone falls past its end.
                 "host_resolved_by": o.get("host_resolved_by"),
                 "host_pair": o.get("host_pair"),
                 "host_pair_resolved_by": o.get("host_pair_resolved_by"),
                 "host_pair_unresolved_reason": o.get("host_pair_unresolved_reason"),
                 "station_from_pair_start_mm": o.get("station_from_pair_start_mm"),
                 "pair_span_mm": o.get("pair_span_mm"),
                 # What cuts this opening. The gap measured in the wall lines is the opening
                 # itself; a symbol with no gap in front of it is not a cut and is named so
                 # rather than counted as a hole nobody can find in the drawing.
                 "cut_by": "gap" if o.get("gap_between") else "no_gap",
                 "opening_source": o.get("source"),
                 "prims": o.get("prims") or [], "prim_handles": o.get("prim_handles") or [],
                 # The walls the opening's own edges meet. In this reader an opening is the gap
                 # between two walls, so "which wall contains it" is a question the drawing does
                 # not answer: the sides are the answer it does give.
                 "opening_sides": o.get("opening_sides") or [],
                 # The symbols the opening is read from. The plan carries them as `leaves`, and
                 # `symbol` was an empty field beside them: two names for one thing, and the
                 # empty one was the one being read.
                 "symbol": o.get("symbol") or o.get("leaves") or [],
                 "certainty": opening_rung(o),
                 # Whether it is there and how much of its size the drawing states are two
                 # questions, and one field cannot carry both: a symbol drawn inside a wall is
                 # observed, and the width read from that symbol is derived.
                 "measure_certainty": o.get("measure_certainty"),
                 # The leaves that fill this opening, by the same index the leaves carry: a
                 # leaf is counted inside its opening, not as a symbol loose on the page.
                 # A leaf is the symbol that fills the opening: the symbols the opening was
                 # read from, then the loose leaves attached to it by index. Naming only the
                 # loose ones said "1 opening, 0 leaves" while the same drawing counted two
                 # leaves beside it - one drawing, two answers.
                 "leaves": list(o.get("leaves") or []) + [f"L{position:03d}" for position, leaf in
                            enumerate(plan.get("opening_leaves") or [], start=1)
                            if leaf.get("opening_index") == index],
                 # Why an opening has no wall, carried into the payload: the count of 8 on 26-3
                 # is a fact a reader of the model has to be able to explain without opening a
                 # report - the nearest wall, how far it is, and which of the two situations it
                 # is in. Null on an opening that is hosted, because there is nothing to explain.
                 # Carried only on an opening that is still unhosted when the model is built: a
                 # window that found a curtain wall after the reason was written would otherwise
                 # carry "no wall to host it" beside a host.
                 "beyond_wall_end_mm": o.get("beyond_wall_end_mm"),
                 "nearest_wall": None if o.get("host") else o.get("nearest_wall"),
                 "nearest_wall_distance_mm": None if o.get("host") else o.get("nearest_wall_distance_mm"),
                 "wall_linework_nearby": None if o.get("host") else o.get("wall_linework_nearby"),
                 "host_absent_reason": None if o.get("host") else o.get("host_absent_reason"),
                 "source": {"layer": o["layer"], "symbol": o.get("symbol")}}
                for index, o in enumerate(plan["openings"], start=1)]
    columns = [{"id": f"C{index:03d}", "level": "L1", "center": c["center"],
                "width": c["width"], "depth": c["depth"], "height": wall_height,
                      "height_source": _height_source(wall_height),
                "block": c["block"], "layer": c["layer"], "prims": c.get("prims") or [],
               "certainty": c.get("certainty") or "observed"}
               for index, c in enumerate(plan["columns"], start=1)]
    annotations = plan.get("level_annotations") or []
    stairs = [dict({"id": f"S{index:03d}", "prims": s.get("prims") or [],
                    "certainty": s.get("certainty") or "observed",
                    "bbox": s["bbox"], "width": s["width"],
                    "length": s["length"], "treads": s["treads"]},
                   **_stair_levels(s, annotations))
              for index, s in enumerate(plan["stairs"], start=1)]
    # The flights the drawing leaves without a rise, by name. A stair that is drawn and cannot be
    # told where it goes is not a stair that is not there: it is counted, and it says why.
    stairs_unlinked = [{"id": stair["id"], "reason": stair["rise_reason"]}
                       for stair in stairs if stair.get("rise_mm") is None]

    plates = [{"id": p["id"], "kind": p.get("kind", "slab_edge"), "prims": p.get("prims") or [],
               "certainty": p.get("certainty") or "observed",
               "start": p["start"],
               "end": p["end"], "thickness": p["thickness"], "length": p["length"],
               "layer": p["layer"]} for p in plan.get("plates") or []]
    facades = [{"id": f["id"], "level": "L1", "start": f["start"], "end": f["end"],
                "thickness": f["thickness"], "height": wall_height,
                      "height_source": _height_source(wall_height),
                "length": f.get("length"), "layer": f["layer"], "form": f.get("form"),
                "layers": f.get("layers") or [], "prims": f.get("prims") or [],
                "certainty": f.get("certainty") or "observed",
                "source": {"layer": f["layer"], "form": f.get("form")}}
               for f in plan.get("facades") or []]
    legend_items = [{"id": f"G{index:03d}", "kind": "legend", "center": o["center"],
                     "width": o["width"], "layer": o["layer"], "symbol": o.get("symbol"),
                     "source": {"layer": o["layer"], "symbol": o.get("symbol")}}
                    for index, o in enumerate(plan.get("legend_items") or [], start=1)]
    # Everything in the file is in the model: what is not a solid is a line or a text.
    # A model that keeps only the structural elements quietly deletes the drawing - the
    # dimensions, the hatching, the court lines, the floor covering, the furniture, the grid.
    modelled = set()
    for group in (walls, plates, openings, columns, stairs, legend_items):
        for element in group:
            modelled.update(element.get("prims") or [])
    lines, texts = [], []
    for prim in drawing.prims:
        pts = prim.get("pts") or []
        role = (drawing.layers.get(prim["layer"]) or {}).get("role")
        if prim["type"] == "text":
            texts.append({"id": prim.get("id"), "text": prim.get("text") or "",
                          "at": [round(pts[0][0], 1), round(pts[0][1], 1)] if pts else None,
                          "height_mm": prim.get("height"), "rotation_deg": prim.get("rotation"),
                          "layer": prim["layer"], "role": role,
                          # Which space the word belongs to, and which sheet: the page draws a
                          # sheet, and a word with no space on it is a word the page can only
                          # place by guessing from its coordinates. The title of this drawing
                          # is a text on Detail-Frame in paper space, and it reached the page
                          # with nothing saying so.
                          "space": prim.get("space") or "model",
                          "layout": prim.get("layout") or ""})
            continue
        if prim.get("id") in modelled:
            continue
        if not pts:
            centre = prim.get("center")
            pts = [centre] if centre else []
        if not pts:
            continue
        if prim.get("fill"):
            kind = "hatch"
        elif role == "dimension":
            kind = "dimension"
        elif role == "axis":
            kind = "axis"
        elif role == "fill":
            kind = "covering"
        else:
            kind = f"{prim['type']}"
        # The file's own handle travels with the line. Without it a wall can only be named by
        # this reading's position in a list (`P00846`), and two readings of the same drawing
        # cannot be compared handle by handle - which is the only comparison that settles which
        # of them is missing a wall.
        lines.append({"id": prim.get("id"), "handle": prim.get("handle"),
                      "k": kind, "type": prim["type"],
                      "layer": prim["layer"], "role": role,
                      "space": prim.get("space") or "model",
                      "layout": prim.get("layout") or "",
                      "pts": [[round(x, 1), round(y, 1)] for x, y in pts],
                      "r": prim.get("r"), "name": prim.get("name"),
                      "closed": bool(prim.get("closed"))})
    counts = dict(plan["counts"])
    # One writer for the wall and opening counts: the records that are actually returned, once,
    # after every path has finished. They used to be written in three places - recognise, the
    # fallback above, and here - and they drifted apart: the same object said "no walls" in its
    # form and shipped five in its count. A number on a page that disagrees with the model under
    # it is worse than no number.
    counts["walls"] = len(walls)
    # A curved wall is a wall: 26-3 has 185 straight walls and one curved one, and a reader that
    # prints `walls: 185` alone says a wall is missing. Both numbers are on the page, named.
    counts["walls_including_curved"] = len(walls) + len(plan.get("curved_walls") or [])
    # A total length without its parts is the number that hides 182.7 metres: the straight walls
    # and the curved ones are two lists, and a consumer that summed `walls` alone lost the arc.
    # The three numbers are stated separately and the total is their sum, never a fourth value.
    _curved = _curved_walls_with_length(plan.get("curved_walls") or [])
    counts["walls_length_mm"] = round(sum(wall.get("length") or 0.0 for wall in walls), 1)
    counts["curved_length_mm"] = round(sum(wall.get("length") or 0.0 for wall in _curved), 1)
    counts["total_length_mm"] = round(counts["walls_length_mm"] + counts["curved_length_mm"], 1)
    counts["curved_walls_named"] = [{"id": wall.get("id"), "length_mm": wall.get("length"),
                                     "radius": wall.get("radius"),
                                     "sweep_deg": wall.get("sweep_deg")} for wall in _curved]
    # An opening is inside the wall it is hosted on, or it is not - and both numbers are on the
    # page. A page that draws a wall solid through its own door says nothing about why.
    _wall_span = {wall["id"]: (wall.get("length") or 0.0) for wall in walls}
    _inside, _outside = [], []
    for opening in openings:
        host = opening.get("host")
        if host not in _wall_span or opening.get("station_mm") is None:
            continue
        station = opening["station_mm"]
        (_inside if -0.5 <= station <= _wall_span[host] + 0.5 else _outside).append(opening["id"])
    # Five places an opening can be, and their sum is every opening: inside the body of the wall
    # it is hosted on, beyond that body, on a facade (a curtain wall is not a wall body - no
    # thickness, no axis), on an id no wall carries, or on nothing at all. Each is named so the
    # page can say why 109 openings do not all draw as 109 holes.
    _facade = [opening["id"] for opening in openings
               if opening.get("host") in ("curtain_wall", "facade")
               or opening.get("host_type") in ("facade", "curtain_wall")]
    _facade_set = set(_facade)
    counts["openings_inside_wall_body"] = len([i for i in _inside if i not in _facade_set])
    counts["openings_station_beyond_body"] = len([i for i in _outside if i not in _facade_set])
    counts["openings_station_beyond_body_ids"] = [i for i in _outside if i not in _facade_set]
    counts["openings_hosted_on_facade"] = len(_facade)
    counts["openings_host_missing"] = len([opening["id"] for opening in openings
                                           if opening.get("host") and opening["id"] not in _facade_set
                                           and opening.get("host") not in _wall_span
                                           and opening.get("station_mm") is None])
    counts["openings_with_no_host"] = len([opening["id"] for opening in openings
                                           if not opening.get("host")])
    counts["openings"] = len(openings)
    counts["doors"] = sum(1 for o in openings if o["kind"] == "door")
    counts["windows"] = sum(1 for o in openings if o["kind"] == "window")
    # An opening has no head height and no sill until something reads one: a plan is a horizontal
    # cut and neither is in it. Counted here so the number of openings the 3D had to cut without
    # knowing where they end is a number on the payload, not a silence.
    counts["openings_without_a_head"] = sum(1 for o in openings if o.get("height") is None)
    counts["openings_without_a_sill"] = sum(1 for o in openings if o.get("sill") is None)
    counts["openings_with_a_head"] = counts["openings"] - counts["openings_without_a_head"]
    counts["plates"] = len(plates)
    counts["facades"] = sum(1 for f in facades if f.get("form") == "curtain_wall")
    counts["facade_details"] = sum(1 for f in facades if f.get("form") == "facade_detail")
    counts["legend_items"] = len(legend_items)
    counts["lines"] = len(lines)
    counts["texts"] = len(texts)
    # A wall is two faces paired; the faces are what a drawing carries and the wall is what it
    # means. Both numbers are reported, because two readers counting the same drawing must be
    # able to say which unit they are counting in.
    # Two numbers, two meanings: how many primitives the file gave the reader, and how many
    # items the page draws. The difference is what the solids claimed - a wall's faces, an
    # opening's jambs - and reading one as the other is how a 243-item difference looks like
    # 243 lost items.
    counts["prims_total"] = len(drawing.prims)
    counts["wall_faces"] = sum(len(w.get("prims") or []) for w in walls)
    # The openings these counts are about are the ones in the answer, not the ones the plan held:
    # three openings the plan hosted on a wall are not openings in the model, and a count taken
    # before that boundary said 101 hosted and 8 loose where the model has 98 and 11.
    _on_a_wall = [o for o in openings if o.get("host") and o.get("host_type") == "wall"]
    _loose = [o for o in openings if not o.get("host")]
    counts["openings_on_walls"] = {"count": len(_on_a_wall),
                                   "width_mm": round(sum(o.get("width") or 0.0
                                                         for o in _on_a_wall), 1)}
    # Named by the same function the plan uses, so the two entry points cannot answer this with
    # two payloads of one fact.
    from .plan import openings_with_no_wall

    counts["openings_on_no_wall"] = openings_with_no_wall(openings)
    # The run through the openings is the extent, corner zones and all: 1,042,277.3 solid plus
    # 182,080 of openings plus 27,760 of facade corner is 1,252,117.3, and the 1,224,357.3 that
    # left the corners out would be read as wall length with 27,760 mm missing from it.
    counts["wall_length_through_openings_mm"] = round(
        (counts.get("wall_length_solid_mm") or 0.0)
        + sum(o.get("width") or 0.0 for o in _on_a_wall)
        + ((counts.get("facade_corner_zone") or {}).get("length_mm") or 0.0), 1)
    counts["solids"] = len(walls) + len(plates) + len(openings) + len(columns) + len(stairs)
    # Nothing may fall between the three lists: a primitive in none of them was dropped, and
    # a model with a dropped primitive is refused, not accepted with a note.
    named = modelled | {t["id"] for t in texts} | {l["id"] for l in lines}
    counts["dropped"] = sum(1 for prim in drawing.prims if prim.get("id") not in named)
    # (The count of openings with no host at all is `openings_with_no_host`, set with the other
    # four places an opening can be. This one was a second name for the same number.)

    counts["walls_refused_from_the_fallback_band"] = 0
    # A model with hundreds of walls and not one opening, room or dimension is not a building:
    # it is a table, a grid, or a hatch turned into lines. R13 (a LibreDWG sample) read 603 walls
    # from 1,547 primitives and nothing else - the thickness band found a real range in the
    # table's evenly spaced slats and paired every two of them. A wrong wall is invisible; a
    # refused drawing is not.
    # Only a model that came from the second recogniser is refused on this rule: a drawing whose
    # walls the reader's own face pairs found may be a structural plan with no openings at all,
    # and refusing it would throw away a correct reading. The source is on the record.
    if ((counts.get("walls") or 0) > 50 and not counts.get("openings")
            and not counts.get("rooms_total")
            and plan.get("wall_form") == "fallback_two_faces"):
        counts["walls_before_refusal"] = counts["walls"]
        counts["walls"] = 0
        plan["recogniser_rejected"] = {
            "recogniser": "reader/plan.py",
            "source": "fallback",
            "walls": counts["walls_before_refusal"],
            "reason": "walls_without_a_single_opening",
            "detail": (f"{counts['walls_before_refusal']} walls, 0 openings and 0 rooms from "
                       f"{counts.get('prims_total')} primitives: a drawing of a building has "
                       f"openings or rooms; a table, a grid or a hatch has neither")}
        # The walls the fallback guessed at, kept as a number so the refusal says what it
        # refused rather than leaving a silent zero.
        _band_layers_refused = set((plan.get("counts") or {}).get("thickness_bands") or {})
        counts["walls_refused_from_the_fallback_band"] = sum(
            1 for wall in walls if wall.get("layer") not in _band_layers_refused)
        walls = []
        plates = []
        drawing.notes.append(
            f"{counts['walls_before_refusal']} walls were read and refused: no opening, room or "
            f"dimension anywhere in the file")

    # Where the walls came from, named: a layer that derived a thickness from its own faces, or
    # the conservative fixed band the reader falls back to. On 26-3, 16 walls come from the one
    # layer that derives a band and 171 from two that do not - so the fallback is load-bearing
    # for a real drawing, and a rule that refused it outright would leave 16 walls of 187.
    _band_layers = set((plan.get("counts") or {}).get("thickness_bands") or {})
    counts["walls_from_a_derived_band"] = sum(1 for wall in walls
                                              if wall.get("layer") in _band_layers)
    counts["walls_from_the_fallback_band"] = sum(1 for wall in walls
                                                 if wall.get("layer") not in _band_layers)
    counts["face_span_ignored_hatch_lines"] = _ignored_hatch_lines
    if not plan.get("walls") and not plan.get("recogniser_rejected"):
        # A zero is not an answer. "Nothing to build" over a drawing full of lines is the one
        # thing the reader is not allowed to say, and saying it with no reason beside it is how
        # three of Amr's own files came back clean and empty. The cause is named from what was
        # read: no linework at all, linework only on layers named for walls that pair into no
        # face, or every layer searched and no two faces found.
        _linework = sum(1 for prim in drawing.prims if prim.get("type") in ("line", "poly"))
        _segments = fallback.get("segments_read")
        _searched = fallback.get("layers_searched") or "not read"
        if not _linework:
            _code = "no_linework_in_the_file"
            _detail = (f"the file carries {len(drawing.prims)} primitives and not one line or "
                       f"polyline: there is nothing here to be a wall")
        elif _segments == 0:
            _code = "no_linework_on_a_wall_layer"
            _detail = (f"the file carries {_linework} lines and polylines and the fallback "
                       f"recogniser was given none of them: it searched {_searched}")
        else:
            _code = "no_two_faces_pair_into_a_wall"
            _detail = (f"the fallback recogniser was given {_segments} segments from {_searched} "
                       f"and paired none of them into a wall; {_linework} lines and polylines are "
                       f"in the file, so this is a drawing it could not pair, not an empty one")
        # A drawing that offers no band at all is a different fact from a drawing the recogniser
        # could not pair, and the two are told apart by measuring the bands rather than by
        # describing the attempt. On 12-.dwg: 2,275 axis-aligned segments over twenty layers give
        # 95,148 pairs 50 to 600 mm apart, and 22 of those are closed at both ends by a line that
        # crosses both faces. Ninety-five thousand candidates with twenty-two survivors is not a
        # rule - any rule that picked walls out of them would be inventing them - so the drawing
        # is refused by name, with the numbers that say why.
        if _segments:
            try:
                _bands = _band_evidence(drawing)
            except Exception as exc:  # noqa: BLE001 - a measurement that fails must not hide the zero
                _bands = {"error": f"{type(exc).__name__}: {exc}"}
            if (_bands.get("pairs_50_600_mm") is not None
                    and _bands.get("closed_at_both_ends") is not None
                    and _bands["closed_at_both_ends"] <= max(50, 0.01 * _bands["pairs_50_600_mm"])):
                _code = "walls_not_drawn_as_bands"
                _detail = (
                    f"the drawing does not draw walls as a band between two faces: "
                    f"{_bands['segments']} axis-aligned segments over every layer give "
                    f"{_bands['pairs_50_600_mm']} pairs 50 to 600 mm apart, and only "
                    f"{_bands['closed_at_both_ends']} of them are closed at both ends by a line "
                    f"crossing both faces. A rule that chose walls out of that many candidates "
                    f"would be inventing them")
                # The sheet's own words, when it has them: "vertical section" is the reason there
                # are no plan walls, and it is the file's statement rather than the reader's.
                _identity = (drawing.meta or {}).get("identity") or {}
                if _identity.get("shows"):
                    _title = _identity.get("sheet_title") or _identity.get("project") or ""
                    _detail += (f". The sheet's own title block says it is "
                                f"{', '.join(_identity['shows'])}"
                                + (f" ({_title})" if _title else "")
                                + ", so there are no plan walls in it to find")
            plan.setdefault("band_evidence", _bands)
        plan["walls_zero_reason"] = {"reason": _code, "detail": _detail,
                                     "recogniser": "programs/autodesk/tools/model.py",
                                     "segments_read": _segments, "layers_searched": _searched,
                                     **({"fallback_failed": fallback["failed"]}
                                        if fallback.get("failed") else {})}
        drawing.notes.append(f"0 walls: {_detail}")
    counts["walls_zero_reason"] = (plan.get("walls_zero_reason") or {}).get("reason")
    counts["layers_seen"] = sorted({prim.get("layer") for prim in drawing.prims
                                    if prim.get("layer")})
    heights = _heights(texts)
    _level_name, _level_source = _level_from_the_drawing(drawing, texts)

    model = {
        "schema": SCHEMA,
        "units": "mm",
        "name": drawing.name,
        "path": str(drawing.path),
        "kind": verdict["kind"],
        "confidence": verdict["confidence"],
        "evidence": verdict["evidence"],
        # The level's rung, set where the name was decided: a name read off the sheet's title is
        # inferred - the sheet says "Level 4" and the building was not consulted - and a name the
        # file states on a level layer is observed. Nothing is promoted on its own.
        # The level's own rung, set where its name was decided. A name read off the sheet's title
        # is inferred: the sheet says "Level 4" and the building was not consulted. It lives on
        # the level rather than in the counts because the plan cannot see the title, and a rung
        # the two entry points would compute differently is a disagreement, not a level.
        "levels": [{"id": "L1", "name": _level_name, "name_source": _level_source,
                    "certainty": ("inferred" if _level_source == "sheet_title" else "observed"),
                    "elevation": 0.0}],
        # The elevations the drawing itself states, and the storeys they add up to. The single
        # hard-coded level above is what a page can switch to; these are what the file says.
        "level_annotations": plan.get("level_annotations") or [],
        # The distinct elevations the drawing states, each with the name it gave itself or the
        # name that says it has none. 48 texts state an elevation on 26-3 and six elevations
        # are distinct: a count of texts is not a count of levels.
        "declared_levels": _declared_levels(plan.get("level_annotations") or []),
        "storeys": plan.get("storeys") or [],
        "storeys_on_paper": plan.get("storeys_on_paper") or [],
        "walls": walls,
        # Where the linework these numbers read actually lives. A file can carry its plan inside
        # block definitions and place it with inserts, and a reader that counts the placed geometry
        # without saying so makes a block-borne plan look like model-space linework. Both counts
        # are declared so the number is read with its provenance rather than after it.
        "geometry_source": _geometry_source(drawing),
        # A body shorter than twice its own thickness is a pier, not a wall, and it leaves the
        # wall count. Leaving is not disappearing: the walls taken out are carried here by id and
        # geometry, because a body removed from a count without a name is the same defect as a
        # primitive that passes unread. The form's own sentence points at this field.
        "piers": piers,
        "plates": plates,
        # The envelope. A curtain wall is not a wall body: it is a stack of parallel lines -
        # glazing, mullion, steel, insulation, facing - and the reader pairs it into one surface
        # per stack. Kept apart from `walls` because it is not a wall, and carried with the
        # primitives it was measured from so the count can be checked against the file.
        "facades": facades,
        # Walls read as one line each, with no thickness in the drawing, and the form this
        # drawing's walls take: two faces, one axis, or none at all.
        "axis_walls": plan.get("axis_walls") or [],
        "wall_form": plan.get("wall_form"),
        "walls_zero_reason": plan.get("walls_zero_reason"),
        "wall_form_reason": plan.get("wall_form_reason"),
        "plot_scale": plan.get("plot_scale") or {"factor": 1.0},
        "openings": openings,
        # A door or window symbol outside any gap in a wall: a leaf, not an opening.
        "opening_leaves": [{"id": f"L{index:03d}", "kind": l.get("kind"),
                            "center": l.get("center"), "layer": l.get("layer"),
                            "width": l.get("width"), "prims": l.get("prims") or [],
                            # What the symbol stands in: a curtain wall has no body to be cut
                            # into, so a window in one is a symbol with a measured distance to
                            # the nearest facade line, not a window that vanished.
                            "host": l.get("host"), "host_distance_mm": l.get("host_distance_mm"),
                            "opening_index": l.get("opening_index"),
                            # The opening this leaf fills, by the id the opening carries.
                            "opening": (f"{'D' if plan['openings'][l['opening_index'] - 1]['kind'] == 'door' else 'O'}"
                                        f"{l['opening_index']:03d}" if l.get("opening_index") else None),
                            "host_layer": l.get("host_layer"),
                            "certainty": "observed"}
                           for index, l in enumerate(plan.get("opening_leaves") or [], start=1)],
        "legend_items": legend_items,
        "lines": lines,
        "texts": texts,
        "columns": columns,
        "stairs": stairs,
        # A flight the drawing does not tell where it goes: named, with the reason, and not
        # dropped. A renderer that throws a stair away because it has no rise is throwing away a
        # stair the drawing drew; the reader's job is to say which ones and why.
        "stairs_unlinked": stairs_unlinked,
        "suspects": plan.get("suspects") or [],
        "slabs": plan.get("slabs") or [],
        "curved_walls": _curved_walls_with_length(plan["curved_walls"]),
        # A room is not drawn as a room: it is closed out of the walls around it, so it is
        # derived, not observed, and it carries that word wherever it is used.
        # Heights written on the drawing: a level marker ("+18.00"), a clear height ("7 m clear"),
        # a stage ("stage 1.0 m high"). They are read as text, so they are reported as text with
        # the number taken out of them, and the number keeps the words it came from. A height
        # nobody wrote is not guessed: the model carries what the drawing says and nothing else.
        "heights": heights,
        # A level marker and a floor level are both called a level and they are not the same
        # number: 26-3 states 80 elevation marks over 7 values and declares one floor. The
        # marks are reported as they were read, the floor levels only from a layer that names
        # itself for floors, and the difference says which is which instead of printing 1.
        "elevations": _elevations(heights),
        "floor_levels": _floor_levels(heights),
        "origin_suspects": _origin_suspects(drawing.prims),
        "rooms": [dict(room, id=room.get("id") or f"R{index:03d}", certainty=room.get("certainty") or "derived")
                  for index, room in enumerate(plan["rooms"], start=1)],
        # One number for rooms and another for how each was arrived at: a shell reading `rooms`
        # alone saw 0 on a drawing with three spaces and asked where they went.
        "rooms_total": len(plan["rooms"]),
        "rooms_by_certainty": {
            "measured": sum(1 for room in plan["rooms"] if room.get("certainty") == "measured"),
            "derived": sum(1 for room in plan["rooms"] if room.get("certainty") != "measured")},
        "grid": plan["grid"],
        # A dimension states a number the drawing already carries; a chain is the line of them.
        "dimensions": plan.get("dimensions") or [],
        "dimension_chains": plan.get("dimension_chains") or [],
        # A grid with no names is a grid nobody can read: each bubble is tied to its line.
        "axis_labels": plan.get("axis_labels") or [],
        # The same elements in the platform's contract shape: one category from its list, the
        # wall's own footprint from its two faces, and the numbers under its names.
        "elements": _contract_elements({
            "walls": walls, "piers": piers, "openings": openings, "columns": columns,
            "stairs": stairs,
            "rooms": [dict(room, id=room.get("id") or f"R{index:03d}")
                      for index, room in enumerate(plan["rooms"], start=1)],
            "slabs": plan.get("slabs") or []},
            unit=("unit_unknown" if (drawing.meta.get("units_detail") or {}).get("unit_unknown") else "mm")),
        "units_detail": {"length": "mm",
                         "source": {"file_header": "declared", "geometry": "derived",
                                    "conflict": "unresolved", "ambiguous": "unknown"}.get(
                                        (plan.get("plot_scale") or {}).get("units_source"),
                                        "declared"),
                         # A unit read off the walls is an inference from the walls, not a
                         # measurement of the drawing: every length here leans on it, and the
                         # frame says so rather than presenting the numbers as measured.
                         "derived_from_walls": bool((plan.get("plot_scale") or {}).get(
                             "units_derived_from_walls")),
                         "unresolved": bool((plan.get("plot_scale") or {}).get("units_unresolved")),
                         "declared_mm": (plan.get("plot_scale") or {}).get("units_declared_mm"),
                         "applied_mm": (plan.get("plot_scale") or {}).get("units_applied_mm"),
                         "evidence": (drawing.meta.get("units_detail") or {}).get("evidence"),
                         # A count is a count in any unit; a length is not. When the unit is
                         # unknown the numbers a person reads must not carry a unit nobody
                         # chose - 12-.dwg read at 1 mm per unit is 0.19 m across and 193 m
                         # across, and only one of those can be written down, so neither is.
                         "unit_unknown": bool((drawing.meta.get("units_detail") or {}).get("unit_unknown")),
                         "geometry_candidates": (drawing.meta.get("units_detail") or {}).get("geometry_candidates"),
                         "choice_reason": (drawing.meta.get("units_detail") or {}).get("choice_reason"),
                         # The drawing's own statement about the system it was drawn in, and who
                         # wrote it. `converter` is not a statement by the drawing: dwg2dxf writes
                         # $MEASUREMENT into the DXF it produces and the DWG carries none, so a
                         # value from there is shown and counted as unknown, never as a fact.
                         "measurement_system": {1: "metric", 0: "imperial"}.get(
                             drawing.meta.get("measurement")),
                         "measurement_source": drawing.meta.get("measurement_source") or "absent",
                         **({"measurement_reason":
                             "the drawing declares no $MEASUREMENT and no converter wrote one: the "
                             "system it was drawn in is unknown, and 0 and 1 are both judgements"}
                            if drawing.meta.get("measurement") is None else {})},
        "counts": counts,
        "ledger": plan["ledger"],
        "layers": {name: {"role": state.get("role"), "off": state.get("off", False),
                          "frozen": state.get("frozen", False)}
                   for name, state in drawing.layers.items()},
        "notes": list(drawing.notes),
        "meta": _meta_with_wall_form(drawing.meta, plan),
        # No height is read from a plan drawing, and a number invented here reaches every
        # consumer as if it had been measured. None says "not read"; `declared` says a
        # person passed one in.
        "wall_height": wall_height,
        "wall_height_source": _height_source(wall_height),
        # Two units, two fields: the model's and the sheet's. A number that does not say which
        # one it is in cannot be checked, and the sheet is not drawn in the model's unit.
        "scale_mm": drawing.meta.get("scale_mm"),
        "paper_scale_mm": drawing.meta.get("paper_scale_mm", 1.0),
        # A drawing turned against the world is read in its own axes; this says so, and says
        # whether the turn was applied, so nobody has to infer it from the numbers.
        "rotation": plan.get("rotation") or {"deg": 0.0, "source": "none", "applied": False},
        # A layer the reader could not name is not silently "other": it is listed with what it
        # carries, so an unknown naming convention shows up as a number instead of a zero.
        "unclassified_layers": _unclassified(drawing),
        # Whether the bodies the page draws are the whole drawing or a part of it. A plan whose
        # walls are read and whose furniture, casework, floor and fill are not is not a complete
        # reading, and it says so by name instead of presenting eleven bodies as the building.
        "coverage_verdict": _coverage_verdict(drawing, walls, openings, columns, stairs,
                                              plan["rooms"], plan.get("slabs") or [],
                                              plan.get("concrete_areas") or [],
                                              piers=plan.get("piers") or []),
        # A filled region the file closes is an element: the fill inside it has an owner.
        "concrete_areas": plan.get("concrete_areas") or [],
        # How many HATCH records the file carries, and how many of them state no boundary.
        "hatch_records": plan.get("hatch_records") or {},
        "reader": _reader_identity(),
        # Which layers the walls were read from, and whether the names or the geometry found
        # them: a layer named for walls that carries none is a fact the sheet has to show.
        "walls_by_geometry": plan.get("walls_by_geometry") or {},
        # Which rule found each of those layers: a capped face pair, or faces that run together
        # without caps. A layer read by the second rule is a weaker reading and says so.
        "walls_by_geometry_rule": plan.get("walls_by_geometry_rule") or {},
        # An empty rule map here was read as "the geometry found no wall". It is not that: the
        # rule only looks at layers the names did not claim, so a drawing whose walls sit on a
        # layer called A-WALL reads its walls by face pairing and leaves this map empty. The scope
        # travels with the field, because the number was read as evidence it is not.
        "walls_by_geometry_scope": (
            "layers the names did not claim: a layer named for walls is read by the face-pair "
            "rule, so an empty map here means no unnamed layer carried walls, not that no wall "
            "was found"),
        "wall_layer_warnings": plan.get("wall_layer_warnings") or [],
        # The wall layers the plan left out on purpose, with how many walls each holds: an
        # exclusion that is not counted is a disappearance, and 168 walls went that way on 26-3.
        "excluded_wall_layers": plan.get("excluded_wall_layers") or [],
        # A fallback that was refused is a fact about the read, not an internal detail: the
        # page said "no walls" over a file another recogniser called five walls, and the
        # reason belongs where a person can read it.
        "recogniser_rejected": plan.get("recogniser_rejected"),
        # A wall outside the drawing's own stated extent, counted and named, or null with the
        # reason when the file states no extent. Carried into the model here because the model is
        # assembled from named keys, not from the plan dict: written into the plan alone it was
        # never in the answer at all.
        "walls_outside_header_extent": plan.get("walls_outside_header_extent"),
        # What the bands measured, when there were no walls to show: the numbers behind the
        # refusal, so a reader can check the count instead of trusting the sentence.
        "band_evidence": plan.get("band_evidence"),
        "layers_used": plan.get("layers_used") or {},
        # A zero is not an answer. Each one carries the line that says what was looked at.
        "zero_notes": _zero_notes(drawing, plan, counts, heights),
    }
    if svg_path:
        svg = plan_svg(model, drawing)
        with open(svg_path, "w", encoding="utf-8") as handle:
            handle.write(svg)
        model["svg"] = str(svg_path)
    if svg3d_path:
        # the same model standing up: no second reading, no second set of numbers
        with open(svg3d_path, "w", encoding="utf-8") as handle:
            handle.write(view3d_svg(model, drawing))
        model["svg3d"] = str(svg3d_path)
    # The plan handed back beside the model carries the same numbers as the model. It used to
    # keep the ones recognise wrote before the fallback ran - a zero beside a model holding six
    # walls - and anyone who checked the object instead of the page would read the zero.
    plan["counts"] = counts
    # `keep` hands back the drawing and the recognition that produced the numbers, so a caller
    # that also wants the plan does not read and recognise the file a second time.
    return (model, drawing, plan) if keep else model


def hosts_on_the_final_walls(openings, walls):
    """An opening's host and pair are the walls that stand now, not the ids read before merging.

    A gap opening's pair is two walls, and the ids it was measured between were taken before the
    walls were deduped and merged: 3 of 83 named a wall that no longer exists. An id that no
    longer means anything is not a host, so the pair is resolved again against the walls as they
    now stand, by geometry - the wall that ends where the gap begins and the one that begins
    where it ends. A host that is not a wall is not a host: an opening is re-hosted only on a wall
    that really contains it, and one that no wall contains says so and names no host.

    Both entry points call this, so the model and the plan answer the same question: the plan
    counted 8 openings with no wall and the model 11, and the difference was this rule running on
    one side only.
    """
    openings = list(openings)
    _walls_by_id = {wall["id"]: wall for wall in walls}
    for _opening in openings:
        _pair = _opening.get("host_pair")
        if not _pair:
            continue
        if all(pid in _walls_by_id for pid in _pair):
            _opening["host_pair_resolved_by"] = "ids"
            continue
        _found = _pair_of_walls_around_a_gap(_opening, walls)
        if _found:
            _opening["host_pair"] = _found
            _opening["host_pair_resolved_by"] = "geometry"
        else:
            _opening["host_pair"] = None
            _opening["host_pair_resolved_by"] = None
            _opening["host_pair_unresolved_reason"] = (
                "the wall this gap was measured between is not in the final wall list, and no "
                "two collinear walls end at this gap's two sides")
    for _opening in openings:
        _host = _opening.get("host")
        if not _host or _host in _walls_by_id:
            continue
        _replacement = _wall_that_contains(_opening, walls)
        if _replacement is not None:
            _opening["host"] = _replacement
            _opening["host_resolved_by"] = "geometry"
        else:
            _opening["host"] = None
            _opening["host_type"] = None
            _opening["host_resolved_by"] = None
            _opening["host_absent_reason"] = (
                f"named {_host}, which is not in the final wall list, and no wall on this "
                "opening's own line contains it")
    return openings


def _pair_of_walls_around_a_gap(opening, walls, tolerance_mm=600.0, touch_mm=60.0):
    """The two walls that end at the two sides of a gap opening, or None.

    A gap is a hole between two collinear walls. The pair is found by geometry, not by id:
    take the walls on the opening's own line, and ask which one ends where the gap starts and
    which one begins where the gap ends. Nothing is assumed about their order in the list.
    """
    point = opening.get("axis_point")
    width = opening.get("width")
    if not point or not width:
        return None
    half = width / 2.0
    candidates = []
    for wall in walls:
        (ax, ay), (bx, by) = wall["start"], wall["end"]
        horizontal = abs(bx - ax) >= abs(by - ay)
        offset = ay if horizontal else ax
        mine = point[1] if horizontal else point[0]
        if abs(offset - mine) <= tolerance_mm:
            candidates.append((wall, horizontal,
                               (ax, bx) if horizontal else (ay, by)))
    if not candidates:
        return None
    along = point[0] if candidates[0][1] else point[1]
    gap_start, gap_end = along - half, along + half
    left = right = None
    for wall, _horizontal, (lo, hi) in candidates:
        if abs(hi - gap_start) <= touch_mm:
            left = wall
        if abs(lo - gap_end) <= touch_mm:
            right = wall
    if left is None or right is None or left is right:
        return None
    return [left["id"], right["id"]]


def _wall_that_contains(opening, walls, tolerance_mm=600.0, slack_mm=0.5):
    """The wall whose line and span really contain this opening, or None.

    Containment is measured, not assumed: the wall must be on the opening's own line and its
    span must cover the opening's station on that wall. A wall that is merely nearby is not a
    host, and returning one would put the opening back outside its wall.
    """
    point = opening.get("axis_point")
    width = opening.get("width")
    if not point:
        return None
    half = (width or 0.0) / 2.0
    for wall in walls:
        (ax, ay), (bx, by) = wall["start"], wall["end"]
        horizontal = abs(bx - ax) >= abs(by - ay)
        offset = ay if horizontal else ax
        mine = point[1] if horizontal else point[0]
        if abs(offset - mine) > tolerance_mm:
            continue
        lo, hi = ((ax, bx) if horizontal else (ay, by))
        lo, hi = min(lo, hi), max(lo, hi)
        along = point[0] if horizontal else point[1]
        if lo - slack_mm <= along - half and along + half <= hi + slack_mm:
            return wall["id"]
    return None


def _height_source(wall_height):
    """Where an element's height came from: a person (`declared`) or nowhere (`none`)."""
    return "declared" if wall_height is not None else "none"
