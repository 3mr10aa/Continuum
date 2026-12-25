# SPDX-License-Identifier: GPL-3.0-or-later
"""Run:  python -B -m unittest discover -s tests -v   (standard library only)"""
import http.server
import importlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent  # the package folder, wherever it lives
if HERE.name == "unified_bim":  # standalone project
    PKG, SYSROOT = "unified_bim", HERE.parent
else:  # inside Continuum: engine/continuum_mcp/programs/unified
    PKG, SYSROOT = "continuum_mcp.programs.unified", HERE.parents[2]
sys.path.insert(0, str(SYSROOT))
sys.path.insert(0, str(HERE / "examples"))


def load(name):
    return importlib.import_module(f"{PKG}.{name}")


import make_sample  # noqa: E402
g = load("geometry")
run_agent = load("agent").run_agent
run_checks = load("checks").run_checks
DxfError, read_dxf = load("dxf_reader").DxfError, load("dxf_reader").read_dxf
ifc_guid, write_ifc = load("export_ifc").ifc_guid, load("export_ifc").write_ifc
write_bcf = load("export_bcf").write_bcf
write_viewer = load("export_viewer").write_viewer
GatewayError, Hub = load("gateway").GatewayError, load("gateway").Hub
_model = load("model")
build_model, load_project = _model.build_model, _model.load_project
parse_annotation, to_canonical_bim1 = _model.parse_annotation, _model.to_canonical_bim1
build_report, to_markdown = load("report").build_report, load("report").to_markdown
_server = load("server")
Workspace, call_tool, describe_tools = _server.Workspace, _server.call_tool, _server.describe_tools
export_all, handle = _server.export_all, _server.handle

IFC_ATTRIBUTES = {  # IFC4 attribute counts for every entity the writer emits
    "IFCPROJECT": 9, "IFCSITE": 14, "IFCBUILDING": 12, "IFCBUILDINGSTOREY": 10, "IFCSPACE": 11,
    "IFCWALL": 9, "IFCCOLUMN": 9, "IFCBEAM": 9, "IFCSLAB": 9, "IFCPIPESEGMENT": 9, "IFCDUCTSEGMENT": 9,
    "IFCCABLECARRIERSEGMENT": 9, "IFCDOOR": 13, "IFCWINDOW": 13, "IFCOPENINGELEMENT": 9,
    "IFCRELAGGREGATES": 6, "IFCRELCONTAINEDINSPATIALSTRUCTURE": 6, "IFCRELVOIDSELEMENT": 6,
    "IFCRELFILLSELEMENT": 6, "IFCRELDEFINESBYPROPERTIES": 6, "IFCPROPERTYSET": 5,
    "IFCPROPERTYSINGLEVALUE": 4, "IFCPRODUCTDEFINITIONSHAPE": 3, "IFCSHAPEREPRESENTATION": 4,
    "IFCEXTRUDEDAREASOLID": 4, "IFCARBITRARYCLOSEDPROFILEDEF": 3, "IFCCIRCLEPROFILEDEF": 4,
    "IFCAXIS2PLACEMENT2D": 2, "IFCAXIS2PLACEMENT3D": 3, "IFCLOCALPLACEMENT": 2,
    "IFCGEOMETRICREPRESENTATIONCONTEXT": 6, "IFCSIUNIT": 4, "IFCCARTESIANPOINT": 1, "IFCDIRECTION": 1,
    "IFCPOLYLINE": 1, "IFCUNITASSIGNMENT": 1}


def top_level_args(text):
    """Split STEP arguments on commas that are outside quotes and brackets."""
    args, depth, quoted, current, i = [], 0, False, "", 0
    while i < len(text):
        ch = text[i]
        if quoted:
            current += ch
            if ch == "'":
                if text[i + 1:i + 2] == "'":
                    current += "'"
                    i += 1
                else:
                    quoted = False
        elif ch == "'":
            quoted, current = True, current + ch
        elif ch == "(":
            depth, current = depth + 1, current + ch
        elif ch == ")":
            depth, current = depth - 1, current + ch
        elif ch == "," and depth == 0:
            args.append(current)
            current = ""
        else:
            current += ch
        i += 1
    args.append(current)
    return args


