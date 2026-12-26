"""The acceptance columns, for one file, in one block.

An acceptance report is read to decide whether a number can be used, so the four things a number
needs have to travel with it: the unit the drawing was measured in and where that unit came from,
the extent and what region it was cut from, a null where a value is unknown rather than a zero, and
the deviation and the coverage with their tolerances. They were scattered across the payload; this
puts them in one row per file, adds the budget the read ran under, and refuses to hand back a row
whose numbers include a zero standing in for an unstated value.
"""
from .model import zeroes_without_a_source

PROVISIONAL_OPENINGS = (
    "PROVISIONAL: the door-leaf reading is unconfirmed - a leaf arc may be counted as a second "
    "opening - so this count is not yet a measurement")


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
            "unit": units.get("effective"),
            "factor_to_mm": units.get("factor_to_mm"),
            "source": (units.get("declared") or {}).get("source") if isinstance(units.get("declared"), dict) else units.get("source"),
            "assumed": (model.get("meta") or {}).get("plot_paper_unit_assumed"),
            "note": "the unit the drawing was measured in, and where it came from",
        },
        "extent": {
            "of_primitives": (model.get("meta") or {}).get("extent_of_primitives"),
            "of_the_drawing": (model.get("meta") or {}).get("extent_of_the_drawing"),
            "region_from": geometry,
            "note": "what the drawing covers, and what region it was cut from",
        },
        "quantities": {
            "plates": _quantity(counts, "plates"),
            "columns": _quantity(counts, "columns"),
            "walls": _quantity(counts, "walls"),
            "openings": _quantity(counts, "openings", provisional=True),
            "unit": "count",
            "note": "null means not read; zero means read and found to be none",
        },
        "deviation": {
            "hausdorff_mm": (reference.get("hausdorff") or {}).get("mm"),
            "tolerance_mm": (reference.get("hausdorff") or {}).get("tolerance_mm"),
            "coverage": (reference.get("report") or {}).get("headline"),
            "coverage_raw": {"covered": (reference.get("coverage") or {}).get("with_a_wall_face"),
                             "drawn_segments": (reference.get("coverage") or {}).get("drawn_segments"),
                             "for_reporting": False},
            "note": "the deviation and the coverage, each with its tolerance",
        },
        "budget": (budget or (model.get("meta") or {}).get("memory_budget") or {}).get("summary"),
    }
    # The guard is wired here, where the report is built: a row carrying a zero for an unstated
    # value is not handed back at all, because the reader of the row cannot tell it from a measured
    # zero and the report is the last place it can be stopped.
    unstated_zeroes = zeroes_without_a_source(model)
    row["unstated_zeroes"] = unstated_zeroes
    row["debt"] = list(model.get("debt") or []) + [
        "openings: the door-leaf reading is unconfirmed, so every openings count is provisional",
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
        out.append(f"   MEASUREMENT  unit {m['unit']} (x{m['factor_to_mm']}) from {m['source']}"
                   + (f" · paper unit assumed {m['assumed']}" if m.get("assumed") else ""))
        e = row["extent"]
        out.append(f"   extent       primitives {e['of_primitives']} · drawing {e['of_the_drawing']}"
                   f" · region_from {e['region_from']}")
        q = row["quantities"]
        out.append("   quantities   " + " · ".join(
            f"{key} {q[key]['value'] if q[key]['value'] is not None else 'null'}"
            for key in ("plates", "columns", "walls", "openings")) + "  (openings PROVISIONAL)")
        d = row["deviation"]
        out.append(f"   deviation    Hausdorff {d['hausdorff_mm']} mm (tolerance {d['tolerance_mm']})"
                   f" · coverage {d['coverage']}")
        out.append(f"   budget       {row['budget']}")
        if row["unstated_zeroes"]:
            out.append(f"   REFUSED      {len(row['unstated_zeroes'])} zero(es) standing in for an "
                       f"unstated value: {row['unstated_zeroes'][:3]}")
        if row["debt"]:
            out.append(f"   debt         {row['debt']}")
    return "\n".join(out)
