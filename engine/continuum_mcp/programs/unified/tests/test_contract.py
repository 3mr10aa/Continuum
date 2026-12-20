# SPDX-License-Identifier: GPL-3.0-or-later
"""The one-drawing contract: one document, objects and elements, the ledger, the exports.

`ONE-DRAWING-CONTRACT.md` revision 13 decides the container. These tests hold the package to
it: one JSON document is the model, every object read is in it (classified or on X-UNKNOWN),
a source whose unit is unknown is not placed, the ledger names every type, the DXF export
carries the taxonomy, and one edit in the document moves every output.

Run:  python -B -m unittest discover -s unified_bim/tests -v
"""
import base64
import copy
import importlib
import json
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent  # the package folder, wherever it lives
if HERE.name == "unified_bim":  # standalone project
    PKG, SYSROOT = "unified_bim", HERE.parent
else:  # inside Continuum: engine/continuum_mcp/programs/unified
    PKG, SYSROOT = "continuum_mcp.programs.unified", HERE.parents[2]
sys.path.insert(0, str(SYSROOT))
sys.path.insert(0, str(HERE / "examples"))

import make_sample  # noqa: E402

contract = importlib.import_module(f"{PKG}.contract")
index = importlib.import_module(f"{PKG}.index")
_model = importlib.import_module(f"{PKG}.model")
build_document, load_document, write_document = contract.build_document, contract.load_document, contract.write_document
model_of, ledger = contract.model_of, contract.ledger
load_project = _model.load_project
run_checks = importlib.import_module(f"{PKG}.checks").run_checks
read_dxf = importlib.import_module(f"{PKG}.dxf_reader").read_dxf
_server = importlib.import_module(f"{PKG}.server")
export_all, export_from_document = _server.export_all, _server.export_from_document

STAMP = "2026-01-01T00:00:00"


def topic_count(path):
    with zipfile.ZipFile(path) as z:
        return len([n for n in z.namelist() if n.endswith("markup.bcf")])