def write_dxf(path, entities=(), blocks=(), insunits=4):
    d = make_sample.Dxf(insunits)
    for name, content in blocks:
        d.block(name, content)
    d.entities = list(entities)
    d.save(path)


class Sample(unittest.TestCase):
    """The seeded drawings: every planted defect must be found, and nothing else may appear."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.folder = Path(cls.tmp.name) / "sample"
        make_sample.main(cls.folder)
        cls.project = load_project(cls.folder / "project.json")
        cls.model = build_model(cls.project)
        cls.issues = run_checks(cls.model, cls.project["rules"])
        cls.report = build_report(cls.model, cls.issues, None, "2026-01-01")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def rules(self):
        out = {}
        for i in self.issues:
            out[i["rule"]] = out.get(i["rule"], 0) + 1
        return out

    def test_recognition_counts(self):
        count = {}
        for e in self.model["elements"]:
            key = (e["level"], e["category"], e["discipline"])
            count[key] = count.get(key, 0) + 1
        self.assertEqual(count[("L01", "wall", "arch")], 5)  # 4 outer + 1 interior bridged over the door
        self.assertEqual(count[("L01", "door", "arch")], 1)
        self.assertEqual(count[("L01", "window", "arch")], 2)
        self.assertEqual(count[("L01", "column", "struct")], 6)
        self.assertEqual(count[("L02", "column", "struct")], 6)
        self.assertEqual(count[("L01", "beam", "struct")], 2)
        self.assertEqual(count[("L01", "duct", "mech")], 2)
        self.assertEqual(count[("L01", "pipe", "plumb")], 2)
        self.assertEqual(count[("L01", "tray", "elec")], 1)
        self.assertEqual(count[("L01", "space", "arch")], 2)
        self.assertEqual({gr["label"] for gr in self.model["grids"]}, {"A", "B", "C", "1", "2"})

    def test_walls_are_exact(self):
        walls = {tuple(map(tuple, (w["props"]["start"], w["props"]["end"]))): w["props"]["thickness"]
                 for w in self.model["elements"] if w["category"] == "wall"}
        self.assertEqual(walls[((0.0, 0.0), (12000.0, 0.0))], 200.0)
        self.assertEqual(walls[((6000.0, 0.0), (6000.0, 8000.0))], 150.0)

    def test_door_and_windows_are_hosted(self):
        wall = {w["id"]: w for w in self.model["elements"] if w["category"] == "wall"}
        for e in self.model["elements"]:
            if e["category"] in ("door", "window"):
                self.assertIn(e["props"]["host"], wall, e["id"])
        door = next(e for e in self.model["elements"] if e["category"] == "door")
        self.assertAlmostEqual(door["props"]["offset"], 2450.0, delta=1)
        self.assertEqual(door["props"]["width"], 900.0)

    def test_every_seeded_defect_is_found(self):
        self.assertEqual(self.rules(), {
            "COLUMN_DISCONTINUOUS": 1, "ARCH_STRUCT_COLUMN_MISMATCH": 1, "BEAM_END_UNSUPPORTED": 1,
            "MEP_VS_BEAM": 4, "MEP_VS_MEP": 2, "MEP_THROUGH_WALL": 3, "MEP_ACROSS_OPENING": 1,
            "LOW_HEADROOM": 2})

    def test_nothing_else_is_reported(self):
        for forbidden in ("DUPLICATE", "COLUMN_OVERLAP", "OPENING_NO_HOST", "FILES_MISALIGNED",
                          "OPENING_BLOCKED", "DOOR_OBSTRUCTED", "CLEARANCE", "MEP_IN_SLAB"):
            self.assertNotIn(forbidden, self.rules())

    def test_assumption_flags(self):
        by_rule = {}
        for i in self.issues:
            by_rule.setdefault(i["rule"], []).append(i)
        self.assertTrue(all(not i["depends_on_assumption"] for i in by_rule["COLUMN_DISCONTINUOUS"]))
        beams = by_rule["MEP_VS_BEAM"]
        # The beam's own depth and soffit are assumed (drawn as two faces, no section given),
        # so every clash against it rests on an assumption, even the one with the sized duct.
        self.assertEqual(sum(i["depends_on_assumption"] for i in beams), 4)

    def test_locations_use_grid_references(self):
        discontinuous = next(i for i in self.issues if i["rule"] == "COLUMN_DISCONTINUOUS")
        self.assertEqual(discontinuous["level"], "L02")
        self.assertEqual(discontinuous["location"][:2], [7000, 8000])
        self.assertTrue(discontinuous["grid"])

    def test_deterministic(self):
        again = run_checks(build_model(load_project(self.folder / "project.json")), self.project["rules"])
        self.assertEqual([i["id"] for i in again], [i["id"] for i in self.issues])
        (Path(self.tmp.name) / "one").mkdir(exist_ok=True); (Path(self.tmp.name) / "two").mkdir(exist_ok=True)
        a, b = Path(self.tmp.name) / "one" / "m.ifc", Path(self.tmp.name) / "two" / "m.ifc"
        write_ifc(self.model, a)
        write_ifc(build_model(load_project(self.folder / "project.json")), b)
        self.assertEqual(a.read_bytes(), b.read_bytes())

    def test_issue_numbers_survive_a_revision(self):
        fixed = Path(self.tmp.name) / "fixed"
        make_sample.main(fixed)
        d = make_sample.Dxf()
        make_sample.grids(d)
        for x, y in make_sample.COLUMNS[:-1]:
            d.rect("S-COLUMN", x - 150, y - 150, x + 150, y + 150)
        d.save(fixed / "struct_L02.dxf")  # the lone column is gone
        model2 = build_model(load_project(fixed / "project.json"))
        issues2 = run_checks(model2)
        report2 = build_report(model2, issues2, self.report, "later")
        gone = next(i["id"] for i in self.issues if i["rule"] == "COLUMN_DISCONTINUOUS")
        self.assertEqual([i["id"] for i in report2["resolved"]], [gone])
        self.assertTrue(all(i["status"] == "مستمرة" for i in report2["issues"]))
        self.assertIn("اتحلت 1", to_markdown(report2))

    def test_report_is_fixed_shape(self):
        text = to_markdown(self.report)
        headings = re.findall(r"^## (\d)\.", text, re.M)
        self.assertEqual(headings, ["1", "2", "3", "4", "5", "6", "7"])
        self.assertIn("مش تصميم إنشائي", text)

    def test_quantities_subtract_openings(self):
        wall = self.report["quantities"]["wall"]
        gross = sum(abs(g.area(e["footprint"])) / 1e6 * (e["z1"] - e["z0"]) / 1000
                    for e in self.model["elements"] if e["category"] == "wall")
        self.assertLess(wall["volume_m3"], gross)
        self.assertEqual(wall["count"], 5)
        self.assertAlmostEqual(wall["length_m"], 12 * 2 + 8 * 2 + 8, places=2)

    def test_canonical_export_levels(self):
        full = to_canonical_bim1(self.model)
        l2 = to_canonical_bim1(self.model, "L02")
        self.assertEqual(full["schema"], "canonical-bim/1")
        self.assertEqual(len(full["columns"]), 12)  # architectural references are not counted twice
        self.assertEqual((len(l2["levels"]), len(l2["columns"]), len(l2["walls"])), (1, 6, 0))

    def test_ifc_is_structurally_valid(self):
        path = Path(self.tmp.name) / "m.ifc"
        info = write_ifc(self.model, path)
        text = path.read_text(encoding="ascii")
        self.assertTrue(text.startswith("ISO-10303-21;"))
        self.assertIn("FILE_SCHEMA(('IFC4'));", text)
        rows = re.findall(r"^#(\d+)=([A-Z0-9]+)\((.*)\);$", text, re.M)
        ids = {int(n) for n, _, _ in rows}
        self.assertEqual(len(rows), info["instances"])
        self.assertEqual(ids, set(range(1, len(rows) + 1)))
        for number, name, body in rows:
            for ref in re.findall(r"#(\d+)", re.sub(r"'(?:[^']|'')*'", "''", body)):
                self.assertIn(int(ref), ids, f"#{number} {name} points at missing #{ref}")
            if name in IFC_ATTRIBUTES:
                self.assertEqual(len(top_level_args(body)), IFC_ATTRIBUTES[name], f"{name} #{number}")
            else:
                self.assertTrue(name in {"IFCRELAGGREGATES"} or name.startswith("IFC"), name)
        guids = [top_level_args(b)[0] for _, n, b in rows if n in ("IFCWALL", "IFCCOLUMN", "IFCDOOR")]
        self.assertEqual(len(guids), len(set(guids)))
        for guid in guids:
            self.assertRegex(guid, r"^'[0-3][0-9A-Za-z_$]{21}'$")
        counts = {}
        for _, n, _ in rows:
            counts[n] = counts.get(n, 0) + 1
        self.assertEqual(counts["IFCWALL"], 5)
        self.assertEqual(counts["IFCDOOR"], 1)
        self.assertEqual(counts["IFCRELVOIDSELEMENT"], 3)
        self.assertEqual(counts["IFCBUILDINGSTOREY"], 2)

    def test_ifc_arabic_text_is_encoded(self):
        path = Path(self.tmp.name) / "ar.ifc"
        model = json.loads(json.dumps(self.model))
        model["project"]["name"] = "مشروع 'تجريبي'"
        write_ifc(model, path)
        text = path.read_text(encoding="ascii")  # pure ASCII or this raises
        self.assertIn("\\X2\\", text)
        self.assertIn("''", text)

    def test_ifc_guid_is_stable(self):
        self.assertEqual(ifc_guid("a"), ifc_guid("a"))
        self.assertNotEqual(ifc_guid("a"), ifc_guid("b"))

    def test_bcf_package(self):
        path = Path(self.tmp.name) / "i.bcfzip"
        write_bcf(self.report["issues"], path)
        with zipfile.ZipFile(path) as z:
            self.assertIn("2.1", z.read("bcf.version").decode())
            topics = [n for n in z.namelist() if n.endswith("markup.bcf")]
            self.assertEqual(len(topics), len(self.report["issues"]))
            for name in z.namelist():
                ET.fromstring(z.read(name))  # every part is well-formed XML
            view = ET.fromstring(z.read(topics[0].replace("markup.bcf", "viewpoint.bcfv")))
            self.assertIsNotNone(view.find(".//PerspectiveCamera"))

    def test_viewer_cannot_be_broken_by_drawing_text(self):
        model = json.loads(json.dumps(self.model))
        model["elements"][0]["id"] = "x</script><script>alert(1)</script>"
        path = Path(self.tmp.name) / "v.html"
        write_viewer(model, self.issues, path)
        html = path.read_text(encoding="utf-8")
        self.assertEqual(html.count("</script>"), 1)
        self.assertNotIn("<script>alert", html)

    def test_export_all_writes_every_file(self):
        out = Path(self.tmp.name) / "out"
        document = load("contract").build_document(self.project, "2026-01-01T00:00:00")
        result = export_all(document, out)
        self.assertEqual(set(result["files"]), {
            "project-model.json", "report.json", "report.md", "model.ifc", "model.obj", "viewer.html",
            "issues.bcfzip", "model.dxf", "model.glb", "model.dxf.manifest.json", "model.glb.manifest.json",
            # added on purpose: the 2D sheet that needs no AutoCAD (export_svg.py)
            "model.svg", "model.svg.manifest.json"})


class Reader(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def read(self, entities, blocks=(), insunits=4):
        write_dxf(self.dir / "t.dxf", entities, blocks, insunits)
        return read_dxf(self.dir / "t.dxf")

    def test_inches_become_millimetres(self):
        d = self.read([[(0, "LINE"), (8, "L"), (10, 0), (20, 0), (11, 10), (21, 0)]], insunits=1)
        self.assertEqual(d["entities"][0]["pts"][1], (254.0, 0.0))
        self.assertFalse(d["units_assumed"])

    def test_missing_units_are_flagged(self):
        d = self.read([[(0, "LINE"), (8, "L"), (10, 0), (20, 0), (11, 10), (21, 0)]], insunits=0)
        self.assertTrue(d["units_assumed"])

    def test_bulge_makes_a_half_circle(self):
        d = self.read([[(0, "LWPOLYLINE"), (8, "L"), (90, 2), (70, 0), (10, 0), (20, 0), (42, 1),
                        (10, 100), (20, 0)]])
        pts = d["entities"][0]["pts"]
        self.assertGreater(len(pts), 6)
        for x, y in pts[1:-1]:
            self.assertAlmostEqual(math.dist((x, y), (50, 0)), 50, places=4)
            self.assertLess(y, 0)

    def test_nested_blocks_with_scale_and_rotation(self):
        inner = [[(0, "LINE"), (8, "0"), (10, 0), (20, 0), (11, 100), (21, 0)]]
        outer = [[(0, "INSERT"), (8, "0"), (2, "INNER"), (10, 50), (20, 0), (41, 2), (42, 2), (50, 90)]]
        d = self.read([[(0, "INSERT"), (5, "AA"), (8, "L"), (2, "OUTER"), (10, 1000), (20, 1000)]],
                      blocks=[("INNER", inner), ("OUTER", outer)])
        line = next(e for e in d["entities"] if e["type"] == "line")
        (x0, y0), (x1, y1) = line["pts"]
        self.assertAlmostEqual(x0, 1050, places=6); self.assertAlmostEqual(y0, 1000, places=6)
        self.assertAlmostEqual(x1, 1050, places=6); self.assertAlmostEqual(y1, 1200, places=6)
        self.assertEqual(line["layer"], "L")  # layer 0 inside a block takes the insert's layer

    def test_unsupported_are_counted_not_dropped(self):
        d = self.read([[(0, "LINE"), (8, "L"), (10, 0), (20, 0), (11, 1), (21, 1)],
                       [(0, "HATCH"), (8, "L")], [(0, "HATCH"), (8, "L")], [(0, "DIMENSION"), (8, "L")]])
        # A hatch is read now: it is counted as a hatch, not as an unsupported record. A hatch
        # with no boundary contributes no primitive, and that is what the hatch counters say.
        self.assertEqual(d["unsupported"], {"DIMENSION": 1})
        # The hatch counters carry more than three keys now - what the pattern produced, what
        # stayed on the sheet, and the region of every fill - so the test reads the decision
        # instead of comparing a dict that grows every time the record learns something.
        hatch = d["hatch"]
        self.assertEqual(hatch["boundaries"], 0)
        self.assertEqual(hatch["lines_generated"], 0)
        self.assertEqual(len(hatch["regions"]), 2, "a fill with no boundary keeps its region")
        self.assertTrue(all(r["lines"] == 0 for r in hatch["regions"]))
        self.assertEqual(d["read_by_kind"].get("HATCH"), 2)

    def test_a_handle_says_which_block_it_lives_in_and_no_two_share_a_name(self):
        """The name of a primitive is where it lives, and it belongs to one primitive.

        On the real sheet 18 fills inside 18 different blocks wore five names between them, so
        a name that two things answer to could not be picked, counted or hidden: whatever the
        lookup found, it was not the one the person meant. Every child name is built in one
        place now - child_handle - and this is the test that keeps it that way.
        """
        inner = [[(0, "LINE"), (8, "0"), (5, "AA"), (10, 0), (20, 0), (11, 1), (21, 1)]]
        outer = [[(0, "INSERT"), (8, "0"), (5, "BB"), (2, "INNER"), (10, 0), (20, 0)]]
        d = self.read([[(0, "INSERT"), (8, "L"), (5, "C1"), (2, "OUTER"), (10, 0), (20, 0)],
                       [(0, "INSERT"), (8, "L"), (5, "C2"), (2, "OUTER"), (10, 50), (20, 0)]],
                      blocks=[("INNER", inner), ("OUTER", outer)])
        handles = [e["handle"] for e in d["entities"]]
        self.assertEqual(len(handles), len(set(handles)), handles)
        self.assertIn("C1/BB/AA", handles)
        self.assertIn("C2/BB/AA", handles)

    def test_text_codes(self):
        d = self.read([[(0, "TEXT"), (8, "T"), (10, 0), (20, 0), (1, "%%c100 \\U+0627\\U+0644")]])
        self.assertEqual(d["entities"][0]["text"], "Ø100 ال")

    def test_binary_dxf_and_garbage_are_rejected(self):
        (self.dir / "b.dxf").write_bytes(b"AutoCAD Binary DXF\r\n\x1a\x00" + b"\x00" * 50)
        with self.assertRaises(DxfError):
            read_dxf(self.dir / "b.dxf")
        (self.dir / "g.dxf").write_text("hello\nworld\n")
        with self.assertRaises(DxfError):
            read_dxf(self.dir / "g.dxf")

    def test_dwg_without_converter_says_so(self):
        (self.dir / "x.dwg").write_bytes(b"AC1032" + b"\x00" * 20)
        env = os.environ.get("PATH")
        os.environ["PATH"] = ""
        try:
            with self.assertRaises(DxfError) as ctx:
                read_dxf(self.dir / "x.dwg")
        finally:
            os.environ["PATH"] = env
        self.assertIn("dwg2dxf", str(ctx.exception))

    def test_self_referencing_block_terminates(self):
        loop = [[(0, "INSERT"), (8, "0"), (2, "LOOP"), (10, 10), (20, 0)],
                [(0, "LINE"), (8, "0"), (10, 0), (20, 0), (11, 5), (21, 0)]]
        d = self.read([[(0, "INSERT"), (8, "L"), (2, "LOOP"), (10, 0), (20, 0)]], blocks=[("LOOP", loop)])
        self.assertLess(len(d["entities"]), 100)

    def test_annotation_parsing(self):
        self.assertEqual(parse_annotation("DUCT 600x400 BOD=+2600"), {"size": (600.0, 400.0), "z": ("bottom", 2600.0)})
        self.assertEqual(parse_annotation("DN150 CL=+2.8"), {"dia": 150.0, "z": ("center", 2800.0)})
        self.assertEqual(parse_annotation("صالة"), {})


class Pairing(unittest.TestCase):
    def test_spatial_index_matches_the_full_comparison(self):
        import random
        pair_segments = _model.pair_segments
        rng = random.Random(7)
        for trial in range(150):
            segments = []
            for k in range(rng.randint(4, 60)):
                angle = rng.choice([0, 0, 90, 90, 45, 30, rng.uniform(0, 180)])
                c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
                x, y, length = rng.uniform(0, 9000), rng.uniform(0, 9000), rng.uniform(150, 6000)
                if rng.random() < 0.6 and segments:  # often put a face next to an earlier one
                    (ax, ay), (bx, by), _ = rng.choice(segments)
                    d = math.dist((ax, ay), (bx, by)) or 1
                    nx, ny = -(by - ay) / d, (bx - ax) / d
                    gap = rng.choice([100, 150, 200, 300, 600, 900])
                    x, y, c, s = ax + nx * gap, ay + ny * gap, (bx - ax) / d, (by - ay) / d
                    length = rng.uniform(100, d * 1.2)
                segments.append(((x, y), (x + c * length, y + s * length), f"s{k}"))
            fast = pair_segments(segments, 75, 600)
            full = pair_segments(segments, 75, 600, _brute=True)
            self.assertEqual(fast[1], full[1], trial)
            self.assertEqual(len(fast[0]), len(full[0]), trial)
            for a, b in zip(fast[0], full[0]):
                self.assertEqual(a["handles"], b["handles"], trial)
                self.assertAlmostEqual(a["t"], b["t"], places=6)


class Geometry(unittest.TestCase):
    def test_overlap_and_distance(self):
        a = [(0, 0), (10, 0), (10, 10), (0, 10)]
        b = [(5, 5), (15, 5), (15, 15), (5, 15)]
        self.assertAlmostEqual(g.overlap_area(a, b), 25)
        self.assertAlmostEqual(g.polygon_distance(a, [(20, 0), (30, 0), (30, 10), (20, 10)]), 10)
        self.assertEqual(g.polygon_distance(a, b), 0.0)


class ProjectFile(unittest.TestCase):
    def test_paths_outside_the_workspace_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            root.mkdir()
            (root / "p.json").write_text(json.dumps({"drawings": [{"file": "../secret.dxf"}]}))
            with self.assertRaises(ValueError):
                load_project(root / "p.json", root=root)
            with self.assertRaises(ValueError):
                Workspace(root).path("../x")

    def test_duplicate_drawing_ids_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "p.json"
            drawing = {"file": "a.dxf", "discipline": "arch", "level": "L00"}
            p.write_text(json.dumps({"drawings": [drawing, drawing]}))
            with self.assertRaises(ValueError):
                load_project(p)

    def test_misaligned_drawing_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            make_sample.main(folder)
            project = json.loads((folder / "project.json").read_text(encoding="utf-8"))
            project["drawings"][2]["offset"] = [500000, 0]  # the mechanical sheet is 500 m away
            (folder / "project.json").write_text(json.dumps(project))
            model = build_model(load_project(folder / "project.json"))
            self.assertIn("FILES_MISALIGNED", {i["rule"] for i in run_checks(model)})


class McpServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        make_sample.main(cls.root / "sample")
        cls.space = Workspace(cls.root)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def rpc(self, method, params=None, id=1):
        return handle(self.space, {"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}})

    def test_protocol_basics(self):
        init = self.rpc("initialize", {"protocolVersion": "2025-11-25"})
        self.assertEqual(init["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(self.rpc("initialize", {"protocolVersion": "1999-01-01"})["result"]["protocolVersion"],
                         "2025-11-25")
        self.assertIsNone(handle(self.space, {"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertEqual(self.rpc("nope")["error"]["code"], -32601)

    def test_tool_list_and_annotations(self):
        tools = {t["name"]: t for t in self.rpc("tools/list")["result"]["tools"]}
        self.assertEqual(len(tools), 10)
        self.assertTrue(tools["unified_list_issues"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["unified_export"]["annotations"]["destructiveHint"])
        self.assertEqual(tools["unified_build_model"]["inputSchema"]["required"], ["project"])

    def call(self, name, arguments, id=2):
        r = self.rpc("tools/call", {"name": name, "arguments": arguments}, id)["result"]
        return r["isError"], r.get("structuredContent") or r["content"][0]["text"]

    def test_full_flow(self):
        err, out = self.call("unified_list_issues", {})
        self.assertTrue(err)  # no model yet: an answer, not a crash
        self.assertIn("unified_build_model", out)
        err, out = self.call("unified_build_model", {"project": "sample/project.json"})
        self.assertFalse(err)
        self.assertEqual(out["issues"], {"critical": 5, "major": 9, "minor": 1})
        err, out = self.call("unified_list_issues", {"severity": "critical", "limit": 2})
        self.assertEqual((out["total"], len(out["issues"])), (5, 2))
        err, element = self.call("unified_get_element", {"element_id": out["issues"][0]["elements"][0]})
        self.assertFalse(err)
        self.assertIn("source", element)
        err, out = self.call("unified_export", {"out_dir": "result"})
        self.assertFalse(err)
        self.assertTrue((self.root / "result" / "model.ifc").exists())

    def test_bad_input_is_an_error_result(self):
        for name, args in (("unified_build_model", {}), ("unified_build_model", {"project": 5}),
                           ("unified_build_model", {"project": "x", "extra": 1}),
                           ("unified_inspect_drawing", {"path": "../../etc/passwd"}),
                           ("unified_export", {"out_dir": "../escape"}), ("nope", {})):
            err, text = self.call(name, args)
            self.assertTrue(err, name)
        self.assertFalse((self.root.parent / "escape").exists())

    def test_stdio_process(self):
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(SYSROOT)}
        proc = subprocess.Popen([sys.executable, "-m", PKG, "serve", "--workspace", str(self.root)],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=SYSROOT, env=env)
        try:
            def ask(message):
                proc.stdin.write((json.dumps(message) + "\n").encode()); proc.stdin.flush()
                return json.loads(proc.stdout.readline())
            self.assertEqual(ask({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                  "params": {"protocolVersion": "2025-06-18"}})["result"]["serverInfo"]["name"],
                             "unified-bim")
            proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            proc.stdin.write(b"this is not json\n"); proc.stdin.flush()
            self.assertEqual(json.loads(proc.stdout.readline())["error"]["code"], -32700)
            reply = ask({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                         "params": {"name": "unified_inspect_drawing",
                                    "arguments": {"path": "sample/mech_L01.dxf"}}})
            self.assertEqual(reply["result"]["structuredContent"]["layers"]["M-DUCT"], 2)
        finally:
            proc.stdin.close()
            proc.wait(timeout=10)
            proc.stdout.close()


class Gateway(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Path(self.tmp.name) / "apps.json"
        os.environ["UNIFIED_TEST_SECRET"] = "hunter2"

    def tearDown(self):
        os.environ.pop("UNIFIED_TEST_SECRET", None)
        self.tmp.cleanup()

    def hub(self, **entry):
        base = {"enabled": True, "command": [sys.executable, str(HERE / "tests" / "fake_mcp_server.py")]}
        self.config.write_text(json.dumps({"apps": {"fake": {**base, **entry}}}))
        hub = Hub(self.config)
        self.addCleanup(hub.close)
        return hub

    def test_deny_by_default(self):
        hub = self.hub()
        listed = {t["name"]: t["allowed"] for t in hub.tools("fake")}
        self.assertEqual(listed, {"read_walls": False, "delete_everything": False, "move_wall": False})
        with self.assertRaises(GatewayError):
            hub.call("fake", "delete_everything", {})

    def test_allow_list_and_read_only_hint(self):
        hub = self.hub(allow_tools=["move_wall"], trust_read_only_hints=True)
        listed = {t["name"]: t["allowed"] for t in hub.tools("fake")}
        self.assertEqual(listed, {"read_walls": True, "delete_everything": False, "move_wall": True})
        out = hub.call("fake", "move_wall", {"id": "W1"})
        self.assertIn('"called": "move_wall"', out["content"][0]["text"])
        with self.assertRaises(GatewayError):
            hub.call("fake", "delete_everything", {})
        with self.assertRaises(GatewayError):
            hub.call("fake", "no_such_tool", {})

    def test_child_does_not_inherit_secrets(self):
        hub = self.hub(allow_tools=["read_walls"])
        text = hub.call("fake", "read_walls", {})["content"][0]["text"]
        self.assertIn('"secret_visible": false', text)

    def test_disabled_and_unknown_apps(self):
        hub = self.hub(enabled=False)
        with self.assertRaises(GatewayError):
            hub.tools("fake")
        with self.assertRaises(GatewayError):
            hub.tools("ghost")

    def test_missing_program_is_a_clear_error(self):
        hub = self.hub(command=["/no/such/program"], allow_tools=["x"])
        with self.assertRaises(GatewayError):
            hub.tools("fake")


class FakeModel(http.server.BaseHTTPRequestHandler):
    log = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeModel.log.append((self.headers.get("Authorization"), [t["function"]["name"] for t in body["tools"]],
                              len(body["messages"])))
        last = body["messages"][-1]
        if last["role"] == "user":
            message = {"role": "assistant", "content": None, "tool_calls": [
                {"id": "1", "type": "function", "function": {"name": "unified_build_model",
                 "arguments": json.dumps({"project": "sample/project.json"})}},
                {"id": "2", "type": "function", "function": {"name": "unified_export", "arguments": "{}"}}]}
        else:
            message = {"role": "assistant", "content": "done: " + " | ".join(
                m["content"][:120] for m in body["messages"] if m["role"] == "tool")}
        payload = json.dumps({"choices": [{"message": message}]}).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(payload))); self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


class Agent(unittest.TestCase):
    def test_offline_refuses_remote_endpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                run_agent("hi", Workspace(tmp), base_url="https://api.example.com/v1", model="m", offline=True)
            with self.assertRaises(ValueError):
                run_agent("hi", Workspace(tmp), base_url="http://api.example.com/v1", model="m", offline=False)

    def test_loop_runs_tools_and_withholds_writing_tools(self):
        server = http.server.HTTPServer(("127.0.0.1", 0), FakeModel)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                make_sample.main(Path(tmp) / "sample")
                FakeModel.log.clear()
                result = run_agent("check it", Workspace(tmp), base_url=f"http://127.0.0.1:{server.server_port}/v1",
                                   model="m", api_key="k", offline=True)
                offered = FakeModel.log[0][1]
                self.assertNotIn("unified_export", offered)
                self.assertIn("unified_build_model", offered)
                self.assertEqual(FakeModel.log[0][0], "Bearer k")
                self.assertEqual([(c["tool"], c["ok"]) for c in result["tool_calls"]],
                                 [("unified_build_model", True), ("unified_export", False)])
                self.assertIn("critical", result["answer"])
                self.assertFalse((Path(tmp) / "out").exists())
        finally:
            server.shutdown()
            server.server_close()


class Ordering(unittest.TestCase):
    def test_tool_descriptions_exist(self):
        with tempfile.TemporaryDirectory() as tmp:
            for tool in describe_tools(Workspace(tmp)):
                self.assertTrue(tool["description"], tool["name"])


if __name__ == "__main__":
    unittest.main()
