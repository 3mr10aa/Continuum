# SPDX-License-Identifier: GPL-3.0-or-later
"""The .rvt reader in its own process: rvt-rs is called, never trusted in-process.

    python -m unified_bim.rvt_worker --file model.rvt --out record.json [--phase NAME]

Why a separate process: `rvt` is a native extension parsing a binary container
written by another program. A panic in it is a dead process, not a dead engine,
and the caller gets the contract's own number instead of a traceback in the app.

What it writes is one JSON record:

    exit_code   the contract's six: 0 read, 2 refused or unreadable, 3 read but
                partial, 4 the reader is not installed, 5 the reader failed
    reason      one sentence, for a person, when exit_code is not 0
    elements    one record per building element: identity, category, family and
                type name, level, material, and geometry where the file carries it
    manifest    the coverage manifest: what was read, what was not, and the
                fraction that came with real geometry rather than a box

The manifest is the product. A percentage that cannot be traced to the counts it
came from is a claim, so every number here is derived from the reader's own
reported counts and written down beside them.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
import time
import traceback
import warnings
from pathlib import Path

from ..._vendor.revit_wheel import RvtWheelCorrupt, RvtWheelMissing
from ..._vendor.revit_wheel import load as load_rvt
from . import revit_parameters
from . import step_geometry as step

EXIT_READ, EXIT_REFUSED, EXIT_PARTIAL, EXIT_MISSING, EXIT_FAILED, EXIT_TIMEOUT = 0, 2, 3, 4, 5, 6

#: IFC type -> the package's category. The contract's own vocabulary is in
#: `contract.CATEGORY_CODES`; a category that is not in it lands on "other" and
#: stays visible in the element record under `ifc_type`.
CATEGORY = {
    "IFCWALL": "wall", "IFCWALLSTANDARDCASE": "wall", "IFCWALLELEMENTEDCASE": "wall",
    "IFCCURTAINWALL": "wall",
    "IFCDOOR": "door", "IFCWINDOW": "window",
    "IFCCOLUMN": "column",
    "IFCBEAM": "beam", "IFCMEMBER": "beam",
    "IFCSLAB": "slab", "IFCPLATE": "slab", "IFCCOVERING": "slab", "IFCROOF": "slab",
    "IFCFOOTING": "foundation",
    "IFCSTAIR": "stair", "IFCSTAIRFLIGHT": "stair", "IFCRAMP": "stair", "IFCRAMPFLIGHT": "stair",
    "IFCRAILING": "railing",
    "IFCSPACE": "space",
    "IFCREINFORCINGBAR": "rebar",
    "IFCFURNITURE": "furniture", "IFCFURNISHINGELEMENT": "furniture",
    "IFCSYSTEMFURNITUREELEMENT": "furniture",
    "IFCLIGHTFIXTURE": "light", "IFCFLOWTERMINAL": "terminal",
    "IFCPIPESEGMENT": "pipe", "IFCDUCTSEGMENT": "duct", "IFCCABLECARRIERSEGMENT": "tray",
    # Fittings are counted, not measured along a length, so one category holds them; the
    # difference between a duct fitting and a pipe fitting belongs to the system, not the count.
    "IFCDUCTFITTING": "fitting", "IFCPIPEFITTING": "fitting", "IFCCABLECARRIERFITTING": "fitting",
    "IFCAIRTERMINAL": "terminal", "IFCFIRESUPPRESSIONTERMINAL": "terminal",
    "IFCELECTRICAPPLIANCE": "equipment", "IFCSANITARYTERMINAL": "terminal",
    "IFCGEOGRAPHICELEMENT": "site", "IFCSITE": "site", "IFCBUILDINGELEMENTPROXY": "other",
    "IFCELEMENTASSEMBLY": "other", "IFCPROXY": "other",
}

#: Element records the export writes per building element. Anything else in the
#: IFC (storeys, property sets, styles) is not an element and is not counted.
PRODUCTS = tuple(CATEGORY)

#: The entity types geometry needs. Everything else in an export - property sets,
#: styles, quantities, relations - is dropped as it is read: on a real MEP project
#: those are the bulk of a 150 MB file and none of them is geometry.
GEOMETRY_ENTITIES = set(PRODUCTS) | {
    "IFCCARTESIANPOINT", "IFCDIRECTION", "IFCCARTESIANPOINTLIST2D", "IFCCARTESIANPOINTLIST3D",
    "IFCAXIS2PLACEMENT2D", "IFCAXIS2PLACEMENT3D", "IFCLOCALPLACEMENT", "IFCPRODUCTDEFINITIONSHAPE",
    "IFCSHAPEREPRESENTATION", "IFCREPRESENTATIONMAP", "IFCMAPPEDITEM",
    "IFCCARTESIANTRANSFORMATIONOPERATOR3D", "IFCCARTESIANTRANSFORMATIONOPERATOR3DNONUNIFORM",
    "IFCTRIANGULATEDFACESET", "IFCPOLYGONALFACESET", "IFCFACETEDBREP", "IFCCLOSEDSHELL",
    "IFCOPENSHELL", "IFCORIENTEDCLOSEDSHELL", "IFCFACE", "IFCFACEOUTERBOUND", "IFCFACEBOUND",
    "IFCPOLYLOOP", "IFCPOLYLINE", "IFCINDEXEDPOLYCURVE", "IFCCOMPOSITECURVE", "IFCCIRCLE",
    "IFCELLIPSE", "IFCTRIMMEDCURVE", "IFCEXTRUDEDAREASOLID", "IFCBOOLEANRESULT",
    "IFCBOOLEANCLIPPINGRESULT", "IFCBOUNDINGBOX", "IFCRECTANGLEPROFILEDEF", "IFCCIRCLEPROFILEDEF",
    "IFCARBITRARYCLOSEDPROFILEDEF", "IFCARBITRARYPROFILEDEFWITHVOIDS", "IFCELLIPSEPROFILEDEF",
    "IFCISHAPEPROFILEDEF", "IFCSWEPTDISKSOLID", "IFCFIXEDREFERENCESWEPTAREASOLID",
    "IFCPROJECT", "IFCSIUNIT", "IFCUNITASSIGNMENT", "IFCBUILDINGSTOREY",
    "IFCRELCONTAINEDINSPATIALSTRUCTURE", "IFCRELAGGREGATES",
    "IFCRELVOIDSELEMENT", "IFCRELFILLSELEMENT", "IFCOPENINGELEMENT",
}

#: An export larger than this is read for elements and boxes but its geometry is not
#: parsed: the text alone would be most of the process's memory, and a killed process
#: tells nobody anything.
MAX_IFC_BYTES = 220 * 1024 * 1024

#: The geometry parse's own memory bound, in MB above the export that is already held.
#:
#: 400 MB, and the reason it is 400: `rvt`'s decode and export cost 673 MB on a real MEP
#: project and cannot be reduced from here, so what this number bounds is what our code
#: adds on top. 673 + 400 = 1,073 MB, which leaves ~950 MB of the 2 GB container this was
#: measured in, and ~2.9 GB of the 4 GB machine the app runs on. 800 MB would put the read
#: back at 1.47 GB - 75% of the container, which is the state that gets killed. 200 MB
#: leaves no room for one large element's coordinates beside the index. The number is a
#: guard, not a target: the read is expected to come in well under it, and when it does not,
#: the read stops and says `memory_bound_reached` instead of being killed without a word.
MEMORY_BOUND_MB = 400

REAL_GEOMETRY = ("mesh", "brep", "extrusion")

#: IFC type -> discipline, for the disciplines an IFC type actually determines. A wall or a
#: slab does not say whether it is architectural or structural, so those stay unknown with a
#: reason instead of being filed as "arch" by default: a structural wall filed under
#: architecture is a wrong number with a plausible label. Fire protection is its own
#: discipline in MEP work, and the contract's own comment says it is waiting to be added.
DISCIPLINE = {
    "IFCDUCTSEGMENT": "mech", "IFCDUCTFITTING": "mech", "IFCAIRTERMINAL": "mech",
    "IFCFLOWTERMINAL": "mech", "IFCFLOWSEGMENT": "mech", "IFCFLOWFITTING": "mech",
    "IFCPIPESEGMENT": "plumb", "IFCPIPEFITTING": "plumb", "IFCSANITARYTERMINAL": "plumb",
    "IFCCABLECARRIERSEGMENT": "elec", "IFCCABLECARRIERFITTING": "elec",
    "IFCLIGHTFIXTURE": "elec", "IFCELECTRICAPPLIANCE": "elec", "IFCOUTLET": "elec",
    "IFCFIRESUPPRESSIONTERMINAL": "fire", "IFCFIRESUPPRESSIONSEGMENT": "fire",
}


def _peak_mb():
    """This process's peak resident memory, in MB, or None when the platform will not say.

    `resource` is POSIX only; on Windows the same number comes from the process's own
    PeakWorkingSetSize. A read that cannot measure itself says so rather than guessing.
    """
    try:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # Linux reports kilobytes, macOS bytes.
        return round(peak / 1024.0, 1) if sys.platform != "darwin" else round(peak / (1024.0 * 1024.0), 1)
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                            ("PeakPagefileUsage", ctypes.c_size_t)]
            counters = Counters()
            counters.cb = ctypes.sizeof(Counters)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return round(counters.PeakWorkingSetSize / (1024.0 * 1024.0), 1)
        except Exception:
            pass
    return None


def _rss_mb():
    """This process's resident memory right now, in MB, or None where it cannot be read.

    `_peak_mb` is a high-water mark that never comes down, so on a read whose export already
    peaked at 672 MB it cannot show what the parse adds. This one is the current number, so
    the difference across the parse is the parse's own working set.
    """
    try:
        with open("/proc/self/status", "r", encoding="ascii", errors="replace") as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024.0, 1)
    except Exception:
        pass
    return None


#: What this build now does, against the reader's own list of what it cannot do. An entry
#: that is no longer true is removed and its remainder named with a count: a list of
#: "unsupported" that still names something supported is a stale claim, and it is read as a
#: fact by everyone downstream.
COVERED_FEATURES = {
    "schema_field_wall_instances": (
        "the model emits walls as instances with a start, an end, a thickness and a height",
        "walls_without_a_plan_axis"),
    # The reader names the same gap two ways depending on the file; both are the same claim.
    "door_window_host_wall_binding": (
        "doors and windows are typed from the IFC type and bound to their wall through "
        "IfcRelVoidsElement and IfcRelFillsElement",
        "doors_and_windows_with_no_host_named"),
    "typed_door_window_discrimination_and_host_binding": (
        "doors and windows are typed from the IFC type and bound to their wall through "
        "IfcRelVoidsElement and IfcRelFillsElement",
        "doors_and_windows_with_no_host_named"),
    # The reader says the element parameters are only partly decoded because a built-in
    # parameter has an id and no name. Every row now has a name except the ids Autodesk does
    # not publish, and those are named by id and counted rather than left as a word.
    "partial_revit_element_parameters": (
        "every parameter row the reader decodes is named: the file names its own, and a "
        "built-in id is named from the table generated from Autodesk's published "
        "BuiltInParameter enumeration (coverage.parameters.table)",
        "parameters_built_in_rows_without_a_name"),
}


def _covered_features(features: list, **counts) -> tuple:
    """The reader's unsupported list, minus what this build now does, with the rest named."""
    remaining, covered = [], []
    for feature in features:
        entry = COVERED_FEATURES.get(feature)
        if entry is None:
            remaining.append(feature)
            continue
        covered_by, remainder_key = entry
        remainder = counts.get(f"{remainder_key}_text") or (
            f"{counts.get(remainder_key, 0)} {remainder_key.replace('_', ' ')}")
        covered.append({"feature": feature, "covered_by": covered_by,
                        "remainder": remainder,
                        "note": ("removed from unsupported_features because this build does it; the part "
                                 "that is still not done is named in remainder, with its count")})
    return remaining, covered


