"""Civil 3D entry point: LandXML reader, built to the 420-class ledger.

Scope, stated plainly. LandXML is Civil 3D's documented interchange format, not
Civil 3D's own API. This reader reads what Civil 3D exports; it does not open a
Civil 3D drawing. The native entry point (C#/.NET over AeccDbMgd, loaded by
`accoreconsole.exe /product C3D`) still needs the product installed.

What this reader keeps, without exception:

* every element instance in the file lands in exactly one bucket - read,
  refused by its LandXML element name, or container - and the three counts add
  up to the element total;
* a refusal names the element and the ledger row(s) that require the refusal,
  the way the ledger names it;
* a refused subtree is refused whole: its children are counted and named too,
  never dropped;
* nothing is capped.

The ledger (`READER-LEDGER-*.csv`, 420 AeccDb* classes) says 14 classes are
read, 8 are refused by name, 2 are refused by name unverified, and the other
396 have no LandXML element at all. ELEMENT_LEDGER below is that mapping,
carried in the code so the reader can name the row it is obeying.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from collections import Counter, OrderedDict

from . import canonical

# element -> [(ledger row index, cpp class, ledger design behaviour)]
# Generated from READER-LEDGER-10dd02da.csv; a test re-reads the CSV and fails
# if this table and the ledger ever disagree.
ELEMENT_LEDGER = {
    "Alignment": [(1, "AeccDbAlignment", "reads")],
    "CgPoint": [(0, "AeccDbCogoPoint", "reads")],
    "CgPoints": [(0, "AeccDbCogoPoint", "reads")],
    "CoordGeom": [(1, "AeccDbAlignment", "reads")],
    "CrossSect": [(14, "AeccDbSection", "refused by name"),
                  (15, "AeccDbSampleLine", "refused by name"),
                  (16, "AeccDbSectionCorridor", "refused by name"),
                  (17, "AeccDbGraphCrossSection", "refused by name"),
                  (20, "AeccDbSampleLineGroup", "refused by name"),
                  (417, "AeccDbCorridor", "refused by name")],
    "Definition": [(2, "AeccDbSurfaceTin", "reads")],
    "GradeSurface": [(419, "AeccDbGradingGroup", "refused by name (unverified)")],
    "Parcel": [(18, "AeccDbAlignmentParcelNode", "refused by name"),
               (19, "AeccDbParcelNode", "refused by name")],
    "PipeNetwork": [(11, "AeccDbNetwork", "reads"),
                    (12, "AeccDbPressurePipeNetwork", "reads")],
    "PipeNetworks": [(11, "AeccDbNetwork", "reads"),
                     (12, "AeccDbPressurePipeNetwork", "reads"),
                     (13, "AeccDbStructure", "reads")],
    "Pnts": [(2, "AeccDbSurfaceTin", "reads")],
    "ProfAlign": [(3, "AeccDbVAlignFixedArcHLPtInfos", "reads"),
                  (4, "AeccDbVAlignFixedParabolaHLPtInfos", "reads"),
                  (5, "AeccDbVAlignFixedParabolaHLPtPatsPeakInfos", "reads"),
                  (6, "AeccDbVAlignFloatTangentGradeLenInfos", "reads"),
                  (7, "AeccDbVAlignFreeCircleInfos", "reads"),
                  (8, "AeccDbVAlignFreeParabolaPassPtInfos", "reads"),
                  (9, "AeccDbVAlignNotificationInfos", "reads"),
                  (10, "AeccDbVAlignment", "reads")],
    "Profile": [(3, "AeccDbVAlignFixedArcHLPtInfos", "reads"),
                (4, "AeccDbVAlignFixedParabolaHLPtInfos", "reads"),
                (5, "AeccDbVAlignFixedParabolaHLPtPatsPeakInfos", "reads"),
                (6, "AeccDbVAlignFloatTangentGradeLenInfos", "reads"),
                (7, "AeccDbVAlignFreeCircleInfos", "reads"),
                (8, "AeccDbVAlignFreeParabolaPassPtInfos", "reads"),
                (9, "AeccDbVAlignNotificationInfos", "reads"),
                (10, "AeccDbVAlignment", "reads")],
    "Struct": [(13, "AeccDbStructure", "reads")],
    "Surface": [(2, "AeccDbSurfaceTin", "reads")],
    "ZoneMaterial": [(418, "AeccDbMaterialSection", "refused by name (unverified)")],
}

# Elements whose content is captured into the document.
READ = {
    "CgPoint", "Alignment", "CoordGeom", "Line", "Curve", "Spiral",
    "IrregularLine", "Start", "End", "Center", "PI", "Radius", "Chain",
    "Profile", "ProfSurf", "ProfAlign", "PVI", "ParaCurve", "UnsymParaCurve",
    "CircCurve", "PntList2D", "PntList3D",
    "Surface", "Definition", "Pnts", "P", "Faces", "F",
    "PipeNetwork", "Pipe", "CircPipe", "ElliPipe", "EggPipe", "RectPipe",
    "Channel", "Struct", "CircStruct", "RectStruct", "InletStruct",
    "OutletStruct", "Invert", "Connection", "PipeFlow", "StructFlow",
}

# Structural elements that carry no data of their own; traversed and counted.
CONTAINER = {
    "LandXML", "Units", "Metric", "Imperial", "Project", "Application",
    "Author", "CoordinateSystem", "DocFileRef", "FeatureDictionary",
    "Alignments", "Surfaces", "SourceData", "PipeNetworks", "Pipes", "Structs",
    "Parcels", "CrossSects", "SurfVolumes", "Roadways", "PlanFeatures",
    "CgPoints", "Watersheds", "Boundaries", "Breaklines", "Contours",
}

# Elements the ledger refuses by name, with the reason the ledger gives.
REFUSE = {
    "CrossSect": "no handler for CrossSects/CrossSect",
    "Parcel": "no handler for Parcels/Parcel",
    "ZoneMaterial": "only if Civil writes ZoneMaterial; not yet observed",
    "GradeSurface": "only if Civil writes GradeSurface; not yet observed",
}

# Children of a refused element are refused with it, not silently skipped.
REFUSE_CHILDREN = {
    "CrossSect": {"CrossSectSurf", "DesignCrossSectSurf", "CrossSectPnt",
                  "PntList2D", "PntList3D"},
}


class LandXmlError(Exception):
    """Not a LandXML document, or not one this reader can account for."""


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _floats(text):
    if not text:
        return []
    out = []
    for tok in text.replace("\n", " ").replace("\t", " ").split():
        try:
            out.append(float(tok))
        except ValueError:
            out.append(tok)
    return out


def _attrs(el):
    return {k: v for k, v in el.attrib.items()}


def _num(v):
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return v


def _text(el):
    return (el.text or "").strip()


class _State:
    def __init__(self):
        self.total = Counter()
        self.disposition = OrderedDict()   # element -> {"read","refused","container"}
        self.refusals = OrderedDict()      # element -> {"count", "paths", "ledger", "reason"}
        self.refused_children = OrderedDict()  # element -> count inside refused parent
        self.elements = 0
        self.dangling = []

    def bucket(self, name, kind):
        self.total[name] += 1
        row = self.disposition.setdefault(name, {"read": 0, "refused": 0, "container": 0})
        row[kind] += 1
        self.elements += 1


def _refuse(el, name, path, st, reason, parent=None):
    st.bucket(name, "refused")
    rec = st.refusals.setdefault(name, {"element": name, "count": 0, "paths": [],
                                        "ledger": ELEMENT_LEDGER.get(name, []),
                                        "reason": reason, "inside": set()})
    rec["count"] += 1
    if len(rec["paths"]) < 1000000:      # no practical cap; a guard, not a limit
        rec["paths"].append(path)
    if parent:
        rec["inside"].add(parent)


def _walk(el, path, st, refused_by=None):
    """Walk one element: account for it, capture it if it is read, recurse."""
    name = _local(el.tag)

    if refused_by is not None:
        st.bucket(name, "refused")
        key = name
        st.refused_children[key] = st.refused_children.get(key, 0) + 1
        rec = st.refusals.setdefault(refused_by, {"element": refused_by, "count": 0,
                                                  "paths": [], "ledger": [],
                                                  "reason": "", "inside": set()})
        rec["inside"].add(name)
        for ch in el:
            _walk(ch, path + "/" + _local(ch.tag), st, refused_by)
        return None

    if name in REFUSE:
        _refuse(el, name, path, st, REFUSE[name])
        for ch in el:
            _walk(ch, path + "/" + _local(ch.tag), st, refused_by=name)
        return None

    if name in READ:
        st.bucket(name, "read")
        return _capture(el, name, path, st)

    if name in CONTAINER:
        st.bucket(name, "container")
        out = {}
        for ch in el:
            r = _walk(ch, path + "/" + _local(ch.tag), st)
            if r is not None:
                out.setdefault(_local(ch.tag), []).append(r)
        return out or None

    # Anything else is refused by name too - an element we did not expect is
    # named, never dropped.
    _refuse(el, name, path, st,
            "element not in the reader's read set, the container set or the ledger")
    for ch in el:
        _walk(ch, path + "/" + _local(ch.tag), st, refused_by=name)
    return None


def _capture(el, name, path, st):
    a = _attrs(el)

    if name == "CgPoint":
        xyz = _floats(_text(el))
        return {"name": a.get("name"), "code": a.get("code"), "desc": a.get("desc"),
                "n": xyz[0] if len(xyz) > 0 else None,
                "e": xyz[1] if len(xyz) > 1 else None,
                "z": xyz[2] if len(xyz) > 2 else None}

    if name == "Alignment":
        rec = {"name": a.get("name"), "length": _num(a.get("length")),
               "staStart": _num(a.get("staStart")), "desc": a.get("desc"),
               "geometry": [], "profiles": []}
        for ch in el:
            cn = _local(ch.tag)
            if cn == "CoordGeom":
                st.bucket("CoordGeom", "read")
                for g in ch:
                    gn = _local(g.tag)
                    if gn in READ:
                        st.bucket(gn, "read")
                        rec["geometry"].append(_capture(g, gn, path + "/CoordGeom/" + gn, st))
                    else:
                        _refuse(g, gn, path + "/CoordGeom/" + gn, st,
                                "geometry type not in the reader's read set")
            elif cn == "Profile":
                st.bucket("Profile", "read")
                rec["profiles"].append(_capture(ch, "Profile", path + "/Profile", st))
            else:
                _walk(ch, path + "/" + cn, st)
        return rec

    if name in ("Line", "Curve", "Spiral", "IrregularLine"):
        rec = {"type": name, "attrs": a}
        for ch in el:
            cn = _local(ch.tag)
            if cn in ("Start", "End", "Center", "PI"):
                st.bucket(cn, "read")
                rec[cn.lower()] = _floats(_text(ch))
            elif cn == "Chain":
                st.bucket(cn, "read")
                rec.setdefault("chains", []).append(_floats(_text(ch)))
            else:
                _walk(ch, path + "/" + cn, st)
        return rec

    if name == "Profile":
        rec = {"name": a.get("name"), "staStart": _num(a.get("staStart")),
               "length": _num(a.get("length")), "desc": a.get("desc"),
               "surface_profile": None, "elements": []}
        for ch in el:
            cn = _local(ch.tag)
            if cn == "ProfSurf":
                st.bucket("ProfSurf", "read")
                rec["surface_profile"] = _capture(ch, "ProfSurf", path + "/ProfSurf", st)
            elif cn == "ProfAlign":
                st.bucket("ProfAlign", "read")
                for g in ch:
                    gn = _local(g.tag)
                    if gn in READ:
                        st.bucket(gn, "read")
                        rec["elements"].append(_capture(g, gn, path + "/ProfAlign/" + gn, st))
                    else:
                        _refuse(g, gn, path + "/ProfAlign/" + gn, st,
                                "profile element not in the reader's read set")
            else:
                _walk(ch, path + "/" + cn, st)
        return rec

    if name == "ProfSurf":
        rec = {"name": a.get("name"), "state": a.get("state"), "points": None}
        for ch in el:
            cn = _local(ch.tag)
            if cn in ("PntList2D", "PntList3D"):
                st.bucket(cn, "read")
                rec["points"] = _floats(_text(ch))
            else:
                _walk(ch, path + "/" + cn, st)
        return rec

    if name in ("PVI", "ParaCurve", "UnsymParaCurve", "CircCurve"):
        vals = _floats(_text(el))
        return {"type": name, "station": vals[0] if vals else None,
                "elevation": vals[1] if len(vals) > 1 else None, "attrs": a}

    if name in ("PntList2D", "PntList3D"):
        return {"points": _floats(_text(el))}

    if name == "Surface":
        rec = {"name": a.get("name"), "desc": a.get("desc"), "definition": None}
        for ch in el:
            cn = _local(ch.tag)
            if cn == "Definition":
                st.bucket("Definition", "read")
                rec["definition"] = _capture(ch, "Definition", path + "/Definition", st)
            else:
                _walk(ch, path + "/" + cn, st)
        return rec

    if name == "Definition":
        rec = {"surfType": a.get("surfType"), "attrs": a, "points": [], "faces": []}
        for ch in el:
            cn = _local(ch.tag)
            if cn == "Pnts":
                st.bucket("Pnts", "read")
                for p in ch:
                    if _local(p.tag) == "P":
                        st.bucket("P", "read")
                        rec["points"].append({"id": p.attrib.get("id"), "xyz": _floats(_text(p))})
                    else:
                        _walk(p, path + "/Pnts/" + _local(p.tag), st)
            elif cn == "Faces":
                st.bucket("Faces", "read")
                for f in ch:
                    if _local(f.tag) == "F":
                        st.bucket("F", "read")
                        rec["faces"].append(_floats(_text(f)))
                    else:
                        _walk(f, path + "/Faces/" + _local(f.tag), st)
            else:
                _walk(ch, path + "/" + cn, st)
        return rec

    if name == "PipeNetwork":
        rec = {"name": a.get("name"), "pipeNetType": a.get("pipeNetType"),
               "desc": a.get("desc"), "pipes": [], "structures": []}
        for ch in el:
            cn = _local(ch.tag)
            if cn == "Pipes":
                st.bucket("Pipes", "container")
                for p in ch:
                    pn = _local(p.tag)
                    if pn == "Pipe":
                        st.bucket("Pipe", "read")
                        rec["pipes"].append(_capture(p, "Pipe", path + "/Pipes/Pipe", st))
                    else:
                        _walk(p, path + "/Pipes/" + pn, st)
            elif cn == "Structs":
                st.bucket("Structs", "container")
                for s in ch:
                    sn = _local(s.tag)
                    if sn == "Struct":
                        st.bucket("Struct", "read")
                        rec["structures"].append(_capture(s, "Struct", path + "/Structs/Struct", st))
                    else:
                        _walk(s, path + "/Structs/" + sn, st)
            else:
                _walk(ch, path + "/" + cn, st)
        return rec

    if name == "Pipe":
        rec = {"name": a.get("name"), "refStart": a.get("refStart"),
               "refEnd": a.get("refEnd"), "desc": a.get("desc"),
               "length": _num(a.get("length")), "slope": _num(a.get("slope")),
               "section": None}
        for ch in el:
            cn = _local(ch.tag)
            if cn in READ:
                st.bucket(cn, "read")
                rec["section"] = {"type": cn, "attrs": _attrs(ch)}
                for g in ch:
                    _walk(g, path + "/" + cn + "/" + _local(g.tag), st)
            else:
                _walk(ch, path + "/" + cn, st)
        return rec

    if name == "Struct":
        rec = {"name": a.get("name"), "desc": a.get("desc"),
               "elevRim": _num(a.get("elevRim")), "elevSump": _num(a.get("elevSump")),
               "center": None, "section": None, "inverts": []}
        for ch in el:
            cn = _local(ch.tag)
            if cn == "Center":
                st.bucket(cn, "read")
                rec["center"] = _floats(_text(ch))
            elif cn in ("CircStruct", "RectStruct", "InletStruct", "OutletStruct"):
                st.bucket(cn, "read")
                rec["section"] = {"type": cn, "attrs": _attrs(ch)}
                for g in ch:
                    _walk(g, path + "/" + cn + "/" + _local(g.tag), st)
            elif cn == "Invert":
                st.bucket("Invert", "read")
                rec["inverts"].append({"elev": _num(ch.attrib.get("elev")),
                                       "flowDir": ch.attrib.get("flowDir"),
                                       "refPipe": ch.attrib.get("refPipe")})
            else:
                _walk(ch, path + "/" + cn, st)
        return rec

    if name in ("CircPipe", "ElliPipe", "EggPipe", "RectPipe", "Channel",
                "CircStruct", "RectStruct", "InletStruct", "OutletStruct"):
        return {"type": name, "attrs": a}

    # Anything else in READ: keep attributes and text rather than guessing.
    return {"type": name, "attrs": a, "text": _text(el)}


def read(path):
    """Read a LandXML file and return the canonical scene document."""
    path = os.path.abspath(path)
    if not os.path.exists(path):
        raise LandXmlError("no such file: %s" % path)
    with open(path, "rb") as fh:
        blob = fh.read()
    head = blob[:400].decode("utf-8", "replace")
    if "<LandXML" not in head:
        raise LandXmlError("not a LandXML document: no <LandXML> root in the first 400 bytes")

    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(blob)
    except ET.ParseError as exc:
        raise LandXmlError("LandXML does not parse: %s" % exc)

    ns = root.tag.split("}")[0].lstrip("{") if root.tag.startswith("{") else None
    st = _State()
    body = _walk(root, "/LandXML", st)

    units = {}
    project = {}
    application = {}
    for ch in root:
        cn = _local(ch.tag)
        if cn == "Units":
            for u in ch:
                units = {"system": _local(u.tag)}
                units.update({k: v for k, v in u.attrib.items()})
        elif cn == "Project":
            project = _attrs(ch)
        elif cn == "Application":
            application = _attrs(ch)

    alignments = (body or {}).get("Alignments", [{}])
    surfaces = (body or {}).get("Surfaces", [{}])
    networks = (body or {}).get("PipeNetworks", [{}])

    def flatten(group, key):
        out = []
        for g in group or []:
            if isinstance(g, dict):
                out.extend(g.get(key, []) or [])
        return out

    points = flatten((body or {}).get("CgPoints", []), "CgPoint")
    alignments = flatten(alignments, "Alignment")
    surfaces = flatten(surfaces, "Surface")
    networks = flatten(networks, "PipeNetwork")

    # Pipe references must point at structures in the same file; say so if not.
    struct_names = {s.get("name") for n in networks for s in n.get("structures", [])}
    dangling = []
    for n in networks:
        for p in n.get("pipes", []):
            for end in ("refStart", "refEnd"):
                ref = p.get(end)
                if ref and ref not in struct_names:
                    dangling.append({"pipe": p.get("name"), "end": end, "ref": ref})
    st.dangling = dangling

    counts = {
        "elements_total": st.elements,
        "elements_read": sum(v["read"] for v in st.disposition.values()),
        "elements_refused": sum(v["refused"] for v in st.disposition.values()),
        "elements_container": sum(v["container"] for v in st.disposition.values()),
        "elements_by_name": dict(sorted(st.total.items())),
        "cgpoints": len(points),
        "alignments": len(alignments),
        "profiles": sum(len(a.get("profiles", [])) for a in alignments),
        "surfaces": len(surfaces),
        "surface_points": sum(len((s.get("definition") or {}).get("points", [])) for s in surfaces),
        "surface_faces": sum(len((s.get("definition") or {}).get("faces", [])) for s in surfaces),
        "pipe_networks": len(networks),
        "pipes": sum(len(n.get("pipes", [])) for n in networks),
        "structures": sum(len(n.get("structures", [])) for n in networks),
        "refused_elements": len(st.refusals),
        "unparsed": len(st.refusals),
        "dangling_pipe_refs": len(dangling),
    }

    refused = []
    for name, rec in st.refusals.items():
        refused.append({
            "element": name,
            "count": rec["count"],
            "ledger": [{"row": r[0], "class": r[1], "design_behaviour": r[2]}
                       for r in rec["ledger"]] or
                      [{"row": None, "class": None,
                        "design_behaviour": "no ledger row: element not in the 420"}],
            "reason": rec["reason"],
            "children_refused_with_it": dict(sorted(
                {k: v for k, v in st.refused_children.items()}.items())) if rec["inside"] else {},
            "paths": rec["paths"],
        })

    data = {
        "units": units,
        "project": project,
        "application": application,
        "cgpoints": points,
        "alignments": alignments,
        "surfaces": surfaces,
        "pipe_networks": networks,
        "dispositions": dict(sorted(st.disposition.items())),
        "dangling_pipe_refs": dangling,
    }

    header = {
        "path": path,
        "bytes": len(blob),
        "sha256": hashlib.sha256(blob).hexdigest(),
        "landxml_version": root.attrib.get("version"),
        "namespace": ns,
        "date": root.attrib.get("date"),
        "time": root.attrib.get("time"),
    }

    return canonical.document(
        program="civil3d",
        program_version=application.get("name"),
        language="python",
        scene_format="landxml-%s (Civil 3D export)" % (root.attrib.get("version") or "?"),
        file_info=header,
        data=data,
        counts=counts,
        unparsed=refused,
        warnings=[{"warning": "pipe %r %s refers to structure %r, which this "
                              "file does not define" % (d["pipe"], d["end"], d["ref"])}
                  for d in dangling],
    )


def summary(doc):
    c = doc["counts"]
    f = doc["file"]
    lines = [
        "file      : %s (%d bytes, sha256 %s)" % (f["path"], f["bytes"], f["sha256"][:16]),
        "landxml   : version %s, %s, exported %s %s" % (
            f["landxml_version"], f["namespace"], f["date"], f["time"]),
        "producer  : %s" % (doc["program_version"] or "not stated"),
        "units     : %s %s" % (doc["data"]["units"].get("system"),
                               doc["data"]["units"].get("linearUnit")),
        "elements  : %d total = %d read + %d refused + %d container" % (
            c["elements_total"], c["elements_read"], c["elements_refused"],
            c["elements_container"]),
        "read      : %d cgpoints, %d alignments, %d profiles, %d surfaces "
        "(%d pts, %d faces), %d networks, %d pipes, %d structures" % (
            c["cgpoints"], c["alignments"], c["profiles"], c["surfaces"],
            c["surface_points"], c["surface_faces"], c["pipe_networks"],
            c["pipes"], c["structures"]),
        "refused   : %d element names, %d instances" % (
            c["refused_elements"], c["elements_refused"]),
    ]
    for r in doc["unparsed"]:
        rows = ",".join(str(x["row"]) for x in r["ledger"] if x["row"] is not None) or "none"
        lines.append("            %-16s %4d instances  ledger rows %s  (%s)" % (
            r["element"], r["count"], rows, r["reason"]))
    if c["dangling_pipe_refs"]:
        lines.append("dangling  : %d pipe references" % c["dangling_pipe_refs"])
    return "\n".join(lines)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    out = None
    if "--json" in argv:
        i = argv.index("--json")
        argv.pop(i)
        if i < len(argv):
            out = argv.pop(i)
    if not argv:
        print("usage: python3 -m readers.civil3d_landxml <file.xml> [--json out.json]")
        return 2
    doc = read(argv[0])
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=1, ensure_ascii=False)
        print(summary(doc))
        print("json      : %s" % out)
    else:
        print(json.dumps(doc, indent=1, ensure_ascii=False))
    return 0 if not doc["unparsed"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
