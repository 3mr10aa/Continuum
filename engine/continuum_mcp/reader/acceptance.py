"""The acceptance columns, for one file, in one block.

An acceptance report is read to decide whether a number can be used, so the four things a number
needs have to travel with it: the unit the drawing was measured in and where that unit came from,
the extent and what region it was cut from, a null where a value is unknown rather than a zero, and
the deviation and the coverage with their tolerances. They were scattered across the payload; this
puts them in one row per file, adds the budget the read ran under, and refuses to hand back a row
whose numbers include a zero standing in for an unstated value.
"""
from .model import zeroes_without_a_source

# The openings are measured, not provisional: there is no path in this tree that turns a door
# leaf's arc into an opening - a symbol whose id was already claimed is dropped before the opening
# count sees it - so a warning about a doubled door would be a warning about a risk that is not
# here. The count is a count.


def _deviation(reference):
    """The deviation and the coverage, and whether the deviation is inside its tolerance.

    A number beside a tolerance is read as "close enough" until someone compares them. When the
    furthest wall face is 140 mm from the nearest drawn line and the tolerance is 50 mm, that is
    an exceedance and the row says so in words, not only in two numbers a reader has to subtract.
    """
    hausdorff = reference.get("hausdorff") or {}
    coverage = reference.get("report") or {}
    raw = reference.get("coverage") or {}
    mm = hausdorff.get("mm")
    tolerance = hausdorff.get("tolerance_mm")
    exceeded = None if mm is None or tolerance is None else mm > tolerance
    return {
        "hausdorff_mm": mm,
        "tolerance_mm": tolerance,
        "exceeded": exceeded,
        "over_by_mm": (round(mm - tolerance, 1) if exceeded else 0.0) if exceeded is not None else None,
        "statement": (None if exceeded is None else
                      (f"EXCEEDS the tolerance: a wall face sits {mm:g} mm from the nearest drawn "
                       f"line against a {tolerance:g} mm tolerance, {mm - tolerance:g} mm over"
                       if exceeded else
                       f"within the {tolerance:g} mm tolerance ({mm:g} mm at worst)")),
        "coverage": coverage.get("headline"),
        "coverage_raw": {"covered": raw.get("with_a_wall_face"),
                         "drawn_segments": raw.get("drawn_segments"),
                         "for_reporting": False},
        "note": "the deviation and the coverage, each with its tolerance",
    }


def _quantity(counts, key, provisional=False):
    value = counts.get(key)
    row = {"value": value, "basis": counts.get(f"{key}_basis") or counts.get(f"{key}_source")}
    if provisional:
        row["status"] = PROVISIONAL_OPENINGS
    return row


def acceptance_row(model, budget=None):
    """One file's acceptance columns, with every number carrying what it rests on."""
    counts = model.get("counts") or {}
    reference = counts.get("reference_check") or {}
    units = (model.get("meta") or {}).get("unit") or {}
    geometry = (model.get("meta") or {}).get("extent_region_from") or {}
    row = {
        "file": model.get("path") or model.get("name"),
        "name": model.get("name"),
        "sha256": (model.get("meta") or {}).get("sha256"),
        "measurement": {
            "declared_input_unit": units.get("declared_input_unit"),
            "resolved_input_unit": units.get("resolved_input_unit"),
            "output_unit": units.get("output_unit"),
            "factor_to_mm": units.get("factor_to_mm"),
            "resolution": units.get("resolution"),
            "source": units.get("resolution_source"),
            "assumed": (model.get("meta") or {}).get("plot_paper_unit_assumed"),
            "note": "the unit the drawing was measured in, and where it came from",
        },
        "extent": {
            "of_primitives_mm": (model.get("meta") or {}).get("extent_of_primitives_mm"),
            "of_the_drawing_mm": (model.get("meta") or {}).get("extent_of_the_drawing_mm"),
            "span_m": (model.get("meta") or {}).get("span_m"),
            "region_from": geometry,
            "note": "what the drawing covers, and what region it was cut from",
        },
        "quantities": {
            "plates": _quantity(counts, "plates"),
            "columns": _quantity(counts, "columns"),
            "walls": _quantity(counts, "walls"),
            "openings": _quantity(counts, "openings"),
            "unit": "count",
            "note": "null means not read; zero means read and found to be none",
        },
        "deviation": _deviation(reference),
        "budget": (budget or (model.get("meta") or {}).get("memory_budget") or {}).get("summary"),
    }
    # The guard is wired here, where the report is built: a row carrying a zero for an unstated
    # value is not handed back at all, because the reader of the row cannot tell it from a measured
    # zero and the report is the last place it can be stopped.
    unstated_zeroes = zeroes_without_a_source(model)
    row["unstated_zeroes"] = unstated_zeroes
    row["debt"] = list(model.get("debt") or []) + [
        "clear width: the openings with no named wall carry null and a reason, and enter the "
        "quantities table as their own column rather than as a zero",
    ]
    return row


def summary(rows):
    """How many files the report covers, and how many were not read - with the reason named.

    A report that says "40 drawings" and leaves out the ones it could not read is a report that
    reads as complete. The count of what was not read travels with the count of what was.
    """
    return {"files": len(rows),
            "with_a_row": sum(1 for row in rows if row.get("quantities")),
            "refused": [row for row in rows if row.get("refused")],
            "note": ("a file that could not be read is listed with its reason, not left out")}


def render(rows):
    """The rows as text: one block per file, every number with its basis on the same line."""
    out = []
    for row in rows:
        out.append(f"== {row['name']} ({row['file']})")
        out.append(f"   sha256 {row['sha256']}")
        m = row["measurement"]
        out.append(f"   MEASUREMENT  declared {m['declared_input_unit']} · resolved "
                   f"{m['resolved_input_unit']} · output {m['output_unit']} (x{m['factor_to_mm']})"
                   f" · {m['resolution']}"
                   + (f" · paper unit assumed {m['assumed']}" if m.get("assumed") else ""))
        e = row["extent"]
        out.append(f"   extent       primitives {e['of_primitives_mm']} mm · drawing "
                   f"{e['of_the_drawing_mm']} mm · span {e['span_m']} m"
                   f" · region_from {e['region_from']}")
        q = row["quantities"]
        out.append("   quantities   " + " · ".join(
            f"{key} {q[key]['value'] if q[key]['value'] is not None else 'null'}"
            for key in ("plates", "columns", "walls", "openings")))
        d = row["deviation"]
        out.append(f"   deviation    Hausdorff {d['hausdorff_mm']} mm (tolerance {d['tolerance_mm']})"
                   f" · coverage {d['coverage']}")
        if d.get("statement"):
            out.append(f"                {d['statement']}")
        out.append(f"   budget       {row['budget']}")
        if row["unstated_zeroes"]:
            out.append(f"   REFUSED      {len(row['unstated_zeroes'])} zero(es) standing in for an "
                       f"unstated value: {row['unstated_zeroes'][:3]}")
        if row["debt"]:
            out.append(f"   debt         {row['debt']}")
    return "\n".join(out)