def _parameters(elements: list) -> tuple:
    """Every parameter row the reader decoded, named where the file or Autodesk names it.

    A .rvt element table stores a parameter's value and, for a built-in parameter, its integer
    id. The file names its own parameters; the built-in ones it does not, because their names
    live in Revit. `revit_parameters` carries the names Autodesk publishes, so a built-in row
    gets a name here, and the ids it does not publish are counted with their rows.

    What is attached to an element, and what is not:

    * a string, an integer or an element id is attached as it is - none of them carries a unit;
    * a double is attached only when the reader reported the SI unit it converts to, and then
      the unit is part of the key (`WALL_BASE_OFFSET_m`). A Revit double is stored in the
      file's internal unit and the reader reports no unit for most of them; a number attached
      without its unit is a number someone will read as millimetres, so those are counted under
      `not_attached` instead of guessed at.
    """
    rows = named_by_file = built_in = named_from_table = 0
    by_kind: dict = {}
    built_in_ids: dict = {}
    attached: dict = {}
    not_attached = {"no_value": 0, "double_without_a_unit": 0}
    for element in elements:
        here = element.get("parameters") or []
        resolved = {}
        for row in here:
            if row.get("kind") == "built_in" and revit_parameters.name_of(row.get("parameter_id")):
                resolved[row.get("parameter_id")] = row.get("value")
        found = {}
        for row in here:
            rows += 1
            kind = row.get("kind") or "unknown"
            by_kind[kind] = by_kind.get(kind, 0) + 1
            name = row.get("name")
            parameter_id = row.get("parameter_id")
            if name:
                named_by_file += 1
            elif kind == "built_in":
                built_in += 1
                entry = built_in_ids.setdefault(parameter_id, {"rows": 0, "classes": set(),
                                                               "storage_types": set(), "twin_rows": 0,
                                                               "twin_names": set()})
                entry["rows"] += 1
                entry["classes"].add(element.get("class_name") or "")
                entry["storage_types"].add(row.get("storage_type") or "")
                name = revit_parameters.name_of(parameter_id)
                if name:
                    named_from_table += 1
                else:
                    # The id is not published. Its value is still not lost when this element
                    # carries the same value under a parameter that has a name - counted, and
                    # never turned into a name of its own.
                    twins = [revit_parameters.name_of(other) for other, value in resolved.items()
                             if other != parameter_id and value == row.get("value")
                             and value not in (None, "")]
                    if twins:
                        entry["twin_rows"] += 1
                        entry["twin_names"].update(twins)
            if not name:
                continue
            value = row.get("value")
            if value in (None, ""):
                not_attached["no_value"] += 1
                continue
            if row.get("storage_type") == "Double":
                unit, si_value = row.get("si_unit"), row.get("si_value")
                if not unit or si_value is None:
                    not_attached["double_without_a_unit"] += 1
                    continue
                found[f"{name}_{unit}"] = si_value
            else:
                found[name] = value
        if found:
            attached[str(element.get("id"))] = found
    unresolved = []
    for parameter_id, entry in sorted(built_in_ids.items(), key=lambda kv: -kv[1]["rows"]):
        if revit_parameters.name_of(parameter_id):
            continue
        names = sorted(entry["twin_names"])
        unresolved.append({
            "parameter_id": parameter_id,
            "rows": entry["rows"],
            "classes": sorted(c for c in entry["classes"] if c),
            "storage_types": sorted(s for s in entry["storage_types"] if s),
            "rows_whose_value_the_same_element_carries_under_a_named_parameter": entry["twin_rows"],
            "named_parameter_with_the_same_value": names[0] if len(names) == 1 else None,
        })
    coverage = {
        "rows": rows,
        "rows_named_by_the_file": named_by_file,
        "rows_built_in": built_in,
        "rows_named_from_the_table": named_from_table,
        "rows_built_in_without_a_name": built_in - named_from_table,
        "rows_with_no_name": rows - named_by_file - named_from_table,
        "built_in_ids": len(built_in_ids),
        "built_in_ids_named_from_the_table": len(built_in_ids) - len(unresolved),
        "built_in_ids_not_in_the_table": unresolved,
        "attached_rows": sum(len(values) for values in attached.values()),
        "attached_elements": len(attached),
        "not_attached": not_attached,
        "by_kind": dict(sorted(by_kind.items())),
        "table": revit_parameters.describe(),
        "note": ("rows is every parameter row the reader decoded, and each one is counted once: "
                 "attached_rows (a name and a value), not_attached.no_value (the file stores no "
                 "value), not_attached.double_without_a_unit (a double whose unit the reader did "
                 "not report), or rows_with_no_name (a built-in id Autodesk does not publish). "
                 "A parameter key that carries a quantity carries its unit: WALL_BASE_OFFSET_m is "
                 "metres because the reader reported the SI unit it converted to"),
    }
    return attached, coverage


