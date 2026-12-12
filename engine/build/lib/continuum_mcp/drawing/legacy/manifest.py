#!/usr/bin/env python3
"""The run manifest: the record a run is judged by.

One flat record. A single `route` value today, the same field a route chain fills tomorrow.
`questions`, `corrections` and `refusals` are present even when they are empty, so nothing written
for the first run has to be migrated later.

Two rules are enforced here rather than described:

- An element record carries the rule id only. The mapping table is one artefact per run; repeating
  it inside every element is the token mistake this module exists to prevent.
- The coverage line must reconcile: created + refused + questions_open equals the candidate curve
  count. A manifest whose numbers do not add up is invalid, not merely surprising.
"""
import hashlib
import re

ROUTES = ("desktop-revit", "local-console", "aps-design-automation")
TOP_LEVEL = ("run_id", "route", "drawing", "dwg_sha256", "host", "counts", "coverage",
             "elements", "questions", "corrections", "refusals")
FORBIDDEN_IN_ELEMENT = ("mapping", "table", "catalogue", "map")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def dwg_hash(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def empty(run_id, drawing, route="desktop-revit"):
    """The manifest as the first real conversion writes it: flat, complete, nothing invented."""
    return {
        "run_id": run_id,
        "route": route,
        "drawing": drawing,
        "dwg_sha256": "",
        "host": {},
        "counts": {"candidate_curves": 0, "created": 0, "refused": 0, "questions_open": 0},
        "coverage": "",
        "elements": [],
        "questions": [],
        "corrections": [],
        "refusals": [],
    }


def validate(record):
    """Every problem in one list. An empty list means the manifest is valid."""
    problems = []
    for key in TOP_LEVEL:
        if key not in record:
            problems.append("missing key: " + key)
    if problems:
        return problems

    route = record.get("route")
    if not isinstance(route, str) or not route:
        problems.append("route must be a single string, not " + type(route).__name__)
    elif route not in ROUTES:
        problems.append("route " + route + " is not one of " + ", ".join(ROUTES))

    for key in ("questions", "corrections", "refusals", "elements"):
        if not isinstance(record.get(key), list):
            problems.append(key + " must be a list")

    digest = record.get("dwg_sha256") or ""
    if not HEX64.match(digest):
        problems.append("dwg_sha256 must be 64 lowercase hex characters")

    host = record.get("host")
    if not isinstance(host, dict) or not host:
        problems.append("host must name the binary that ran")

    counts = record.get("counts") or {}
    numbers = {}
    for key in ("candidate_curves", "created", "refused", "questions_open"):
        value = counts.get(key)
        if not isinstance(value, int) or value < 0:
            problems.append("counts." + key + " must be a non-negative integer")
        else:
            numbers[key] = value
    if len(numbers) == 4:
        total = numbers["created"] + numbers["refused"] + numbers["questions_open"]
        if total != numbers["candidate_curves"]:
            problems.append("coverage does not reconcile: " + str(numbers["created"]) + " created + "
                            + str(numbers["refused"]) + " refused + "
                            + str(numbers["questions_open"]) + " questions_open = " + str(total)
                            + ", candidate curve count is " + str(numbers["candidate_curves"]))
        if record.get("coverage") != coverage_line(numbers):
            problems.append("coverage line does not match the counts")

    seen = set()
    for index, element in enumerate(record.get("elements") or []):
        where = "element " + str(index)
        if not isinstance(element, dict):
            problems.append(where + " is not an object")
            continue
        for key in ("element_id", "rule_id", "layer"):
            if not element.get(key):
                problems.append(where + " has no " + key)
        if not (element.get("handle") or element.get("curve")):
            problems.append(where + " has neither a source handle nor a curve coordinate")
        for key in element:
            if key in FORBIDDEN_IN_ELEMENT:
                problems.append(where + " repeats the " + key + "; it must carry the rule id only")
        element_id = element.get("element_id")
        if element_id:
            if element_id in seen:
                problems.append(where + " repeats element_id " + str(element_id))
            seen.add(element_id)
    return problems


def coverage_line(counts):
    return ("created=" + str(counts.get("created", 0))
            + " refused=" + str(counts.get("refused", 0))
            + " questions_open=" + str(counts.get("questions_open", 0))
            + " candidate_curves=" + str(counts.get("candidate_curves", 0)))


def summary(record):
    """The default answer: counts, the route, and whether the manifest is valid. No element list."""
    counts = record.get("counts") or {}
    return {
        "run_id": record.get("run_id"),
        "route": record.get("route"),
        "counts": counts,
        "coverage": record.get("coverage"),
        # Curves settled without a question against curves that needed one, same per-curve
        # denominator as the coverage invariant. Absent on older manifests.
        "resolution": record.get("resolution") or {},
        "elements": len(record.get("elements") or []),
        "questions": len(record.get("questions") or []),
        "refusals": len(record.get("refusals") or []),
        "problems": validate(record),
    }


def element_page(record, handle_from=None, handle_to=None, limit=50):
    """Detail on request: one page of element records, selected by source handle range.

    Handles are AutoCAD hexadecimal strings, so the comparison is on their integer value where the
    handle parses as one, and a page means the same thing twice. A record whose handle is not
    hexadecimal (a stand-in, a curve id, an element with no handle at all) is still an element that
    exists: it is listed after the ordered ones rather than silently dropped, because a caller that
    asks what was built must never be told "nothing" by a manifest full of records.
    """
    def as_int(value):
        try:
            return int(str(value), 16)
        except (TypeError, ValueError):
            return None

    low = as_int(handle_from) if handle_from else None
    high = as_int(handle_to) if handle_to else None
    elements = record.get("elements") or []
    numbered, unnumbered = [], []
    for element in elements:
        value = as_int(element.get("handle"))
        if value is None:
            unnumbered.append(element)
            continue
        if low is not None and value < low:
            continue
        if high is not None and value > high:
            continue
        numbered.append((value, element))
    numbered.sort(key=lambda pair: pair[0])
    rows = [element for _, element in numbered] + unnumbered
    total = len(rows)
    rows = rows[:max(1, int(limit))]
    return {"count": total, "returned": len(rows), "elements": rows}


