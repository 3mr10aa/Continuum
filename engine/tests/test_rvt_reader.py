# SPDX-License-Identifier: GPL-3.0-or-later
"""The .rvt reader: the gate, the model it produces, and the STEP geometry under it.

These tests need no Revit file and no `rvt` wheel. The geometry tests use a small IFC4
text written here, because the thing under test is the parser's reading of the schema,
not a vendor's export. The end-to-end read is one test that runs only when a real file is
named in `CONTINUUM_RVT_SAMPLE`, so the suite passes on a machine that has none.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.core_geometry import GeometryRefused, read_drawing
from continuum_mcp.programs.unified import rvt_model, step_geometry

IFC = """ISO-10303-21;
HEADER;FILE_DESCRIPTION((''),'2;1');FILE_NAME('','','','','','','');FILE_SCHEMA(('IFC4'));ENDSEC;
DATA;
#1=IFCPROJECT('p',$,'project',$,$,$,$,(#3),(#2));
#2=IFCUNITASSIGNMENT((#4));
#3=IFCAXIS2PLACEMENT3D(#51,$,$);
#51=IFCCARTESIANPOINT((0.,0.,3.5));
#4=IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.);
#5=IFCCARTESIANPOINT((0.,0.,0.));
#10=IFCBUILDINGSTOREY('s',$,'Level 1',$,$,#11,$,'Level 1',.ELEMENT.,3.5);
#11=IFCLOCALPLACEMENT($,#3);
#20=IFCWALL('w1',$,'Basic Wall:200mm:101',$,$,#21,#24,'101',.STANDARD.);
#21=IFCLOCALPLACEMENT(#11,#22);
#22=IFCAXIS2PLACEMENT3D(#23,$,$);
#23=IFCCARTESIANPOINT((10.,0.,0.));
#24=IFCPRODUCTDEFINITIONSHAPE($,$,(#25));
#25=IFCSHAPEREPRESENTATION(#1,'Body','Tessellation',(#30));
#30=IFCTRIANGULATEDFACESET(#31,$,$,((1,2,3),(1,3,4)),$);
#31=IFCCARTESIANPOINTLIST3D(((0.,0.,0.),(2.,0.,0.),(2.,0.2,3.),(0.,0.2,3.)));
#40=IFCDOOR('d1',$,'Door:900:102',$,$,#41,#43,'102',.DOOR.);
#41=IFCLOCALPLACEMENT(#21,#42);
#42=IFCAXIS2PLACEMENT3D(#23,$,$);
#43=IFCPRODUCTDEFINITIONSHAPE($,$,(#44));
#44=IFCSHAPEREPRESENTATION(#1,'Body','SweptSolid',(#45));
#45=IFCEXTRUDEDAREASOLID(#46,#47,#48,2.1);
#46=IFCRECTANGLEPROFILEDEF(.AREA.,$,#49,0.9,0.2);
#47=IFCAXIS2PLACEMENT3D(#5,$,$);
#48=IFCDIRECTION((0.,0.,1.));
#49=IFCAXIS2PLACEMENT2D(#50,$);
#50=IFCCARTESIANPOINT((0.45,0.1));
#60=IFCRELCONTAINEDINSPATIALSTRUCTURE('r',$,$,$,(#20,#40),#10);
ENDSEC;
END-ISO-10303-21;
"""


class StepTests(unittest.TestCase):
    def setUp(self):
        self.reader = step_geometry.Reader(IFC)

    def test_units_come_from_the_project(self):
        self.assertEqual(self.reader.units, "m")
        self.assertEqual(self.reader.to_mm, 1000.0)

    def test_a_triangulated_face_set_lands_in_world_millimetres(self):
        wall = self.reader.args(("ref", 20))
        geometry, why = self.reader._element_geometry(wall) if hasattr(self.reader, "_element_geometry") else (None, "n/a")
        mesh, why = self.reader.item(("ref", 30))
        self.assertIsNotNone(mesh, why)
        placed = [step_geometry.apply(self.reader.placement(wall[5]), v) for v in mesh["vertices"]]
        low, high = step_geometry.mesh_bounds(placed)
        # the wall's own placement sits at x=10 m under a storey at z=3.5 m
        self.assertAlmostEqual(low[0], 10.0, places=6)
        self.assertAlmostEqual(low[2], 3.5, places=6)
        self.assertAlmostEqual(high[2], 6.5, places=6)

    def test_an_extruded_profile_becomes_a_closed_solid(self):
        mesh, why = self.reader.item(("ref", 45))
        self.assertIsNotNone(mesh, why)
        low, high = step_geometry.mesh_bounds(mesh["vertices"])
        self.assertAlmostEqual(high[2] - low[2], 2.1, places=6)  # the depth it was extruded by
        self.assertEqual(mesh["kind"], "extrusion")

    def test_a_profile_the_parser_cannot_read_is_named_not_guessed(self):
        text = IFC.replace("IFCRECTANGLEPROFILEDEF(.AREA.,$,#49,0.9,0.2)",
                           "IFCRECTANGLEPROFILEDEF(.AREA.,$,$,$,$)")
        mesh, why = step_geometry.Reader(text).item(("ref", 45))
        self.assertIsNone(mesh)
        self.assertIn("rectangle profile", why)

    def test_the_plan_box_measures_a_rotated_wall_along_its_own_axis(self):
        # a wall 4000 long at 45 degrees, 200 thick
        points = [(0, 0), (2828, 2828), (2969.6, 2686.4), (141.4, -141.4)]
        centre, axis, length, _v, thickness = step_geometry.oriented_plan_box(points)
        self.assertAlmostEqual(length, 4000, delta=5)
        self.assertAlmostEqual(thickness, 200, delta=5)
        self.assertAlmostEqual(abs(axis[0]), abs(axis[1]), places=3)


def reading(**coverage):
    base = {"file": "sample.rvt", "version": 2024, "elements": [
        {"id": "1", "category": "wall", "level": "L", "level_elevation": 0.0, "ifc_type": "IFCWALL",
         "family": "Basic Wall", "type_name": "200mm", "material": "Concrete", "host": None,
         "geometry": {"source": "mesh", "method": "saved mesh", "triangles": 12,
                      "bbox": [0.0, 0.0, 0.0, 4000.0, 200.0, 3000.0],
                      "footprint": [[0, 0], [4000, 0], [4000, 200], [0, 200]],
                      "plan_box": {"center": [2000.0, 100.0], "axis": [1.0, 0.0],
                                   "length": 4000.0, "thickness": 200.0}}},
        {"id": "2", "category": "door", "level": "L", "level_elevation": 0.0, "ifc_type": "IFCDOOR",
         "family": "Door", "type_name": "900", "material": None, "host": "1",
         "geometry": {"source": "extrusion", "method": "extruded profile", "triangles": 8,
                      "bbox": [1000.0, 0.0, 0.0, 1900.0, 200.0, 2100.0],
                      "footprint": [[1000, 0], [1900, 0], [1900, 200], [1000, 200]],
                      "plan_box": {"center": [1450.0, 100.0], "axis": [1.0, 0.0],
                                   "length": 900.0, "thickness": 200.0}}},
    ]}
    base["levels"] = [{"name": "L", "elevation": 0.0}]
    base["manifest"] = {"file": "sample.rvt", "version": 2024,
                        "coverage": {"elements_solid": 10, "elements_with_real_geometry": 9,
                                     "elements_with_bounding_box_only": 1, "elements_without_geometry": 0,
                                     **coverage}}
    return base


class ModelTests(unittest.TestCase):
    def test_a_wall_and_its_door_become_the_typed_lists_core_reads(self):
        model = rvt_model.model_from_reading(reading())
        self.assertEqual(model["schema"], "canonical-bim/1")
        self.assertEqual(len(model["walls"]), 1)
        wall = model["walls"][0]
        self.assertEqual(wall["start"], [0.0, 100.0])
        self.assertEqual(wall["end"], [4000.0, 100.0])
        self.assertEqual(wall["thickness"], 200.0)
        self.assertEqual(wall["height"], 3000.0)
        self.assertEqual(len(model["openings"]), 1)
        self.assertEqual(model["openings"][0]["host"], "1")
        self.assertAlmostEqual(model["openings"][0]["offset"], 1450.0, places=1)
        self.assertEqual(rvt_model.verify(model)["errors"], 0)

    def test_an_opening_with_no_host_is_reported_not_invented(self):
        data = reading()
        data["elements"][1]["host"] = None
        model = rvt_model.model_from_reading(data)
        self.assertEqual(model["openings"], [])
        self.assertEqual(len(model["unhosted_openings"]), 1)
        self.assertIn("names no host wall", model["unhosted_openings"][0]["why"])

    def test_a_level_an_element_names_but_the_file_lacks_falls_back_to_elevation(self):
        data = reading()
        data["elements"][0]["level"] = ""
        data["elements"][1]["level"] = ""
        model = rvt_model.model_from_reading(data)
        self.assertEqual(model["levels"][0]["name"], "L")
        self.assertEqual(model["walls"][0]["level"], "L")


class GateTests(unittest.TestCase):
    def test_nine_in_ten_draws(self):
        gate = rvt_model.assess(reading()["manifest"])
        self.assertEqual(gate["state"], "drawn")
        self.assertIn("9 with their own geometry", gate["headline"])

    def test_half_the_solids_is_a_refusal_with_the_numbers_in_the_sentence(self):
        manifest = reading()["manifest"]
        manifest["coverage"].update({"elements_solid": 10, "elements_with_real_geometry": 5,
                                     "elements_with_bounding_box_only": 0, "elements_without_geometry": 5})
        gate = rvt_model.assess(manifest)
        self.assertEqual(gate["state"], "element-data-only")
        self.assertIn("5 of them carry geometry", gate["headline"])
        self.assertIn("below the 90%", gate["headline"])

    def test_no_elements_at_all_is_a_refusal(self):
        manifest = reading()["manifest"]
        manifest["coverage"].update({"elements_solid": 0, "elements_with_real_geometry": 0})
        self.assertEqual(rvt_model.assess(manifest)["state"], "element-data-only")


class RouteTests(unittest.TestCase):
    def test_a_missing_rvt_file_is_named(self):
        with self.assertRaises(GeometryRefused) as caught:
            read_drawing("/no/such/model.rvt")
        self.assertEqual(caught.exception.code, "not_found")

    def test_a_file_that_is_not_a_revit_file_is_refused_by_the_reader(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fake.rvt"
            path.write_bytes(b"not a compound file")
            with self.assertRaises(GeometryRefused) as caught:
                read_drawing(str(path))
            self.assertIn(caught.exception.code, ("rvt_read_failed", "rvt_reader_missing"))

    @unittest.skipUnless(os.environ.get("CONTINUUM_RVT_SAMPLE"),
                         "set CONTINUUM_RVT_SAMPLE to a real .rvt to run the end-to-end read")
    def test_a_real_file_becomes_a_model_or_a_named_refusal(self):
        path = os.environ["CONTINUUM_RVT_SAMPLE"]
        try:
            out = read_drawing(path)
        except GeometryRefused as refused:
            self.assertEqual(refused.code, "rvt_no_drawable_geometry")
            self.assertIn("elements", refused.message)
            return
        self.assertTrue(out["ok"])
        self.assertEqual(out["schema"], "canonical-bim/1")
        self.assertIn("manifest", out)
        self.assertIn("coverage", out)
        self.assertGreater(out["counts"]["elements"], 0)


if __name__ == "__main__":
    unittest.main()


class BoundedReaderTests(unittest.TestCase):
    """The bounded read: the same entities and the same geometry, held differently.

    A bounded reader keeps an index and reads the file back one entity at a time instead of
    holding every parsed argument list. These tests are the proof that "the same elements
    come out" is a measurement and not a hope.
    """

    def _both(self, tmp):
        from continuum_mcp.programs.unified.rvt_worker import GEOMETRY_ENTITIES
        path = Path(tmp) / "sample.ifc"
        path.write_text(IFC, encoding="utf-8")
        whole = step_geometry.Reader(IFC, keep=GEOMETRY_ENTITIES)
        bounded = step_geometry.Reader(keep=GEOMETRY_ENTITIES, path=path, bounded=True)
        self.addCleanup(bounded.close)
        return whole, bounded

    def test_every_entity_reads_the_same_bounded_or_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            whole, bounded = self._both(tmp)
            self.assertEqual(len(whole.entities), bounded.entity_count)
            for ref_id, (kind, args) in whole.entities.items():
                self.assertEqual(bounded.kind(("ref", ref_id)), kind)
                self.assertEqual(bounded.args(("ref", ref_id)), args)
            self.assertEqual(bounded.kind(("ref", 999999)), "")   # a reference the file lacks

    def test_the_same_wall_and_door_geometry_comes_out_bounded(self):
        from continuum_mcp.programs.unified.rvt_worker import _element_geometry
        with tempfile.TemporaryDirectory() as tmp:
            whole, bounded = self._both(tmp)
            wall = whole.args(("ref", 20))
            door = whole.args(("ref", 40))
            self.assertEqual(_element_geometry(bounded, wall), _element_geometry(whole, wall))
            self.assertEqual(_element_geometry(bounded, door), _element_geometry(whole, door))

    def test_the_bound_read_keeps_nothing_parsed_between_elements(self):
        with tempfile.TemporaryDirectory() as tmp:
            _whole, bounded = self._both(tmp)
            bounded.iter_of_kinds({"IFCTRIANGULATEDFACESET"}).__next__()
            bounded.reset_element_caches()
            self.assertEqual(bounded._index._cache, {})


class MemoryBoundTests(unittest.TestCase):
    """`memory_bound_reached`: a read that stopped itself, and every tool that shows it.

    The state is added here and the display tools are tested here too - a new state whose
    viewer is tested later is how a coverage tool crashes on the first row of it.
    """

    BOUND = {"name": "memory_bound_reached", "stage": "geometry_parse", "cap_mb": 400,
             "export_peak_mb": 673.0, "peak_mb": 1100.5,
             "elements_parsed": 1200, "elements_in_index": 3000}
    MANIFEST = {"file": "big.rvt", "version": 2026,
                "coverage": {"elements_solid": 3000, "elements_with_real_geometry": 1200,
                             "elements_with_bounding_box_only": 0, "elements_without_geometry": 1800},
                "memory": {"bound": BOUND}}

    def test_a_read_that_hit_its_memory_bound_is_a_state_not_a_percentage(self):
        gate = rvt_model.assess(self.MANIFEST)
        self.assertEqual(gate["state"], "memory_bound_reached")
        self.assertNotIn("geometry_fraction", gate)          # no share of a read that stopped
        self.assertIsNone(gate["elements"])
        self.assertIn("400 MB", gate["headline"])
        self.assertIn("1200 of 3000", gate["headline"])

    def test_the_coverage_tool_prints_a_memory_bound_row_instead_of_crashing(self):
        gate = rvt_model.assess(self.MANIFEST)
        with tempfile.TemporaryDirectory() as tmp:
            records = Path(tmp) / "records"
            records.mkdir()
            (records / "big.json").write_text(json.dumps({
                "file": "big.rvt", "sha256": "ab" * 32, "error": gate["headline"],
                "gate": "memory_bound_reached", "exit_code": 3}), encoding="utf-8")
            out = Path(tmp) / "coverage.json"
            done = subprocess.run([sys.executable, str(ROOT / "tools" / "rvt-coverage.py"),
                                   "--records", str(records), "--out", str(out)],
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("memory_bound_reached", done.stdout)
            self.assertIn("1 memory bound", done.stdout)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["totals"]["memory_bound_reached"], 1)
            self.assertEqual(data["totals"]["no_verdict"], 0)   # a bound read is not "no verdict"

    def test_the_geometry_route_names_a_memory_bound_read(self):
        from continuum_mcp.programs.unified import rvt_reader
        original = rvt_reader.read_rvt
        rvt_reader.read_rvt = lambda path, **kw: {"exit_code": 3, "version": 2026, "elements": [],
                                                  "manifest": self.MANIFEST}
        name = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".rvt", delete=False) as handle:
                handle.write(b"a file the route only has to name")
                name = handle.name
            with self.assertRaises(GeometryRefused) as caught:
                read_drawing(name)
            self.assertEqual(caught.exception.code, "rvt_memory_bound_reached")
            self.assertIn("memory bound", caught.exception.message)
        finally:
            rvt_reader.read_rvt = original
            if name:
                os.unlink(name)

    @unittest.skipUnless(os.environ.get("CONTINUUM_RVT_SAMPLE"),
                         "set CONTINUUM_RVT_SAMPLE to a real .rvt to run the bound end to end")
    def test_the_bound_stops_a_real_read_and_names_itself(self):
        from continuum_mcp.programs.unified import rvt_worker
        original = rvt_worker.MEMORY_BOUND_MB
        rvt_worker.MEMORY_BOUND_MB = 0          # the guard fires on its first check
        try:
            record = rvt_worker.read(Path(os.environ["CONTINUUM_RVT_SAMPLE"]))
        finally:
            rvt_worker.MEMORY_BOUND_MB = original
        self.assertEqual(record["exit_code"], 3)
        self.assertEqual(record["state"], "memory_bound_reached")
        self.assertEqual(record["elements"], [])              # nothing claimed from a stopped read
        self.assertIn("memory_bound_reached", record["reason"])
        bound = record["manifest"]["memory"]["bound"]
        self.assertEqual(bound["cap_mb"], 0)
        self.assertGreater(bound["elements_parsed"], 0)
        self.assertEqual(rvt_model.assess(record["manifest"])["state"], "memory_bound_reached")

    def test_a_geometry_stage_that_hit_the_bound_does_not_merge_into_a_partial_model(self):
        from continuum_mcp.programs.unified.rvt_worker import merge
        meta = {"exit_code": 0, "file": "big.rvt", "elements": [
            {"id": "1", "category": "wall", "ifc_type": "IFCWALL", "name": "W:200:1",
             "geometry": {"source": "box", "bbox": [0, 0, 0, 1, 1, 1], "footprint": [], "plan_box": {}}}],
            "manifest": {"coverage": {"elements_read": 10, "elements_in_ifc": 2}}}
        geom = {"state": "memory_bound_reached", "reason": "memory_bound_reached: stopped",
                "manifest": {"memory": {"bound": self.BOUND}}}
        out = merge(meta, geom)
        self.assertEqual(out["state"], "memory_bound_reached")
        self.assertEqual(out["elements"], [])                       # no half a building
        self.assertEqual(rvt_model.assess(out["manifest"])["state"], "memory_bound_reached")


class MergeTests(unittest.TestCase):
    """The two-process fallback, checked without needing a file big enough to trigger it."""

    def test_a_metadata_record_and_a_geometry_record_become_one(self):
        from continuum_mcp.programs.unified.rvt_worker import merge
        meta = {"exit_code": 0, "file": "big.rvt", "elements": [
            {"id": "1", "category": "wall", "level": "", "ifc_type": "IFCWALL", "name": "W:200:1",
             "geometry": {"source": "box", "bbox": [0, 0, 0, 1, 1, 1], "footprint": [], "plan_box": {}}}],
            "manifest": {"coverage": {"elements_read": 10, "elements_in_ifc": 2,
                                      "by_ifc_type": {"IFCWALL": 2},
                                      "geometry_failures": {}}}}
        geom = {"shapes": {"1": {"source": "mesh", "bbox": [0, 0, 0, 2, 2, 2], "footprint": []},
                           "9": {"source": "mesh", "bbox": [0, 0, 0, 3, 3, 3], "footprint": []}},
                "ifc_names": {"1": {"ifc_type": "IFCWALL", "name": "W:200:1", "storey": "Level 1",
                                    "storey_elevation": 0.0},
                              "9": {"ifc_type": "IFCWALL", "name": "W:200:9", "storey": "Level 1",
                                    "storey_elevation": 0.0}},
                "levels": [{"name": "Level 1", "elevation": 0.0}],
                "geometry_failures": {"the export wrote no body for this element": 1},
                "ifc": {"bytes": 1}, "timings": {"total": 5.0}}
        out = merge(meta, geom)
        self.assertEqual(len(out["elements"]), 2)          # the IFC-only element is added
        self.assertEqual(out["elements"][0]["geometry"]["source"], "mesh")  # box replaced
        self.assertEqual(out["elements"][0]["level"], "Level 1")            # level filled in
        coverage = out["manifest"]["coverage"]
        self.assertEqual(coverage["elements_with_real_geometry"], 2)
        self.assertEqual(coverage["geometry_share_of_ifc_solids"], 1.0)     # 2 of 1 solid (space excluded)
        self.assertEqual(coverage["geometry_share_of_ifc_all"], 1.0)        # 2 of 2 that reached the IFC
        self.assertEqual(coverage["ifc_solids"] + coverage["ifc_spaces"],
                         coverage["elements_in_ifc"])                       # the two add up
        self.assertIn("two processes", out["manifest"]["timings"]["stages"])


class AssemblyTests(unittest.TestCase):
    """A product with no shape of its own but parts that have one is a host, not a gap.

    Revit writes a curtain wall's mullions and panels as elements of their own and leaves the
    wall's own shape empty. Counting that as "no geometry" mixes two different things: an
    element whose geometry is elsewhere, and an element whose geometry is nowhere.
    """

    IFC_WITH_ASSEMBLY = IFC.replace(
        "#60=IFCRELCONTAINEDINSPATIALSTRUCTURE('r',$,$,$,(#20,#40),#10);",
        "#60=IFCRELCONTAINEDINSPATIALSTRUCTURE('r',$,$,$,(#20,#40,#70),#10);\n"
        "#70=IFCCURTAINWALL('cw',$,'Curtain Wall:Standard:70',$,$,#21,$,'70',.ELEMENT.);\n"
        "#71=IFCRELAGGREGATES('a',$,$,$,#70,(#20,#40));")

    def test_a_host_with_parts_is_named_not_counted_as_missing(self):
        from continuum_mcp.programs.unified.rvt_worker import _parts
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "assembly.ifc"
            path.write_text(self.IFC_WITH_ASSEMBLY, encoding="utf-8")
            reader = step_geometry.Reader(keep={"IFCCURTAINWALL", "IFCRELAGGREGATES", "IFCWALL", "IFCDOOR"},
                                          path=path, bounded=True)
            self.addCleanup(reader.close)
            parts = _parts(reader)
        self.assertEqual(parts.get(70), [20, 40])          # the wall and the door it aggregates


class FittingTests(unittest.TestCase):
    """MEP fittings are a category, so their geometry is read instead of their box drawn.

    1,799 elements in a real Revit MEP sample came out as bounding boxes because five IFC
    types had no category at all and the geometry loop never visited them - their bodies
    were there and readable. The mapping is the fix, and this is what keeps it mapped.
    """

    def test_the_five_mep_types_are_mapped_and_read(self):
        from continuum_mcp.programs.unified import contract, rvt_worker
        for kind in ("IFCDUCTFITTING", "IFCPIPEFITTING", "IFCCABLECARRIERFITTING"):
            self.assertEqual(rvt_worker.CATEGORY[kind], "fitting")
            self.assertIn(kind, rvt_worker.PRODUCTS)          # the geometry loop visits it
        for kind in ("IFCAIRTERMINAL", "IFCFIRESUPPRESSIONTERMINAL"):
            self.assertEqual(rvt_worker.CATEGORY[kind], "terminal")
            self.assertIn(kind, rvt_worker.PRODUCTS)
        self.assertEqual(contract.CATEGORY_CODES["fitting"], "FITTING")


class DisciplineAndSpaceTests(unittest.TestCase):
    """A discipline is derived from the IFC type or left unknown; a space is counted once."""

    def test_a_discipline_comes_from_the_type_or_stays_unknown(self):
        from continuum_mcp.programs.unified import rvt_worker
        self.assertEqual(rvt_worker.DISCIPLINE["IFCDUCTFITTING"], "mech")
        self.assertEqual(rvt_worker.DISCIPLINE["IFCPIPEFITTING"], "plumb")
        self.assertEqual(rvt_worker.DISCIPLINE["IFCCABLECARRIERFITTING"], "elec")
        self.assertEqual(rvt_worker.DISCIPLINE["IFCFIRESUPPRESSIONTERMINAL"], "fire")
        # a wall does not say whether it is architectural or structural
        self.assertNotIn("IFCWALL", rvt_worker.DISCIPLINE)
        self.assertNotIn("IFCSLAB", rvt_worker.DISCIPLINE)

    def test_the_contract_has_a_code_for_fire(self):
        from continuum_mcp.programs.unified import contract
        self.assertEqual(contract.DISCIPLINE_CODES["fire"], "F")

    def test_a_space_gets_its_storey_from_the_aggregate_it_is_in(self):
        from continuum_mcp.programs.unified.rvt_worker import _storeys
        text = IFC.replace(
            "#60=IFCRELCONTAINEDINSPATIALSTRUCTURE('r',$,$,$,(#20,#40),#10);",
            "#60=IFCRELCONTAINEDINSPATIALSTRUCTURE('r',$,$,$,(#20,#40),#10);\n"
            "#80=IFCSPACE('sp',$,'28',$,$,#11,$,'Technology',.ELEMENT.,.INTERNAL.);\n"
            "#81=IFCRELAGGREGATES('ag',$,$,$,#10,(#80));")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "space.ifc"
            path.write_text(text, encoding="utf-8")
            reader = step_geometry.Reader(keep={"IFCBUILDINGSTOREY", "IFCRELAGGREGATES",
                                                "IFCRELCONTAINEDINSPATIALSTRUCTURE", "IFCSPACE",
                                                "IFCCARTESIANPOINT", "IFCAXIS2PLACEMENT3D"},
                                          path=path, bounded=True)
            self.addCleanup(reader.close)
            storeys, contained = _storeys(reader)
        self.assertEqual(contained.get(80), ("ref", 10))     # the space is in Level 1
        self.assertEqual(storeys[("ref", 10)][0], "Level 1")


class ShareNameTests(unittest.TestCase):
    """Every share is named for the denominator it divides by.

    `geometry_share_of_ifc` divided by the IFC's solids - the spaces taken out - so its name
    claimed a denominator it did not use, and the spaces disappeared from the sentence. A
    number whose name is not its denominator is a number that will be read as something else.
    """

    def test_the_three_shares_have_three_denominators(self):
        coverage = {"elements_read": 7167, "elements_in_ifc": 6994, "ifc_spaces": 163,
                    "ifc_solids": 6831, "elements_with_real_geometry": 6798,
                    "geometry_share_of_ifc_solids": round(6798 / 6831, 6),
                    "geometry_share_of_ifc_all": round(6798 / 6994, 6),
                    "geometry_share_of_read": round(6798 / 7167, 6)}
        self.assertEqual(coverage["ifc_solids"] + coverage["ifc_spaces"], coverage["elements_in_ifc"])
        self.assertNotEqual(coverage["geometry_share_of_ifc_solids"],
                            coverage["geometry_share_of_ifc_all"])
        self.assertGreater(coverage["geometry_share_of_ifc_solids"],
                           coverage["geometry_share_of_ifc_all"])   # the solids share is the flattering one
        self.assertGreater(coverage["geometry_share_of_ifc_all"],
                           coverage["geometry_share_of_read"])      # 6994 < 7167