def _memory_report(stages: dict, machine_mb: int = 4096, reserve_mb: int = 1024) -> dict:
    """What the read cost, what is left on a 4 GB machine, and whether it fits.

    The peak is not the number that matters to a person running the app: the app itself is
    already on the machine. So the record states the read's peak, the headroom left on a
    4 GB machine, and a verdict - and the verdict is a fact about this read, not a hope.
    """
    peaks = {name: value for name, value in stages.items() if value is not None}
    peak = max(peaks.values()) if peaks else None
    if peak is None:
        return {"measured": False,
                "why": "this platform did not report the process's peak memory"}
    headroom = round(machine_mb - peak, 1)
    if headroom >= reserve_mb:
        verdict = "fits"
    elif headroom > 0:
        verdict = "tight: it fits, but leaves less than the reserve for the app and the model"
    else:
        verdict = "does not fit: the read alone needs more than this machine has"
    return {"measured": True, "decode_peak_mb": stages.get("decode"), "export_peak_mb": stages.get("export"),
            "parse_peak_mb": stages.get("parse"), "read_peak_mb": peak,
            "machine_mb_assumed": machine_mb, "reserve_mb": reserve_mb,
            "headroom_on_4gb_mb": headroom, "verdict": verdict,
            "note": ("peaks are this process's own, taken at each stage; decode is the reader's, "
                     "which a bounded parse cannot reduce, and parse is the one it can")}


def _mm(value, factor=1000.0):
    return None if value is None else round(float(value) * factor, 1)


def _float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _family_and_type(name: str):
    """'Basic Wall:SIP 202mm Wall - conc clad:198694' -> ('Basic Wall', 'SIP 202mm ...')."""
    parts = [p for p in str(name or "").split(":") if p]
    if len(parts) >= 3 and parts[-1].isdigit():
        parts = parts[:-1]
    if len(parts) >= 2:
        return parts[0], ":".join(parts[1:])
    return (parts[0] if parts else "", "")


# ------------------------------------------------------------------ geometry
def _storeys(reader: step.Reader):
    """IfcBuildingStorey ref -> (name, elevation in mm), and product ref -> storey ref."""
    storeys, contained = {}, {}
    for _id, kind, args in reader.iter_of_kinds({"IFCBUILDINGSTOREY", "IFCRELCONTAINEDINSPATIALSTRUCTURE",
                                                 "IFCRELAGGREGATES"}):
        if kind == "IFCBUILDINGSTOREY":
            name = args[2] if len(args) > 2 and isinstance(args[2], str) else ""
            elevation = args[9] if len(args) > 9 and isinstance(args[9], (int, float)) else 0.0
            storeys[("ref", _id)] = (name, round(float(elevation) * reader.to_mm, 1))
        elif kind == "IFCRELAGGREGATES":
            # A space is aggregated to its storey, not contained in it: `IfcSpace` is a spatial
            # element, so the export writes IfcRelAggregates where an element would get
            # IfcRelContainedInSpatialStructure. Reading only the containment left every space
            # on "(none)" while the element table named its level.
            target = args[4] if len(args) > 4 else None
            if not reader.is_ref(target) or reader.kind(target) != "IFCBUILDINGSTOREY":
                continue
            for product in (args[5] if len(args) > 5 and isinstance(args[5], list) else []):
                if reader.is_ref(product):
                    contained[product[1]] = target
        elif kind == "IFCRELCONTAINEDINSPATIALSTRUCTURE":
            target = args[5] if len(args) > 5 else None
            for product in (args[4] if len(args) > 4 and isinstance(args[4], list) else []):
                if reader.is_ref(product) and reader.is_ref(target):
                    contained[product[1]] = target
    return storeys, contained


#: IFC types that hold other elements rather than carrying a shape of their own.
CONTAINERS = ("IFCPROJECT", "IFCSITE", "IFCBUILDING", "IFCBUILDINGSTOREY")


def _parts(reader: step.Reader) -> dict:
    """product ref -> the refs it aggregates (IfcRelAggregates RelatedObjects).

    A curtain wall in Revit is an assembly: its body is its mullions and its panels, and the
    exporter writes those as elements of their own. The wall's own
    `IfcProductDefinitionShape` is `$` - not because the export did not know, but because
    the geometry is in its parts. This is the relation that says so.
    """
    parts = {}
    for _id, kind, args in reader.iter_of_kinds({"IFCRELAGGREGATES"}):
        if len(args) < 6 or not reader.is_ref(args[4]) or not isinstance(args[5], list):
            continue
        children = [child[1] for child in args[5] if reader.is_ref(child)]
        if children:
            parts[args[4][1]] = children
    return parts


def _openings(reader: step.Reader):
    """(filling ref -> opening ref, opening ref -> host ref): the IFC's own host chain.

    A door does not name its wall. The export says it in two relations: the opening voids the
    wall (`IfcRelVoidsElement`) and the door fills the opening (`IfcRelFillsElement`). That
    chain is the independent reference the element table's `host_revit_element_id` is checked
    against, rather than believed.
    """
    fills, voids = {}, {}
    for _id, _kind, args in reader.iter_of_kinds({"IFCRELFILLSELEMENT"}):
        if len(args) > 5 and reader.is_ref(args[4]) and reader.is_ref(args[5]):
            fills[args[5][1]] = args[4][1]
    for _id, _kind, args in reader.iter_of_kinds({"IFCRELVOIDSELEMENT"}):
        if len(args) > 5 and reader.is_ref(args[4]) and reader.is_ref(args[5]):
            voids[args[5][1]] = args[4][1]
    return fills, voids


def _element_tag(reader: step.Reader, ref_id: int) -> str:
    """The Revit element id an IFC product carries in its Tag, or ''."""
    args = reader.args(("ref", ref_id)) or []
    tag = args[7] if len(args) > 7 and isinstance(args[7], str) else ""
    return tag if tag.isdigit() else ""


