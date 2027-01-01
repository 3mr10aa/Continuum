# SPDX-License-Identifier: GPL-3.0-or-later
"""IFC4 (ISO 10303-21 text) writer for the unified model, standard library only."""
from __future__ import annotations

import math
import uuid
from pathlib import Path

from . import geometry as g

B64 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"
NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://github.com/3mr10aa/Continuum/unified-bim")

CLASSES = {"wall": "IFCWALL", "column": "IFCCOLUMN", "beam": "IFCBEAM", "slab": "IFCSLAB",
           "door": "IFCDOOR", "window": "IFCWINDOW", "pipe": "IFCPIPESEGMENT", "duct": "IFCDUCTSEGMENT",
           "tray": "IFCCABLECARRIERSEGMENT", "space": "IFCSPACE", "stair": "IFCSTAIR",
           "foundation": "IFCFOOTING"}


def ifc_guid(key: str) -> str:
    """Stable 22-character IfcGloballyUniqueId for a model element id."""
    number = uuid.uuid5(NAMESPACE, key).int
    chars = []
    for _ in range(22):
        chars.append(B64[number & 63])
        number >>= 6
    return "".join(reversed(chars))


class Raw(str):
    """Already STEP-encoded."""


def _text(value: str) -> str:
    out = []
    for ch in value:
        code = ord(ch)
        if ch == "'":
            out.append("''")
        elif ch == "\\":
            out.append("\\\\")
        elif 32 <= code < 127:
            out.append(ch)
        elif code <= 0xFFFF:
            out.append(f"\\X2\\{code:04X}\\X0\\")
        else:
            out.append(f"\\X4\\{code:08X}\\X0\\")
    return "'" + "".join(out) + "'"


def _value(v) -> str:
    if v is None:
        return "$"
    if isinstance(v, Raw):
        return v
    if isinstance(v, bool):
        return ".T." if v else ".F."
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        s = f"{round(v, 4):.4f}".rstrip("0")
        return s
    if isinstance(v, str):
        return _text(v)
    return "(" + ",".join(_value(x) for x in v) + ")"


class _Writer:
    def __init__(self):
        self.lines = []

    def add(self, name, *args) -> Raw:
        number = len(self.lines) + 1
        self.lines.append(f"#{number}={name}({','.join(_value(a) for a in args)});")
        return Raw(f"#{number}")

    def point(self, *xyz):
        return self.add("IFCCARTESIANPOINT", [float(v) for v in xyz])

    def direction(self, *xyz):
        return self.add("IFCDIRECTION", [float(v) for v in xyz])

    def axis3(self, origin=(0, 0, 0), axis=None, ref=None):
        return self.add("IFCAXIS2PLACEMENT3D", self.point(*origin),
                        self.direction(*axis) if axis else None, self.direction(*ref) if ref else None)

    def placement(self, relative_to, origin=(0, 0, 0)):
        return self.add("IFCLOCALPLACEMENT", relative_to, self.axis3(origin))