class Document(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        make_sample.main(cls.root / "sample")
        cls.project = load_project(cls.root / "sample" / "project.json")
        cls.document = build_document(cls.project, STAMP)
        cls.out = cls.root / "out"
        export_all(cls.document, cls.out)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_it_is_the_contracts_schema_and_one_file(self):
        self.assertEqual(self.document["schema"], "one-drawing/1")
        self.assertEqual(self.document["schema_version"], 1)
        self.assertEqual(self.document["project"]["unit"], "mm")
        self.assertEqual(self.document["project"]["origin"], [0.0, 0.0, 0.0])
        models = [p.name for p in self.out.glob("*.json") if not p.name.endswith(".manifest.json")]
        self.assertEqual(sorted(models), ["project-model.json", "report.json"])
        self.assertEqual([p.name for p in self.out.glob("canonical-bim*")], [])

    def test_objects_and_elements_are_both_kept_and_traceable(self):
        objects = self.document["objects"]
        elements = self.document["elements"]
        self.assertEqual(len(objects), 95)
        self.assertEqual(len(elements), 35)
        by_id = {o["id"]: o for o in objects}
        for element in elements:
            self.assertTrue(element["object_ids"], element["id"])
            for object_id in element["object_ids"]:
                self.assertIn(object_id, by_id, element["id"])
            self.assertRegex(element["layer"], r"^[A-Z]-[A-Z_]+-[A-Z0-9]+$")
        # every object carries the layer value the taxonomy names, not the source's own layer
        for obj in objects:
            self.assertRegex(obj["layer"], r"^([A-Z]-[A-Z_]+|[X]-[A-Z]+)-[A-Z0-9]+$")
            self.assertIn("src_layer", obj["props"])

    def test_every_object_names_the_rule_that_classified_it(self):
        decisions = {d["id"]: d for d in self.document["class_decisions"]}
        self.assertEqual(len(decisions), len(self.document["class_decisions"]))  # ids unique
        for obj in self.document["objects"]:
            decision = decisions[obj["class_decision_id"]]
            self.assertEqual(decision["source_id"], obj["source_id"])
            self.assertTrue(decision["rule"].startswith(("by-name:", "none:")), decision["rule"])
            self.assertTrue(decision["evidence"])

    def test_an_unclassifiable_object_is_in_the_model_on_x_unknown(self):
        stray = [o for o in self.document["objects"] if o["props"]["src_layer"] == "MYSTERY-LAYER"]
        self.assertEqual(len(stray), 1)
        self.assertEqual(stray[0]["layer"], "X-UNKNOWN-MECHL01")
        decision = next(d for d in self.document["class_decisions"] if d["id"] == stray[0]["class_decision_id"])
        self.assertEqual((decision["discipline"], decision["category"]), ("X", "UNKNOWN"))
        self.assertEqual(decision["rule"], "none:unclassified")
        self.assertEqual(ledger(self.document)["objects_unclassified"], 1)

    def test_the_ledger_names_every_type_in_every_source(self):
        for source in self.document["sources"]:
            self.assertEqual(source["verdict"], "full", source["filename"])
            self.assertEqual(source["records_in"], source["records_read"], source["filename"])
            rows = [c for c in self.document["coverage"] if c["source_id"] == source["id"]]
            self.assertTrue(rows, source["filename"])
            for row in rows:
                self.assertEqual(row["handled"], 1, row)
                self.assertEqual(row["records_in"], row["records_read"], row)

    def test_the_dxf_export_carries_the_taxonomy(self):
        drawing = read_dxf(self.out / "model.dxf")
        self.assertEqual(drawing["unsupported"], {})
        exported = {}
        for entity in drawing["entities"]:
            exported[entity["layer"]] = exported.get(entity["layer"], 0) + 1
        # An INSERT is written as the geometry it places, not as a block reference: that is a
        # declared loss in the manifest, so the counts are compared for everything else.
        expected = {}
        for obj in self.document["objects"]:
            if obj["geom"] and obj["geom"][0]["type"] == "point":
                continue  # the block reference itself; its contents are their own objects
            expected[obj["layer"]] = expected.get(obj["layer"], 0) + 1
        self.assertEqual(exported, expected)
        manifest = json.loads((self.out / "model.dxf.manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(any("insert" in loss for loss in manifest["losses"]))
        manifest = json.loads((self.out / "model.dxf.manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["layers"], dict(sorted(expected.items())))
        self.assertTrue(manifest["losses"])

    def test_every_export_is_recorded_with_its_hash(self):
        recorded = {e["path"]: e for e in self.document["exports"]}
        # "model.svg" joined the list on purpose: the 2D sheet that needs no AutoCAD.
        self.assertEqual(sorted(recorded), ["issues.bcfzip", "model.dxf", "model.glb", "model.ifc", "model.obj",
                                            "model.svg", "report.json", "report.md", "viewer.html"])
        import hashlib
        for name, row in recorded.items():
            self.assertEqual(row["sha256"], hashlib.sha256((self.out / name).read_bytes()).hexdigest(), name)

    def test_the_elements_are_derived_from_the_object_rows_alone(self):
        # No drawing, no project file: the objects carry the geometry, and the derivation
        # reads nothing else. Same elements, same ids, same footprints, same props.
        rebuilt = contract.build_model_from_document(self.document)
        self.assertEqual(rebuilt["elements"], self.document["elements"])
        self.assertEqual(rebuilt["grids"], self.document["grids"])
        self.assertEqual(rebuilt["notes"], self.document["notes"])
        self.assertEqual(len(rebuilt["elements"]), 35)

    def test_the_glb_is_a_second_view_of_the_same_model(self):
        raw = (self.out / "model.glb").read_bytes()
        import struct
        magic, version, length = struct.unpack("<4sII", raw[:12])
        self.assertEqual((magic, version, length), (b"glTF", 2, len(raw)))
        json_length, json_type = struct.unpack("<I4s", raw[12:20])
        self.assertEqual(json_type, b"JSON")
        payload = json.loads(raw[20:20 + json_length])
        self.assertEqual(len(payload["meshes"]), len(self.document["elements"]))
        self.assertEqual(payload["asset"]["extras"]["ledger"], json.loads(json.dumps(ledger(self.document))))
        self.assertTrue(payload["asset"]["extras"]["losses"])
        manifest = json.loads((self.out / "model.glb.manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["meshes"], len(self.document["elements"]))
        self.assertEqual(manifest["triangles"] > 0, True)

    def test_the_glb_is_identical_on_a_second_export(self):
        again = self.root / "glb-again"
        export_from_document(self.out / "project-model.json", again)
        self.assertEqual((again / "model.glb").read_bytes(), (self.out / "model.glb").read_bytes())

    def test_the_index_is_rebuilt_from_the_document_alone(self):
        result = index.verify(str(self.out / "project-model.json"), str(self.root / "index.sqlite"))
        self.assertTrue(result["identical"], result)
        self.assertEqual(result["first"]["counts"]["object"], 95)
        self.assertGreater(result["first"]["counts"]["object_rtree"], 0)

    def test_the_file_alone_reproduces_every_output(self):
        # Byte for byte, with no timestamp normalised away: every artifact takes its time from
        # the document, so the same document in must give the same bytes out.
        again = self.root / "again"
        export_from_document(self.out / "project-model.json", again)
        for name in ("model.dxf", "model.glb", "model.ifc", "model.obj", "viewer.html", "report.json",
                     "report.md", "issues.bcfzip"):
            self.assertEqual((again / name).read_bytes(), (self.out / name).read_bytes(), name)

    def test_a_document_with_another_schema_is_refused(self):
        other = self.root / "other.json"
        other.write_text(json.dumps({"schema": "unified-bim/1", "project": {}, "sources": [], "objects": [],
                                     "elements": [], "levels": []}))
        with self.assertRaises(ValueError):
            load_document(other)


class ConverterCounts(unittest.TestCase):
    """A DWG is decoded by dwg2dxf, so its per-type count is the converter's, said to be."""

    def test_the_converted_text_counts_the_same_as_the_file(self):
        path = Path(SYSROOT) / "sample" / "project" / "mech_L01.dxf"
        if not path.exists():
            self.skipTest("the shipped sample folder is not in this tree")
        records_of_text = importlib.import_module(f"{PKG}.dxf_reader").records_of_text
        text = path.read_text(encoding="cp1256")
        self.assertEqual(records_of_text(text), contract._records_of(path))
        self.assertEqual(records_of_text(text)["LINE"], 6)


def minimal_pdf(path, pages=1):
    """A real, parseable PDF: one line, one rectangle, one word per page."""
    content = "0.5 w 100 100 m 400 100 l S\n100 200 200 100 re S\nBT /F1 12 Tf 120 140 Td (WALL) Tj ET\n"
    objects = {1: "<< /Type /Catalog /Pages 2 0 R >>",
               2: "<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join(f"{5 + i} 0 R" for i in range(pages)), pages),
               3: "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
               4: None}  # the content stream, written with its length below
    for i in range(pages):
        objects[5 + i] = ("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
                          "/Resources << /Font << /F1 3 0 R >> >> >>")
    out, offsets = "%PDF-1.4\n", {}
    for number in sorted(objects):
        offsets[number] = len(out)
        body = objects[number]
        if number == 4:
            out += f"4 0 obj\n<< /Length {len(content)} >>\nstream\n{content}endstream\nendobj\n"
        else:
            out += f"{number} 0 obj\n{body}\nendobj\n"
    xref = len(out)
    top = max(objects) + 1
    out += f"xref\n0 {top}\n0000000000 65535 f \n"
    for number in range(1, top):
        out += f"{offsets.get(number, 0):010d} 00000 n \n"
    out += f"trailer\n<< /Size {top} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    Path(path).write_text(out, encoding="latin-1")
    return Path(path)


class PdfPageObjects(unittest.TestCase):
    """A PDF has no entity types, so the ledger counts the page's own objects instead."""

    def setUp(self):
        # This build ships pdfplumber: the PDF route is one of the tools it offers, so a missing
        # library is a broken build and not a reason to skip. A skip here certified nothing and
        # let a payload ship that could not read a PDF at all.
        try:
            import pdfplumber  # noqa: F401
        except ImportError as exc:
            self.fail(f"pdfplumber does not import, and this build ships it: {exc}")

    def test_the_page_objects_are_counted_and_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            minimal_pdf(folder / "sheet.pdf")
            make_sample.main(folder / "sample")
            project = json.loads((folder / "sample" / "project.json").read_text(encoding="utf-8"))
            project["drawings"] = [{"id": "pdf-01", "file": "../sheet.pdf", "discipline": "arch",
                                    "level": "L01", "scale": 100, "layer": "A-WALL"}]
            (folder / "sample" / "p2.json").write_text(json.dumps(project), encoding="utf-8")
            document = build_document(load_project(folder / "sample" / "p2.json"), STAMP)
        source = document["sources"][0]
        self.assertEqual((source["records_in"], source["records_read"]), (3, 3))
        self.assertEqual(source["unit_inferred"], "inferred(scale 1:100)")
        self.assertEqual(source["verdict"], "partial")  # the unit is inferred, not declared: 1.3
        place = document["placement"][0]
        self.assertEqual((place["state"], place["method"]), ("placed", "inferred"))
        rows = {c["type_name"]: c for c in document["coverage"]}
        self.assertEqual(sorted(rows), ["LINE", "RECT", "TEXT"])
        self.assertTrue(all(row["handled"] for row in rows.values()), rows)


class ArabicText(unittest.TestCase):
    """A PDF writes Arabic in visual order; the reader hands back what a person reads."""

    def test_visual_order_becomes_logical_order(self):
        to_logical = importlib.import_module(f"{PKG}.pdf_reader").to_logical
        self.assertEqual(to_logical("يئاهنلا فقوملا"), "الموقف النهائي")
        self.assertEqual(to_logical("AMR يئاهنلا"), "النهائي AMR")  # the Latin run keeps its order
        self.assertEqual(to_logical("WALL 1200"), "WALL 1200")  # nothing to reorder
        self.assertEqual(to_logical(""), "")


class PdfAllPages(unittest.TestCase):
    def setUp(self):
        # This build ships pdfplumber: the PDF route is one of the tools it offers, so a missing
        # library is a broken build and not a reason to skip. A skip here certified nothing and
        # let a payload ship that could not read a PDF at all.
        try:
            import pdfplumber  # noqa: F401
        except ImportError as exc:
            self.fail(f"pdfplumber does not import, and this build ships it: {exc}")

    def test_every_page_is_read_when_asked_for(self):
        read_pdf = importlib.import_module(f"{PKG}.pdf_reader").read_pdf
        with tempfile.TemporaryDirectory() as tmp:
            sheet = minimal_pdf(Path(tmp) / "two.pdf", pages=2)
            one = read_pdf(sheet, scale=100, layer="A-WALL")
            every = read_pdf(sheet, scale=100, layer="A-WALL", all_pages=True)
        self.assertEqual(one["pages_read"], [1])
        self.assertEqual((one["pages_total"], every["pages_read"]), (2, [1, 2]))
        self.assertEqual(every["records"]["RECT"], 2)  # one rectangle per page
        self.assertEqual(len(every["entities"]), 2 * len(one["entities"]))


class NotPlaced(unittest.TestCase):
    """1.3: a unit neither declared nor inferred leaves the source unplaced, with its reason."""

    def test_a_source_with_no_unit_is_not_placed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "p"
            make_sample.main(folder)
            drawing = make_sample.Dxf(insunits=0)  # the file declares no unit
            make_sample.grids(drawing)
            drawing.save(folder / "arch_L01.dxf")
            document = build_document(load_project(folder / "project.json"), STAMP)
        place = next(p for p in document["placement"] if p["source_id"] == 1)
        self.assertEqual(place["state"], "unplaced")
        self.assertIn("no unit", place["reason"])
        source = document["sources"][0]
        self.assertEqual(source["verdict"], "partial")
        self.assertTrue(all(o["layer"].startswith("X-UNPLACED-") for o in document["objects"]
                            if o["source_id"] == 1))
        self.assertFalse([e for e in document["elements"] if e["source"]["drawing"] == "arch-L01"])

    def test_a_unit_named_by_a_rule_is_placed_and_the_rule_is_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "p"
            make_sample.main(folder)
            no_unit = make_sample.Dxf(insunits=0)
            make_sample.grids(no_unit)
            no_unit.save(folder / "arch_L01.dxf")
            project = json.loads((folder / "project.json").read_text(encoding="utf-8"))
            project["unit_rules"] = {"arch-L01": "frame A1"}
            (folder / "project.json").write_text(json.dumps(project), encoding="utf-8")
            document = build_document(load_project(folder / "project.json"), STAMP)
        place = next(p for p in document["placement"] if p["source_id"] == 1)
        self.assertEqual(place["state"], "placed")
        self.assertEqual(place["method"], "inferred")
        self.assertEqual(document["sources"][0]["unit_inferred"], "inferred(frame A1)")


class IfcIn(unittest.TestCase):
    """The other direction: an IFC file feeds the same document."""

    def setUp(self):
        try:
            import ifcopenshell  # noqa: F401
        except ImportError as exc:
            # ifcopenshell is in the lock and in the payload, so a missing one is a broken build
            # and not a reason to skip. A skip here certified nothing and hid a dead feature.
            self.fail(f"ifcopenshell does not import, and this build ships it: {exc}")

    def test_our_own_ifc_comes_back_as_the_same_building(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_sample.main(root / "sample")
            from_dxf = build_document(load_project(root / "sample" / "project.json"), STAMP)
            export_all(from_dxf, root / "out")
            project = json.loads((root / "sample" / "project.json").read_text(encoding="utf-8"))
            project["drawings"] = [{"id": "ifc-01", "file": "../out/model.ifc", "discipline": "arch",
                                    "level": "L01"}]
            (root / "sample" / "p2.json").write_text(json.dumps(project), encoding="utf-8")
            from_ifc = build_document(load_project(root / "sample" / "p2.json"), STAMP)
        source = from_ifc["sources"][0]
        self.assertEqual(source["format"], "ifc")
        self.assertEqual(source["verdict"], "full")
        self.assertEqual(source["records_in"], source["records_read"])  # the file's own #n= count
        self.assertGreater(source["records_in"], 700)
        categories = {}
        for element in from_ifc["elements"]:
            categories[element["category"]] = categories.get(element["category"], 0) + 1
        self.assertEqual(categories, {"wall": 5, "column": 12, "beam": 2, "door": 1, "window": 2,
                                      "space": 2, "duct": 2, "pipe": 2, "tray": 1})
        wall = next(e for e in from_ifc["elements"] if e["category"] == "wall")
        self.assertEqual((wall["z0"], wall["z1"]), (0.0, 3200.0))
        self.assertTrue(wall["object_ids"])
        self.assertIn("IFCWALL", {c["type_name"] for c in from_ifc["coverage"]})

    def test_an_ifc_document_exports_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_sample.main(root / "sample")
            document = build_document(load_project(root / "sample" / "project.json"), STAMP)
            export_all(document, root / "out")
            project = json.loads((root / "sample" / "project.json").read_text(encoding="utf-8"))
            project["drawings"] = [{"id": "ifc-01", "file": "../out/model.ifc", "discipline": "arch",
                                    "level": "L01"}]
            (root / "sample" / "p2.json").write_text(json.dumps(project), encoding="utf-8")
            from_ifc = build_document(load_project(root / "sample" / "p2.json"), STAMP)
            result = export_all(from_ifc, root / "again")
            written = load_document(root / "again" / "project-model.json")
        self.assertEqual(result["ledger"]["derivation"]["lost"], 0)
        self.assertEqual(len(written["elements"]), len(from_ifc["elements"]))


def ifc_with_other_representations(path, base):
    """A copy of `base` where four products carry a different kind of solid."""
    import ifcopenshell
    model = ifcopenshell.open(str(base))
    walls = model.by_type("IfcWall")
    columns = model.by_type("IfcColumn")
    ducts = model.by_type("IfcDuctSegment")
    pipes = model.by_type("IfcPipeSegment")

    def items_of(product):
        return product.Representation.Representations[0]

    def points(p):
        return [model.createIfcCartesianPoint((float(p[0]), float(p[1]), float(p[2]))) for p in p]

    wall_item = items_of(walls[0]).Items[0]
    items_of(walls[0]).Items = [model.createIfcBooleanClippingResult("DIFFERENCE", wall_item, wall_item)]

    corners = [(0.0, 0.0), (300.0, 0.0), (300.0, 300.0), (0.0, 300.0)]
    loops = []
    for z in (0.0, 3000.0):
        loops.append(model.createIfcPolyLoop(Polygon=points([(x, y, z) for x, y in corners])))
    faces = [model.createIfcFace(Bounds=[model.createIfcFaceOuterBound(Bound=loop, Orientation=True)])
             for loop in loops]
    items_of(columns[0]).Items = [model.createIfcFacetedBrep(Outer=model.createIfcClosedShell(CfsFaces=faces))]

    source_rep = items_of(beams[0]) if (beams := model.by_type("IfcBeam")) else items_of(ducts[1])
    mapping = model.createIfcRepresentationMap(
        MappingOrigin=model.createIfcAxis2Placement3D(Location=model.createIfcCartesianPoint((0.0, 0.0, 0.0))),
        MappedRepresentation=source_rep)
    items_of(ducts[0]).Items = [model.createIfcMappedItem(
        MappingSource=mapping,
        MappingTarget=model.createIfcCartesianTransformationOperator3D(
            Axis1=None, Axis2=None, LocalOrigin=model.createIfcCartesianPoint((500.0, 0.0, 0.0)),
            Scale=None, Axis3=None))]

    centreline = model.createIfcPolyline(Points=points([(0, 0, 0), (0, 6000, 0)]))
    items_of(pipes[0]).Items = [model.createIfcSweptDiskSolid(Directrix=centreline, Radius=50.0,
                                                             InnerRadius=None, StartParam=None, EndParam=None)]
    model.write(str(path))
    return Path(path)


class IfcRepresentations(unittest.TestCase):
    """A real IFC carries more than extruded solids; each kind is read or named."""

    def setUp(self):
        try:
            import ifcopenshell  # noqa: F401
        except ImportError as exc:
            # ifcopenshell is in the lock and in the payload, so a missing one is a broken build
            # and not a reason to skip. A skip here certified nothing and hid a dead feature.
            self.fail(f"ifcopenshell does not import, and this build ships it: {exc}")

    def test_each_kind_is_read_or_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_sample.main(root / "sample")
            document = build_document(load_project(root / "sample" / "project.json"), STAMP)
            export_all(document, root / "out")
            mixed = ifc_with_other_representations(root / "mixed.ifc", root / "out" / "model.ifc")
            project = json.loads((root / "sample" / "project.json").read_text(encoding="utf-8"))
            project["drawings"] = [{"id": "ifc-01", "file": "../mixed.ifc", "discipline": "arch", "level": "L01"}]
            (root / "sample" / "p3.json").write_text(json.dumps(project), encoding="utf-8")
            built = build_document(load_project(root / "sample" / "p3.json"), STAMP)
        methods = {o["props"].get("geometry"): 0 for o in built["objects"]}
        self.assertTrue(built["objects"])
        kinds = {o["props"].get("representation") for o in built["objects"]}
        self.assertIn("IfcBooleanClippingResult", kinds)
        self.assertIn("IfcFacetedBrep", kinds)
        self.assertIn("IfcMappedItem", kinds)
        self.assertIn("IfcSweptDiskSolid", kinds)
        # every product still became an element with a plan outline
        self.assertEqual(len(built["elements"]), len(built["objects"]))
        footprint_methods = {e["inferred"][-1]["why"] if e["inferred"] else "" for e in built["elements"]}
        self.assertTrue(any("bounding box" in why for why in footprint_methods), footprint_methods)


class OneEditMovesEveryOutput(unittest.TestCase):
    """The single-truth property, proved rather than asserted: one object row edited."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        make_sample.main(cls.root / "sample")
        document = build_document(load_project(cls.root / "sample" / "project.json"), STAMP)
        cls.before = cls.root / "before"
        export_all(document, cls.before)
        # One edit, made in the object rows and nowhere else: the note that gives the supply
        # duct its level changes from BOD=+2600 to BOD=+1800.
        edited = copy.deepcopy(document)
        changed = 0
        for obj in edited["objects"]:
            for geom in obj["geom"]:
                if geom["type"] == "text" and b"BOD=+2600" in base64.b64decode(geom["blob"]):
                    geom["blob"] = base64.b64encode(b"DUCT 600x400 BOD=+1800").decode("ascii")
                    changed += 1
        cls.changed = changed
        cls.edited_file = cls.root / "edited" / "project-model.json"
        write_document(edited, cls.edited_file)
        cls.after = cls.root / "after"
        export_from_document(cls.edited_file, cls.after)
        cls.edited = edited

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_the_edit_was_one_object(self):
        self.assertEqual(self.changed, 1)

    def test_the_element_followed_the_object(self):
        before = json.loads((self.before / "project-model.json").read_text(encoding="utf-8"))
        after = json.loads((self.after / "project-model.json").read_text(encoding="utf-8"))
        z = lambda doc: next(e["z0"] for e in doc["elements"] if e["id"] == "mech-L01:duct:10B")
        self.assertEqual(z(before), 2600.0)
        self.assertEqual(z(after), 1800.0)

    def test_the_report_and_the_bcf_follow_the_document(self):
        report = json.loads((self.after / "report.json").read_text(encoding="utf-8"))
        model = model_of(load_document(self.after / "project-model.json"))
        self.assertEqual([i["id"] for i in report["issues"]], [i["id"] for i in run_checks(model, model["rules"])])
        self.assertEqual(len(report["issues"]), 13)  # was 15
        self.assertEqual(topic_count(self.after / "issues.bcfzip"), 13)
        self.assertEqual(topic_count(self.before / "issues.bcfzip"), 15)

    def test_the_ifc_follows_the_document(self):
        self.assertIn("1800", (self.after / "model.ifc").read_text(encoding="ascii"))
        self.assertIn("2600", (self.before / "model.ifc").read_text(encoding="ascii"))

    def test_the_viewer_and_the_obj_follow_the_document(self):
        self.assertNotEqual((self.before / "viewer.html").read_bytes(), (self.after / "viewer.html").read_bytes())
        self.assertIn("1800", (self.after / "viewer.html").read_text(encoding="utf-8"))
        self.assertNotEqual((self.before / "model.obj").read_bytes(), (self.after / "model.obj").read_bytes())

    def test_the_dxf_follows_the_document(self):
        self.assertNotEqual((self.before / "model.dxf").read_bytes(), (self.after / "model.dxf").read_bytes())

    def test_the_glb_follows_the_document(self):
        self.assertNotEqual((self.before / "model.glb").read_bytes(), (self.after / "model.glb").read_bytes())


class OneFaceMoved(unittest.TestCase):
    """A wall whose two faces no longer pair is named, not lost in silence."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        make_sample.main(cls.root / "sample")
        document = build_document(load_project(cls.root / "sample" / "project.json"), STAMP)
        cls.before = cls.root / "before"
        export_all(document, cls.before)
        wall = next(e for e in document["elements"] if e["category"] == "wall"
                    and e["props"]["start"] == [0.0, 0.0] and e["props"]["end"] == [12000.0, 0.0])
        cls.wall_id, cls.object_ids = wall["id"], wall["object_ids"]
        edited = copy.deepcopy(document)
        moved = 0
        for obj in edited["objects"]:
            if obj["id"] == cls.object_ids[0]:  # one face only, moved 1000 mm in y
                values = contract.unblob(obj["geom"][0]["blob"])
                count = int(values[0])
                for k in range(count):  # [count, closed, x, y, z, ...]: y is at 3 + 3k
                    values[3 + 3 * k] += 1000.0
                obj["geom"][0]["blob"] = contract.blob(values)
                moved += 1
        cls.moved = moved
        cls.edited_file = cls.root / "edited" / "project-model.json"
        write_document(edited, cls.edited_file)
        cls.after = cls.root / "after"
        cls.result = export_from_document(cls.edited_file, cls.after)
        cls.after_document = load_document(cls.after / "project-model.json")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_one_face_was_moved(self):
        self.assertEqual(self.moved, 1)

    def test_the_wall_is_not_invented(self):
        ids = {e["id"] for e in self.after_document["elements"]}
        self.assertNotIn(self.wall_id, ids)  # the pairing rule is not bent to keep it

    def test_the_loss_is_named_with_its_objects_and_its_reason(self):
        lost = {item["id"]: item for item in self.after_document["derivation"]["lost"]}
        self.assertIn(self.wall_id, lost)
        self.assertEqual(lost[self.wall_id]["objects"], self.object_ids)
        self.assertIn("no longer within the wall thickness range", lost[self.wall_id]["reason"])

    def test_the_ledger_and_the_report_carry_it(self):
        self.assertIn(self.wall_id, self.result["ledger"]["derivation"]["lost_ids"])
        notes = json.loads((self.after / "report.json").read_text(encoding="utf-8"))["notes"]
        self.assertTrue(any(self.wall_id in note for note in notes), notes)

    def test_the_objects_are_still_there(self):
        ids = {o["id"] for o in self.after_document["objects"]}
        self.assertTrue(set(self.object_ids) <= ids)  # nothing was deleted to make the model tidy


if __name__ == "__main__":
    unittest.main()