def _body_items(reader: step.Reader, product_args):
    """The product's Body representation items, in order."""
    if len(product_args) < 7 or not reader.is_ref(product_args[6]):
        return []
    shape = reader.args(product_args[6])
    representations = shape[2] if len(shape) > 2 and isinstance(shape[2], list) else []
    items = []
    for representation in representations:
        if not reader.is_ref(representation):
            continue
        args = reader.args(representation)
        identifier = str(args[1]).strip("'") if len(args) > 1 else ""
        if identifier not in ("Body", "Facetation"):
            continue
        for item in (args[3] if len(args) > 3 and isinstance(args[3], list) else []):
            items.append(item)
    return items


def _element_geometry(reader: step.Reader, product_args):
    """-> (geometry dict | None, why it is None)."""
    meshes, failures = [], []
    for item in _body_items(reader, product_args):
        mesh, why = reader.item(item)
        if mesh:
            meshes.append(mesh)
        else:
            failures.append(why or "unreadable item")
    if not meshes:
        return None, (failures[0] if failures else "the export wrote no body for this element")
    placement = reader.placement(product_args[5]) if len(product_args) > 5 else step.IDENTITY
    vertices, triangles, kinds = [], 0, []
    for mesh in meshes:
        base = len(vertices)
        vertices.extend(step.apply(placement, v) for v in mesh["vertices"])
        triangles += len(mesh["triangles"])
        kinds.append(mesh["kind"])
    if not vertices:
        return None, "a body with no points"
    lo, hi = step.mesh_bounds(vertices)
    plan = [(v[0] * reader.to_mm, v[1] * reader.to_mm) for v in vertices]
    hull = step.convex_hull(plan)
    center, u, length, v, thickness = step.oriented_plan_box(plan)
    source = "mesh" if "mesh" in kinds else ("brep" if "brep" in kinds else "extrusion")
    return {
        "source": source,
        "method": meshes[0]["method"] if len(meshes) == 1 else f"{len(meshes)} bodies",
        "triangles": triangles,
        "bbox": [round(lo[0] * reader.to_mm, 1), round(lo[1] * reader.to_mm, 1), round(lo[2] * reader.to_mm, 1),
                 round(hi[0] * reader.to_mm, 1), round(hi[1] * reader.to_mm, 1), round(hi[2] * reader.to_mm, 1)],
        "footprint": [[round(p[0], 1), round(p[1], 1)] for p in hull],
        "plan_box": {"center": [round(center[0], 1), round(center[1], 1)],
                     "axis": [round(u[0], 6), round(u[1], 6)],
                     "length": round(length, 1), "thickness": round(thickness, 1)},
    }, None


def _box_geometry(row: dict):
    """The schedule's own box: centre in plan, bottom in z, and the three extents.

    This is the fallback, and it is labelled as one. It is the element's bounding
    box, not its shape: a plan that draws it is drawing a box where the building
    has a wall.
    """
    x, y, z = _float(row.get("x_ft")), _float(row.get("y_ft")), _float(row.get("z_ft"))
    w, d, h = _float(row.get("width_ft")), _float(row.get("depth_ft")), _float(row.get("height_ft"))
    if None in (x, y, z) or w is None or d is None or h is None:
        return None, "the element carries neither a body nor a box"
    x, y, z, w, d, h = (v * 304.8 for v in (x, y, z, w, d, h))
    x0, x1, y0, y1 = x - w / 2, x + w / 2, y - d / 2, y + d / 2
    return {
        "source": "box", "method": "the element's bounding box, not its shape", "triangles": 0,
        "bbox": [round(x0, 1), round(y0, 1), round(z, 1), round(x1, 1), round(y1, 1), round(z + h, 1)],
        "footprint": [[round(x0, 1), round(y0, 1)], [round(x1, 1), round(y0, 1)],
                      [round(x1, 1), round(y1, 1)], [round(x0, 1), round(y1, 1)]],
        "plan_box": {"center": [round(x, 1), round(y, 1)], "axis": [1.0, 0.0],
                     "length": round(max(w, d), 1), "thickness": round(min(w, d), 1)},
        "rotation_deg": _float(row.get("rotation_deg")) or 0.0,
    }, None