def write_ifc(model: dict, path, timestamp: str = "2000-01-01T00:00:00") -> dict:
    w = _Writer()
    name = model["project"]["name"]
    units = [w.add("IFCSIUNIT", Raw("*"), Raw(f".{kind}."), Raw(f".{prefix}.") if prefix else None,
                   Raw(f".{unit}."))
             for kind, prefix, unit in (("LENGTHUNIT", "MILLI", "METRE"), ("AREAUNIT", None, "SQUARE_METRE"),
                                        ("VOLUMEUNIT", None, "CUBIC_METRE"),
                                        ("PLANEANGLEUNIT", None, "RADIAN"))]
    context = w.add("IFCGEOMETRICREPRESENTATIONCONTEXT", None, "Model", 3, 0.01, w.axis3(), None)
    project = w.add("IFCPROJECT", ifc_guid("project:" + name), None, name, None, None, None, None, [context],
                    w.add("IFCUNITASSIGNMENT", units))
    site_place = w.placement(None)
    site = w.add("IFCSITE", ifc_guid("site:" + name), None, "Site", None, None, site_place, None, None,
                 Raw(".ELEMENT."), None, None, None, None, None)
    building_place = w.placement(site_place)
    building = w.add("IFCBUILDING", ifc_guid("building:" + name), None, name, None, None, building_place,
                     None, None, Raw(".ELEMENT."), None, None, None)
    w.add("IFCRELAGGREGATES", ifc_guid("agg:site"), None, None, None, project, [site])
    w.add("IFCRELAGGREGATES", ifc_guid("agg:building"), None, None, None, site, [building])

    storeys = {}
    for level in model["levels"]:
        place = w.placement(building_place, (0, 0, level["elevation"]))
        ref = w.add("IFCBUILDINGSTOREY", ifc_guid("level:" + level["id"]), None,
                    level.get("name", level["id"]), None, None, place, None, None, Raw(".ELEMENT."),
                    float(level["elevation"]))
        storeys[level["id"]] = {"ref": ref, "place": place, "z": level["elevation"], "items": [], "spaces": []}
    w.add("IFCRELAGGREGATES", ifc_guid("agg:storeys"), None, None, None, building,
          [s["ref"] for s in storeys.values()])

    def solid(element, base_z):
        """Extruded solid in storey coordinates, plus the IfcShapeRepresentation around it."""
        if element["category"] == "pipe":
            (x0, y0), (x1, y1) = element["props"]["start"], element["props"]["end"]
            length = math.hypot(x1 - x0, y1 - y0)
            u = ((x1 - x0) / length, (y1 - y0) / length, 0)
            profile = w.add("IFCCIRCLEPROFILEDEF", Raw(".AREA."), None,
                            w.add("IFCAXIS2PLACEMENT2D", w.point(0, 0), None),
                            element["props"]["diameter"] / 2.0)
            position = w.axis3((x0, y0, (element["z0"] + element["z1"]) / 2 - base_z), u, (-u[1], u[0], 0))
            body = w.add("IFCEXTRUDEDAREASOLID", profile, position, w.direction(0, 0, 1), length)
        else:
            points = [w.point(x, y) for x, y in g.ccw(element["footprint"])]
            curve = w.add("IFCPOLYLINE", points + [points[0]])
            profile = w.add("IFCARBITRARYCLOSEDPROFILEDEF", Raw(".AREA."), None, curve)
            position = w.axis3((0, 0, element["z0"] - base_z))
            body = w.add("IFCEXTRUDEDAREASOLID", profile, position, w.direction(0, 0, 1),
                         float(element["z1"] - element["z0"]))
        shape = w.add("IFCSHAPEREPRESENTATION", context, "Body", "SweptSolid", [body])
        return w.add("IFCPRODUCTDEFINITIONSHAPE", None, None, [shape])

    def properties(ref, element):
        values = [("SourceDrawing", element["source"]["drawing"]), ("SourceLayer", element["source"]["layer"]),
                  ("SourceHandle", element["source"]["handle"]), ("Discipline", element["discipline"]),
                  ("AssumedValues", ",".join(element["assumed"]) or "none"), ("ElementId", element["id"])]
        props = [w.add("IFCPROPERTYSINGLEVALUE", k, None, Raw(f"IFCTEXT({_text(str(v))})"), None)
                 for k, v in values]
        pset = w.add("IFCPROPERTYSET", ifc_guid("pset:" + element["id"]), None, "Pset_UnifiedBim", None, props)
        w.add("IFCRELDEFINESBYPROPERTIES", ifc_guid("rel-pset:" + element["id"]), None, None, None, [ref], pset)

    refs, written = {}, 0
    ordered = sorted(model["elements"], key=lambda e: e["category"] in ("door", "window"))  # hosts first
    for element in ordered:
        if element["props"].get("reference"):
            continue
        storey = storeys[element["level"]]
        category = element["category"]
        guid = ifc_guid(element["id"])
        label = f"{category} {element['source']['handle']}"
        place = w.placement(storey["place"])
        shape = solid(element, storey["z"])
        head = [guid, None, label, None, None, place, shape]
        cls = CLASSES.get(category, "IFCBUILDINGELEMENTPROXY")
        if category == "space":
            ref = w.add(cls, guid, None, element["props"].get("name") or label, None, None, place, shape,
                        None, Raw(".ELEMENT."), None, None)
            storey["spaces"].append(ref)
        elif category in ("door", "window"):
            ref = w.add(cls, *head, element["id"], float(element["z1"] - element["z0"]),
                        float(element["props"]["width"]), None, None, None)
            host = refs.get(element["props"]["host"])
            if host:
                opening_place = w.placement(storey["place"])
                opening = w.add("IFCOPENINGELEMENT", ifc_guid("opening:" + element["id"]), None, "Opening",
                                None, None, opening_place, solid(element, storey["z"]), None, None)
                w.add("IFCRELVOIDSELEMENT", ifc_guid("void:" + element["id"]), None, None, None, host, opening)
                w.add("IFCRELFILLSELEMENT", ifc_guid("fill:" + element["id"]), None, None, None, opening, ref)
            storey["items"].append(ref)
        else:
            ref = w.add(cls, *head, element["id"], None)
            storey["items"].append(ref)
        refs[element["id"]] = ref
        properties(ref, element)
        written += 1

    for level_id, storey in storeys.items():
        if storey["items"]:
            w.add("IFCRELCONTAINEDINSPATIALSTRUCTURE", ifc_guid("contain:" + level_id), None, None, None,
                  storey["items"], storey["ref"])
        if storey["spaces"]:
            w.add("IFCRELAGGREGATES", ifc_guid("agg:spaces:" + level_id), None, None, None, storey["ref"],
                  storey["spaces"])

    header = ["ISO-10303-21;", "HEADER;", "FILE_DESCRIPTION(('ViewDefinition [DesignTransferView]'),'2;1');",
              f"FILE_NAME({_text(Path(path).name)},{_text(timestamp)},(''),(''),'unified_bim','unified_bim','');",
              "FILE_SCHEMA(('IFC4'));", "ENDSEC;", "DATA;"]
    Path(path).write_text("\n".join(header + w.lines + ["ENDSEC;", "END-ISO-10303-21;"]) + "\n",
                          encoding="ascii")
    return {"path": str(path), "products": written, "instances": len(w.lines)}