# ------------------------------------------------------------------ the read
def read(path: Path, phase=None, stage: str = "all") -> dict:
    started = time.time()
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    # The reader is a compiled wheel that ships inside this package (`_vendor/wheels`): a
    # machine with no network has no other way to get it. Where it came from is recorded,
    # because "the bundled wheel" and "whatever was installed here" are different readers.
    try:
        rvt, origin = load_rvt()
    except (RvtWheelMissing, RvtWheelCorrupt) as exc:
        return {"exit_code": EXIT_MISSING, "file": path.name, "sha256": digest,
                "reason": f"the .rvt reader is not usable in this build: {exc}"}

    warnings.simplefilter("ignore")
    record = {"exit_code": EXIT_READ, "file": path.name, "sha256": digest,
              "reader": {"name": "rvt", "version": getattr(rvt, "__version__", ""),
                         "licence": "Apache-2.0", "project": "https://github.com/DrunkOnJava/rvt-rs",
                         "source": origin.get("source"), "wheel": origin.get("filename"),
                         "wheel_sha256": origin.get("sha256"),
                         "unpacked_to": origin.get("unpacked_to")}}
    timings, peaks = {}, {}
    try:
        opened = time.time()
        handle = rvt.RevitFile(str(path))
        timings["open"] = round(time.time() - opened, 2)
    except Exception as exc:
        return {**record, "exit_code": EXIT_REFUSED,
                "reason": f"not a readable Revit file: {type(exc).__name__}: {exc}"}

    manifest = {"reader": record["reader"], "file": path.name, "sha256": digest,
                "bytes": path.stat().st_size}
    try:
        manifest["version"] = handle.version
        manifest["build"] = handle.build
        manifest["guid"] = handle.guid
        manifest["original_path"] = handle.original_path
        streams = handle.stream_names()
        manifest["streams"] = {"count": len(streams), "names": streams,
                               "unread": handle.unread_streams(),
                               "missing_required": handle.missing_required_streams()}
        header = handle.elem_table_header()
        declared = handle.declared_element_ids()
        manifest["element_table"] = {"declared_elements": header.get("element_count"),
                                     "records": header.get("record_count"),
                                     "declared_ids": len(declared),
                                     "note": ("declared_elements is the element-table header's own count, "
                                              "records is the number of rows in the table; they are not the "
                                              "same quantity and neither is the other's denominator")}
        decoded_at = time.time()
        diagnostics = handle.export_diagnostics(phase=phase)
        manifest["diagnostics"] = diagnostics
        timings["decode_and_diagnostics"] = round(time.time() - decoded_at, 2)
        peaks["decode"] = _peak_mb()
        scheduled = time.time()
        schedule = list(csv.DictReader(io.StringIO(handle.schedule_csv(kind="elements", phase=phase))))
        timings["schedule"] = round(time.time() - scheduled, 2)
        if stage == "metadata":
            record.update({"exit_code": EXIT_READ, "version": manifest.get("version"),
                           "build": manifest.get("build"), "elements": [], "schedule": schedule,
                           "manifest": manifest, "levels": []})
            timings["total"] = round(time.time() - started, 2)
            manifest["timings"] = timings
            return record
        # The parameters each element carries, as the reader decoded them: the names come from
        # the file and from Autodesk's published enumeration, never from a guess.
        parameters_at = time.time()
        decoded_elements = handle.decoded_elements()
        timings["decoded_elements"] = round(time.time() - parameters_at, 2)
        exported = time.time()
        ifc_text = handle.write_ifc(phase=phase)
        timings["ifc_export"] = round(time.time() - exported, 2)
        peaks["export"] = _peak_mb()
    except Exception as exc:
        return {**record, "exit_code": EXIT_FAILED, "manifest": manifest,
                "reason": f"the Revit file opened but could not be decoded: {type(exc).__name__}: {exc}"}

    parsed = time.time()
    # The export goes to disk and the string is dropped: parsing from the file keeps
    # one copy of the text in memory instead of two, which is what a 150 MB export
    # costs a process that is already holding the reader's own decode. The file stays
    # on disk for as long as the reader lives, because a bounded reader reads it back
    # one entity at a time; it is removed when this process exits.
    import atexit
    import shutil
    import tempfile
    tmp_dir = tempfile.mkdtemp(prefix="continuum-ifc-")
    atexit.register(shutil.rmtree, tmp_dir, True)
    ifc_path = Path(tmp_dir) / "export.ifc"
    ifc_path.write_text(ifc_text, encoding="utf-8")
    del ifc_text
    reader = step.Reader(keep=GEOMETRY_ENTITIES, path=ifc_path, bounded=True)
    ifc_bytes = ifc_path.stat().st_size
    # The export's own digest: a coverage number is a statement about specific bytes, and the
    # IFC is a derived file that a different reader version would write differently.
    ifc_raw = ifc_path.read_bytes()
    ifc_sha = hashlib.sha256(ifc_raw).hexdigest()
    # The header carries the export's own timestamp, so the whole-file digest changes between
    # runs of the same file. The body - everything from DATA to the end - is the part that
    # depends only on the model, so it is the one a later run can be compared against.
    body = ifc_raw.split(b"DATA;", 1)[-1]
    ifc_sha_body = hashlib.sha256(body).hexdigest()
    timings["ifc_geometry_parse"] = round(time.time() - parsed, 2)
    peaks["parse"] = _peak_mb()
    storeys, contained = _storeys(reader)
    manifest["ifc"] = {"bytes": ifc_bytes, "sha256": ifc_sha, "sha256_body": ifc_sha_body,
                       "digest_note": ("the export is not byte-identical between runs - its GUIDs are "
                                       "regenerated on every export, so both digests change while the "
                                       "counts do not. They name the bytes read in this run; the .rvt's "
                                       "sha256 is the reproducible key"),
                       "entities": reader.entity_count,
                       "length_unit": reader.units, "mm_per_unit": reader.to_mm,
                       "storeys": [{"name": n, "elevation": e} for n, e in storeys.values()]}

    # One pass over the IFC: every product of a type we map, with its shape. The reader is
    # bounded, so this is where the file's memory is spent - one element at a time - and
    # the bound is checked as it goes instead of being discovered by the operating system.
    shapes, geometry_failures, ifc_names, in_parts = {}, {}, {}, {}
    ifc_doors_seen = ifc_windows_seen = 0
    parts_of = _parts(reader)
    fills, voids = _openings(reader)
    product_kinds = set(PRODUCTS)
    products = 0
    bound = None
    baseline = peaks.get("export")
    rss_start = _rss_mb()
    rss_peak = rss_start
    for ref_id, kind, args in reader.iter_of_kinds(product_kinds):
        products += 1
        if kind == "IFCDOOR":
            ifc_doors_seen += 1
        elif kind == "IFCWINDOW":
            ifc_windows_seen += 1
        tag = args[7] if len(args) > 7 and isinstance(args[7], str) else ""
        key = tag if tag.isdigit() else f"ifc:{ref_id}"
        ifc_names[key] = {"ref": ref_id,
                          "ifc_type": kind, "name": args[2] if len(args) > 2 and isinstance(args[2], str) else "",
                          "storey": storeys.get(contained.get(ref_id), (None, None))[0],
                          "storey_elevation": storeys.get(contained.get(ref_id), (None, None))[1]}
        geometry, why = _element_geometry(reader, args)
        if geometry:
            shapes[key] = geometry
        elif ref_id in parts_of:
            # No shape of its own, and it has parts: that is a host, not a gap. The parts are
            # counted by name so the manifest says what the geometry is, not that it is absent.
            children = [reader.kind(("ref", child)) for child in parts_of[ref_id]]
            counted = {}
            for child_kind in children:
                counted[child_kind] = counted.get(child_kind, 0) + 1
            in_parts[key] = {
                "no_shape_because": "container" if kind in CONTAINERS else "assembly",
                "parts": len(children),
                "parts_by_ifc_type": dict(sorted(counted.items(), key=lambda kv: -kv[1])),
                "why": ("the export wrote no IfcProductDefinitionShape for this element; its geometry is "
                        "in the parts it aggregates, which are exported and read as elements of their own"),
            }
        else:
            geometry_failures[why] = geometry_failures.get(why, 0) + 1
        reader.reset_element_caches()
        if products % 64 == 0 and rss_start is not None:
            current = _rss_mb()
            if current is not None:
                rss_peak = current if rss_peak is None else max(rss_peak, current)
                increment = round(rss_peak - rss_start, 1)
                # The parse's own working set, not the process's high-water mark: a high-water
                # mark cannot show growth that stays under the export's own peak, which is how a
                # 600 MB parse could hide behind a 672 MB export.
                if increment > MEMORY_BOUND_MB:
                    bound = {"name": "memory_bound_reached", "stage": "geometry_parse",
                             "cap_mb": MEMORY_BOUND_MB,
                             "measured_as": ("resident memory during the parse above where the parse "
                                             "started, checked every 64 elements"),
                             "what_it_bounds": ("the geometry parse's own memory above the export rvt "
                                                "already holds; the export is rvt's and cannot be reduced "
                                                "from here"),
                             "rss_at_parse_start_mb": rss_start, "peak_mb": rss_peak,
                             "increment_mb": increment, "export_peak_mb": baseline,
                             "elements_parsed": products,
                             "elements_in_index": reader.count_of_kinds(product_kinds),
                             "counted_what": ("IFC product entities of the types this build maps, not the "
                                              "reader's exported element count; the two answer different "
                                              "questions and are never quoted as one"),
                             "where_the_number_lives": "MEMORY_BOUND_MB in rvt_worker.py, and RVT-MEMORY.md"}
                    break

    if bound is not None:
        timings["total"] = round(time.time() - started, 2)
        manifest["memory"] = {**_memory_report({**peaks, "parse": _peak_mb()}), "bound": bound}
        manifest["timings"] = timings
        record.update({"exit_code": EXIT_PARTIAL, "state": "memory_bound_reached",
                       "version": manifest.get("version"), "build": manifest.get("build"),
                       "elements": [], "levels": [], "manifest": manifest,
                       "reason": (f"memory_bound_reached: the geometry parse stopped at its "
                                  f"{MEMORY_BOUND_MB} MB bound after {bound['elements_parsed']} of "
                                  f"{bound['elements_in_index']} elements (peak {bound['peak_mb']} MB on "
                                  f"an export baseline of {baseline} MB). The part that fit is not the "
                                  f"building, so nothing is drawn.")})
        reader.close()
        return record

    levels = {}
    for name, elevation in storeys.values():
        if name:
            levels[name] = elevation
    if stage == "geometry":
        timings["total"] = round(time.time() - started, 2)
        entities = reader.entity_count
        reader.close()
        return {"exit_code": EXIT_READ, "file": path.name, "sha256": digest, "shapes": shapes,
                "ifc_names": ifc_names, "levels": [{"name": n, "elevation": e} for n, e in levels.items()],
                "geometry_failures": geometry_failures,
                "ifc": {"bytes": ifc_bytes,
                        "entities": entities, "length_unit": reader.units,
                        "mm_per_unit": reader.to_mm},
                "timings": timings}

    elements, by_category, with_real, with_box, without, solids = [], {}, 0, 0, 0, 0
    space_rows = 0
    with_parts, parts_by_type = 0, {}
    doors = windows = 0
    walls_without_axis = 0
    with_host = without_host = host_agrees = host_disagrees = 0
    spaces, spaces_with_body = 0, 0
    by_discipline = {}
    seen = set()
    for row in schedule:
        element_id = str(row.get("revit_element_id") or "").strip()
        if not element_id:
            continue
        discipline = DISCIPLINE.get((row.get("ifc_type") or "").upper())
        seen.add(element_id)
        ifc = ifc_names.get(element_id, {})
        if (row.get("ifc_type") or "").upper() == "IFCSPACE":
            # A space is represented by the IFC product, which carries its body; the element
            # table's row for the same room has no key that joins the two (name 0 of 163,
            # centre 114 of 163, bounding-box overlap 114 of 163, ambiguous). Counting both
            # would report every room twice, so the row is counted here and the room itself
            # comes from the IFC below.
            space_rows += 1
            continue
        ifc_type = (row.get("ifc_type") or ifc.get("ifc_type") or "").upper()
        category = CATEGORY.get(ifc_type, "other")
        if ifc_type == "IFCSLAB" and (row.get("predefined_type") or "").upper() == "BASESLAB":
            category = "foundation"  # a Revit slab whose own type says it is the base slab
        family, type_name = _family_and_type(row.get("name") or ifc.get("name") or "")
        level = (row.get("level") or "").strip() or (ifc.get("storey") or "")
        elevation = levels.get(level)
        if elevation is None:
            elevation = _float(row.get("level_elevation_ft"))
            elevation = _mm(elevation, 304.8) if elevation is not None else None
        geometry = shapes.get(element_id)
        cause = None
        if geometry is None:
            geometry, why = _box_geometry(row)
            if geometry is None:
                cause = in_parts.get(element_id)
                if cause is None:
                    geometry_failures[why] = geometry_failures.get(why, 0) + 1
        host = (row.get("host_revit_element_id") or "").strip() or None
        opening_id = ifc_host = None
        if ifc_type in ("IFCDOOR", "IFCWINDOW"):
            ref = ifc.get("ref")
            opening_ref = fills.get(ref) if ref else None
            if opening_ref is not None:
                opening_id = _element_tag(reader, opening_ref) or f"ifc:{opening_ref}"
                wall_ref = voids.get(opening_ref)
                if wall_ref is not None:
                    ifc_host = _element_tag(reader, wall_ref) or f"ifc:{wall_ref}"
        elements.append({
            "id": element_id, "ifc_type": ifc_type, "category": category,
            "category_reason": ("the exporter writes this family as IFCBUILDINGELEMENTPROXY, a generic "
                                "proxy; mapping a family to a category is a contract decision"
                                if category == "other" else None),
            "discipline": discipline,
            "discipline_source": "ifc_type" if discipline else "unknown_from_type",
            "class_name": (row.get("class_name") or ""), "name": row.get("name") or ifc.get("name") or "",
            "family": family, "type_name": type_name, "level": level, "level_elevation": elevation,
            "material": (row.get("material") or "").strip() or None,
            "host": host,
            "host_source": ("element_table" if host else ("ifc_fills" if ifc_host else None)),
            "ifc_host": ifc_host,
            "opening": opening_id,
            "geometry": geometry,
            **({"no_shape_because": cause["no_shape_because"], "parts": cause["parts"],
                "parts_by_ifc_type": cause["parts_by_ifc_type"]} if cause else {}),
        })
        by_category[category] = by_category.get(category, 0) + 1
        by_discipline[discipline] = by_discipline.get(discipline, 0) + 1
        if category == "wall" and geometry and not geometry.get("plan_box"):
            # A wall that carries geometry but no plan axis. A host (a curtain wall whose parts
            # carry the geometry) is not one of these: it has no geometry of its own to measure.
            walls_without_axis += 1
        if category in ("door", "window"):
            doors += 1 if category == "door" else 0
            windows += 1 if category == "window" else 0
            if host or ifc_host:
                with_host += 1
                if host and ifc_host:
                    if host == ifc_host:
                        host_agrees += 1
                    else:
                        host_disagrees += 1
            else:
                without_host += 1
        if category == "space":
            spaces += 1
            spaces_with_body += 1 if geometry and geometry["source"] in REAL_GEOMETRY else 0
            continue
        if cause:
            with_parts += 1          # a host: its geometry is in its parts, so it is not a gap
            for child_kind, count in cause["parts_by_ifc_type"].items():
                parts_by_type[child_kind] = parts_by_type.get(child_kind, 0) + count
            continue
        solids += 1
        if geometry and geometry["source"] in REAL_GEOMETRY:
            with_real += 1
        elif geometry:
            with_box += 1
        else:
            without += 1

    # An element the IFC carries but the schedule does not is still an element.
    for key, shape in shapes.items():
        if key in seen:
            continue
        info = ifc_names.get(key, {})
        family, type_name = _family_and_type(info.get("name"))
        category = CATEGORY.get(info.get("ifc_type", ""), "other")
        elements.append({"id": key, "ifc_type": info.get("ifc_type", ""), "category": category,
                         "discipline": DISCIPLINE.get(info.get("ifc_type", "")),
                         "discipline_source": ("ifc_type" if info.get("ifc_type", "") in DISCIPLINE
                                               else "unknown_from_type"),
                         "class_name": "", "name": info.get("name", ""), "family": family,
                         "type_name": type_name, "level": info.get("storey") or "",
                         "level_elevation": info.get("storey_elevation"), "material": None,
                         "host": None, "geometry": shape})
        by_category[category] = by_category.get(category, 0) + 1
        if category == "space":
            spaces += 1
            spaces_with_body += 1
            continue
        solids += 1
        with_real += 1

    # What this counter can see is one cause: the door or window names no host at all, in the
    # export or in the element table. A host that carries no plan box is a second cause, and it
    # is only visible to the model, which holds the wall list; it is counted there, with its own
    # reason, and the two are added up under `doors_and_windows_without_a_usable_host`. Naming
    # this one "without a usable host" would have been a claim wider than its count.
    # Every parameter row, named where it can be named, attached where it carries its own unit.
    parameter_map, parameter_coverage = _parameters(decoded_elements)
    for element in elements:
        found = parameter_map.get(str(element.get("id")))
        if found:
            element["parameters"] = found

    no_host_named = 0
    for element in elements:
        if element.get("category") not in ("door", "window"):
            continue
        if not (element.get("host") or element.get("ifc_host")):
            no_host_named += 1
    unsupported, covered = _covered_features(
        diagnostics.get("unsupported_features") or [],
        walls_without_a_plan_axis=walls_without_axis,
        doors_and_windows_with_no_host_named=no_host_named,
        parameters_built_in_rows_without_a_name=parameter_coverage["rows_built_in_without_a_name"],
        parameters_built_in_rows_without_a_name_text=(
            f"{parameter_coverage['rows_built_in_without_a_name']} built-in parameter rows on "
            f"{len(parameter_coverage['built_in_ids_not_in_the_table'])} id(s) Autodesk does not "
            f"publish, each listed in coverage.parameters.built_in_ids_not_in_the_table with its "
            f"rows, its classes and the rows whose value the same element carries under a named "
            f"parameter"))
    decoded = diagnostics.get("decoded", {}) if isinstance(diagnostics, dict) else {}
    exported = diagnostics.get("exported", {}) if isinstance(diagnostics, dict) else {}
    coverage = diagnostics.get("source_coverage", {}) if isinstance(diagnostics, dict) else {}
    class_counts = decoded.get("production_class_counts") or {}
    # Classes the file's element table names and the walker did not decode: what could
    # not be reached, named rather than counted away.
    reached = set(class_counts) | {info["ifc_type"] for info in ifc_names.values()}
    ifc_elements = exported.get("building_elements") or 0
    read_elements = decoded.get("production_walker_elements") or 0
    manifest["counted"] = {
        "what": ("building elements: one record per Revit ElementId that appears as an IFC product "
                 "in the export"),
        "includes": sorted(CATEGORY.values()),
        "excludes": ["element types", "views", "sheets", "levels", "grids", "dimensions",
                     "annotations and tags", "materials", "sketches", "model lines",
                     "reference planes", "fill patterns"],
        "why": ("a Revit API add-in counts every non-type element in the document "
                "(FilteredElementCollector.WhereElementIsNotElementType), which includes the "
                "excluded list; the two numbers answer different questions and are not "
                "measurements of the same thing"),
    }
    manifest["coverage"] = {
        "elements_read": read_elements,
        "elements_in_ifc": ifc_elements,
        "elements_decoded": read_elements,
        # Two pairs, two names. They answer different questions and are never divided into
        # each other: the first says "was the building drawn", the second says "was the file
        # read". `declared_elements` above is the element-table header's own number and is not
        # the row count - on these files it is 1,157 beside 68,498 rows - so it is not used as
        # a denominator anywhere.
        "building_elements_decoded": read_elements,
        "building_elements_total": ifc_elements,
        "building_elements_drawn": with_real,
        "building_elements_solid": solids,
        "table_rows_decoded": read_elements,
        "table_rows_total": (manifest.get("element_table") or {}).get("records"),
        "table_rows_note": ("table_rows_decoded is the rows that became a building element record; "
                            "most of an element table is not building geometry - parameters, parts, "
                            "types and views are rows too - so a small share here is the file being "
                            "what it is, not the reader failing"),
        "building_elements_exported": ifc_elements,
        "elements_with_real_geometry": with_real,
        "elements_with_bounding_box_only": with_box,
        "elements_without_geometry": without,
        "elements_with_geometry_in_their_parts": with_parts,
        "parts_by_ifc_type": dict(sorted(parts_by_type.items(), key=lambda kv: -kv[1])),
        "parts_note": ("an element here has no IfcProductDefinitionShape of its own and aggregates parts "
                       "that do; it is not counted as an element without geometry, because the geometry "
                       "is in the model under its parts"),
        "elements_solid": solids,
        "spaces": spaces,
        "spaces_with_body": spaces_with_body,
        "space_rows_in_element_table": space_rows,
        "space_rows_note": ("the spaces above come from the IFC products, which carry the bodies; the "
                            "element table's rows for the same rooms have no key that joins the two "
                            "(name 0 of 163, plan centre 114 of 163, bounding-box overlap 114 of 163 and "
                            "many-to-one), so they are counted here and not added as elements"),
        "openings": {
            "doors_and_windows_with_no_host_named": no_host_named,
            # Filled by the model, which is the only side that knows a host wall with no plan
            # box; the reader cannot see that cause, so it does not report the total.
            "doors_and_windows_without_a_usable_host": None,
            "doors": doors, "windows": windows,
            "with_a_host": with_host, "without_a_host": without_host,
            "host_sources_agree": host_agrees, "host_sources_disagree": host_disagrees,
            "ifc_rel_voids": len(voids), "ifc_rel_fills": len(fills),
            "openings_without_a_filling": max(0, len(voids) - len(fills)),
            "ifc_door_products": ifc_doors_seen, "ifc_window_products": ifc_windows_seen,
            # A zero is a claim: it says the file has none, not that none were found. Both
            # sides are counted, so the zero can be read against what it was counted from.
            "doors_zero_because": (None if doors else
                                   f"the export contains {ifc_doors_seen} IfcDoor products and the "
                                   f"element table names none"),
            "windows_zero_because": (None if windows else
                                     f"the export contains {ifc_windows_seen} IfcWindow products and no "
                                     f"element in the table is named as one"),
            "note": ("a door does not name its wall: the export says it through IfcRelVoidsElement "
                     "(the opening voids the wall) and IfcRelFillsElement (the door fills the opening). "
                     "The element table's own host_revit_element_id is compared against that chain, and "
                     "an element with neither is counted as without a host rather than guessed from its "
                     "family name. In these files the IfcOpeningElement carries the same Tag as the door "
                     "it serves (107 of 107 on rmbasic2026), so `opening` repeats the door's element id: "
                     "what the chain adds is the wall, not the opening's identity"),
        },
        "by_discipline": {str(k): v for k, v in sorted(by_discipline.items(),
                                                       key=lambda kv: (kv[0] is None, kv[0] or ""))},
        "discipline_note": ("discipline is derived from the IFC type, not read from the drawing; an IFC "
                            "type that does not determine a discipline (a wall, a slab) is left out and "
                            "counted under unknown, because calling it architectural by default would be "
                            "wrong with a plausible label"),
        "ifc_solids": ifc_elements - int((exported.get("by_ifc_type") or {}).get("IFCSPACE") or 0),
        "ifc_spaces": int((exported.get("by_ifc_type") or {}).get("IFCSPACE") or 0),
        # Two shares, each named for the denominator it uses. The old single name said "of ifc"
        # while dividing by the IFC's solids - the spaces taken out - which reads as a smaller
        # number than it is and leaves the spaces out of the sentence entirely.
        "geometry_share_of_ifc_solids": round(with_real / max(1, ifc_elements - int(
            (exported.get("by_ifc_type") or {}).get("IFCSPACE") or 0)), 6) if ifc_elements else None,
        "geometry_share_of_ifc_all": round(with_real / ifc_elements, 6) if ifc_elements else None,
        "geometry_share_of_read": round(with_real / read_elements, 6) if read_elements else None,
        "geometry_fraction": round(with_real / solids, 6) if solids else 0.0,
        "geometry_fraction_reported": coverage.get("geometry_element_fraction"),
        "by_category": dict(sorted(by_category.items())),
        "by_ifc_type": exported.get("by_ifc_type") or {},
        "decoded_class_counts": class_counts,
        "geometry_failures": dict(sorted(geometry_failures.items(), key=lambda kv: -kv[1])),
        "parameters": parameter_coverage,
        "unsupported_features": unsupported, "covered_features": covered,
        "skipped": diagnostics.get("skipped") or [],
        "warnings": diagnostics.get("warnings") or [],
        "confidence": diagnostics.get("confidence") or {},
        "reached_classes": sorted(reached),
        "note": ("geometry_share_of_ifc_solids is elements with a decoded body over the IFC's solid "
                 "elements (elements_in_ifc minus ifc_spaces, which are volumes and counted under spaces); "
                 "geometry_share_of_ifc_all is the same count over every element that reached the IFC, "
                 "spaces included; geometry_share_of_read is the same count over the elements the reader "
                 "decoded. Three different denominators, and none of them is quoted alone. "
                 "geometry_fraction is elements with a decoded body divided by every solid element "
                 "recorded (a room is a volume, not a solid, and is counted under spaces); "
                 "a box is not counted as geometry. geometry_fraction_reported is "
                 "the reader's own figure, kept beside ours so the two can be compared."),
    }
    manifest["levels"] = {
        "count": len(levels),
        "names": [name for name, _ in sorted(levels.items(), key=lambda kv: kv[1])],
        "source": ("the IFC storeys the export wrote" if levels and storeys else
                   ("the elements' own level elevations" if levels else
                    "none read: one level at 0 is assumed, and the drawing says so")),
    }
    timings["total"] = round(time.time() - started, 2)
    manifest["timings"] = timings
    final = _rss_mb()
    if final is not None and (rss_peak is None or final > rss_peak):
        rss_peak = final
    manifest["memory"] = {**_memory_report(peaks),
                          "parse_own_working_set": {
                              "rss_at_parse_start_mb": rss_start, "rss_peak_mb": rss_peak,
                              "increment_mb": (round(rss_peak - rss_start, 1)
                                               if rss_start is not None and rss_peak is not None else None),
                              "note": ("the parse's own memory, measured as resident memory now rather than "
                                       "the process high-water mark: on a read whose export already peaked at "
                                       "672 MB the high-water mark cannot show what the parse adds"),
                          }}
    record.update({"exit_code": EXIT_READ if with_real else EXIT_PARTIAL,
                   "version": manifest.get("version"), "build": manifest.get("build"),
                   "elements": elements, "manifest": manifest,
                   "levels": [{"name": n, "elevation": e} for n, e in sorted(levels.items(), key=lambda kv: kv[1])]})
    if not with_real:
        record["reason"] = ("the file's elements were decoded but no element carried geometry that "
                            "could be drawn; every element is its bounding box")
    return record


def merge(meta: dict, geom: dict) -> dict:
    """A metadata record + a geometry record -> one record, the same shape `read` gives.

    Used only when one process could not hold both: a 31 MB MEP project's export is
    150 MB of text and the reader's own decode is most of a process's memory.
    """
    record = dict(meta)
    if geom.get("state") == "memory_bound_reached":
        # The geometry stage stopped at its own bound, so there is no geometry to merge and
        # no verdict to give: the record carries the state and the reason, and nothing else.
        manifest = dict(record.get("manifest") or {})
        manifest["memory"] = (geom.get("manifest") or {}).get("memory")
        manifest["stages"] = ("two processes: the single-process read was killed, and the geometry "
                              "process then reached its own memory bound")
        record.update({"exit_code": EXIT_PARTIAL, "state": "memory_bound_reached",
                       "reason": geom.get("reason"), "elements": [], "manifest": manifest})
        return record
    shapes = geom.get("shapes") or {}
    names = geom.get("ifc_names") or {}
    levels = {level["name"]: level["elevation"] for level in (geom.get("levels") or [])}
    elements = record.get("elements") or []
    for element in elements:
        if element["id"] in shapes:
            element["geometry"] = shapes[element["id"]]
        if not element.get("level") and names.get(element["id"], {}).get("storey"):
            element["level"] = names[element["id"]]["storey"]
            element["level_elevation"] = names[element["id"]].get("storey_elevation")
    known = {element["id"] for element in elements}
    for key, shape in shapes.items():
        if key in known:
            continue
        info = names.get(key, {})
        family, type_name = _family_and_type(info.get("name"))
        elements.append({"id": key, "ifc_type": info.get("ifc_type", ""),
                         "category": CATEGORY.get(info.get("ifc_type", ""), "other"),
                         "class_name": "", "name": info.get("name", ""), "family": family,
                         "type_name": type_name, "level": info.get("storey") or "",
                         "level_elevation": info.get("storey_elevation"), "material": None,
                         "host": None, "geometry": shape})
    record["elements"] = elements

    by_category, with_real, with_box, without, solids = {}, 0, 0, 0, 0
    spaces = spaces_with_body = with_parts = 0
    parts_by_type = {}
    for element in elements:
        category = element.get("category") or "other"
        by_category[category] = by_category.get(category, 0) + 1
        source = (element.get("geometry") or {}).get("source")
        if category == "space":
            spaces += 1
            spaces_with_body += 1 if source in REAL_GEOMETRY else 0
            continue
        if element.get("no_shape_because"):
            with_parts += 1
            for child_kind, count in (element.get("parts_by_ifc_type") or {}).items():
                parts_by_type[child_kind] = parts_by_type.get(child_kind, 0) + count
            continue
        solids += 1
        if source in REAL_GEOMETRY:
            with_real += 1
        elif source:
            with_box += 1
        else:
            without += 1

    manifest = dict(record.get("manifest") or {})
    coverage = dict(manifest.get("coverage") or {})
    ifc_elements = coverage.get("elements_in_ifc") or 0
    ifc_spaces = int((coverage.get("by_ifc_type") or {}).get("IFCSPACE") or 0)
    read_elements = coverage.get("elements_read") or 0
    failures = dict(coverage.get("geometry_failures") or {})
    for why, count in (geom.get("geometry_failures") or {}).items():
        failures[why] = failures.get(why, 0) + count
    coverage.update({
        "elements_with_real_geometry": with_real,
        "elements_with_bounding_box_only": with_box,
        "elements_without_geometry": without,
        "elements_with_geometry_in_their_parts": with_parts,
        "parts_by_ifc_type": dict(sorted(parts_by_type.items(), key=lambda kv: -kv[1])),
        "elements_solid": solids, "spaces": spaces, "spaces_with_body": spaces_with_body,
        "by_category": dict(sorted(by_category.items())),
        "geometry_failures": dict(sorted(failures.items(), key=lambda kv: -kv[1])),
        "ifc_solids": ifc_elements - ifc_spaces, "ifc_spaces": ifc_spaces,
        "geometry_share_of_ifc_solids": round(with_real / (ifc_elements - ifc_spaces), 6)
        if ifc_elements - ifc_spaces > 0 else None,
        "geometry_share_of_ifc_all": round(with_real / ifc_elements, 6) if ifc_elements else None,
        "geometry_share_of_read": round(with_real / read_elements, 6) if read_elements else None,
        "geometry_fraction": round(with_real / solids, 6) if solids else 0.0,
    })
    manifest["coverage"] = coverage
    manifest["ifc"] = geom.get("ifc")
    if levels:
        manifest["levels"] = {"count": len(levels), "names": sorted(levels, key=lambda n: levels[n]),
                              "source": "the IFC storeys the export wrote"}
        record["levels"] = [{"name": n, "elevation": e} for n, e in sorted(levels.items(), key=lambda kv: kv[1])]
    timings = dict(manifest.get("timings") or {})
    timings["total"] = round((timings.get("total") or 0) + ((geom.get("timings") or {}).get("total") or 0), 2)
    timings["stages"] = "two processes: the single-process read was killed"
    manifest["timings"] = timings
    record.update({"manifest": manifest, "exit_code": EXIT_READ if with_real else EXIT_PARTIAL,
                   "version": manifest.get("version"), "build": manifest.get("build")})
    record.pop("schedule", None)
    return record


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Read one .rvt/.rfa with rvt-rs into one JSON record.")
    parser.add_argument("--file", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--phase", default=None)
    parser.add_argument("--stage", default="all", choices=("all", "metadata", "geometry"))
    args = parser.parse_args(argv)
    path = Path(args.file)
    try:
        record = read(path, phase=args.phase, stage=args.stage)
    except Exception:
        record = {"exit_code": EXIT_FAILED, "file": path.name,
                  "reason": "the .rvt reader failed: " + traceback.format_exc(limit=3).strip().splitlines()[-1]}
    Path(args.out).write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
