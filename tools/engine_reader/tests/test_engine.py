import json
from pathlib import Path

import ezdxf
import pytest

from continuum_engine.calibration import calibrate_scale
from continuum_engine.ingest.dxf_reader import read_dxf
from continuum_engine.models import Unit
from continuum_engine.pipeline import build_project
from continuum_engine.qa import validate_project
from continuum_engine.units import to_mm

ROOT = Path(__file__).resolve().parents[1]


def test_unit_conversion():
    assert to_mm(1, Unit.M) == 1000
    assert to_mm(1, Unit.IN) == pytest.approx(25.4)


def test_calibration():
    result = calibrate_scale(1000, 24500)
    assert result.mm_per_pixel == 24.5


def test_dxf_unknown_unit_is_rejected(tmp_path):
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 0
    file = tmp_path / "unitless.dxf"
    doc.saveas(file)
    with pytest.raises(ValueError, match="لا يحدد وحدة"):
        read_dxf(file)


def test_dxf_mm_read(tmp_path):
    doc = ezdxf.new()
    doc.units = ezdxf.units.MM
    doc.modelspace().add_line((0, 0), (1000, 0), dxfattribs={"layer": "WALL"})
    file = tmp_path / "test.dxf"
    doc.saveas(file)
    plan = read_dxf(file)
    assert len(plan.entities) == 1
    assert plan.entities[0].points[1][0] == pytest.approx(1000)


def test_synthetic_project_builds(tmp_path):
    project = json.loads((ROOT / "examples" / "synthetic_demo.json").read_text())
    result = build_project(project, tmp_path / "out")
    assert Path(result["glb"]).exists()
    assert Path(result["obj"]).exists()
    assert Path(result["acceptance_report"]).exists()
    assert result["acceptance_status"] == "GEOMETRY_CHECKS_PASSED"
    assert result["preflight_status"] == "STRUCTURE_VALID"
    assert result["qa_status"] in {"GEOMETRY_CHECKS_PASSED", "REVIEW_REQUIRED"}


def test_hall_template_stays_unresolved():
    project = json.loads((ROOT / "configs" / "multipurpose_hall_template.json").read_text())
    report = validate_project(project)
    assert report.status == "REJECTED"
    assert any(x.code == "UNRESOLVED_INPUT" for x in report.issues)


def test_fidelity_detects_deviation():
    from continuum_engine.fidelity import compare_project_geometry
    project = {
        "units": "mm", "fidelity_tolerance_mm": 2,
        "elements": [{"id": "w1", "type": "wall", "axis": [[0, 0], [1000, 0]],
                      "thickness_mm": 200, "height_mm": 3000}],
        "reference_geometry": {"elements": [{"id": "w1", "type": "wall",
                                               "axis": [[0, 0], [1000, 8]]}]}
    }
    issues, metrics = compare_project_geometry(project)
    assert metrics["elements"]["w1"]["hausdorff_distance_mm"] == pytest.approx(8)
    assert any(i.code == "GEOMETRIC_DEVIATION_EXCEEDED" for i in issues)


def test_insert_and_nested_insert_are_expanded(tmp_path):
    doc = ezdxf.new(setup=True)
    doc.units = ezdxf.units.MM
    inner = doc.blocks.new("INNER")
    inner.add_line((0, 0), (100, 0), dxfattribs={"layer": "0"})
    outer = doc.blocks.new("OUTER")
    outer.add_blockref("INNER", (10, 20), dxfattribs={"xscale": 2, "layer": "0"})
    doc.modelspace().add_blockref("OUTER", (1000, 500), dxfattribs={"rotation": 90, "layer": "WALLS"})
    path = tmp_path / "nested-insert.dxf"
    doc.saveas(path)

    plan = read_dxf(path)
    lines = [e for e in plan.entities if e.kind.value == "line"]
    assert len(lines) == 1
    assert lines[0].source.block_path == ["OUTER", "INNER"]
    assert lines[0].source.transform_chain
    # OUTER rotation is 90 degrees and inner insertion is offset by 10,20.
    assert lines[0].points[0] == pytest.approx([980, 510], abs=1e-6)
    assert lines[0].points[1] == pytest.approx([980, 710], abs=1e-6)
    assert lines[0].source.layer == "WALLS"


def test_dimension_is_retained_and_graphics_are_expanded(tmp_path):
    doc = ezdxf.new(setup=True)
    doc.units = ezdxf.units.MM
    dim = doc.modelspace().add_linear_dim(base=(0, 100), p1=(0, 0), p2=(500, 0))
    dim.render()
    path = tmp_path / "dimension.dxf"
    doc.saveas(path)

    plan = read_dxf(path)
    dimensions = [e for e in plan.entities if e.kind.value == "dimension"]
    assert len(dimensions) == 1
    assert dimensions[0].attributes["measurement_mm"] == pytest.approx(500)
    assert any(d.action == "DIMENSION_GRAPHICS_EXPANSION" for d in plan.decisions)
    assert len(plan.entities) > 1


def test_ascii_salvage_parser_recovers_entities_when_ezdxf_fails(tmp_path, monkeypatch):
    doc = ezdxf.new(setup=True)
    doc.units = ezdxf.units.MM
    block = doc.blocks.new("SYMBOL")
    block.add_line((0, 0), (100, 0))
    doc.modelspace().add_blockref("SYMBOL", (200, 300), dxfattribs={"layer": "WALLS"})
    path = tmp_path / "salvage.dxf"
    doc.saveas(path)

    def fail(*_args, **_kwargs):
        raise RuntimeError("forced parser failure for fallback test")
    monkeypatch.setattr(ezdxf, "readfile", fail)
    monkeypatch.setattr("continuum_engine.ingest.dxf_reader.recover.readfile", fail)
    plan = read_dxf(path)
    assert plan.metadata["parse_method"] == "continuum_ascii_salvage"
    assert len(plan.entities) == 1
    assert plan.entities[0].points[0] == pytest.approx([200, 300])
    assert plan.entities[0].points[1] == pytest.approx([300, 300])
    assert plan.warnings
    assert plan.entities[0].source.transform_chain
    assert plan.entities[0].source.transform_chain[0]["operation"] == "INSERT_AFFINE_TRANSFORM"
    insert_decisions = [d for d in plan.decisions if d.action == "BLOCK_INSERT_EXPANSION"]
    assert len(insert_decisions) == 1
    assert insert_decisions[0].after["expanded_entity_count"] == 1


def test_unitless_calibration_is_explicit_and_traced(tmp_path):
    doc = ezdxf.new(setup=True)
    doc.header["$INSUNITS"] = 0
    doc.modelspace().add_line((0, 0), (100, 0))
    path = tmp_path / "calibrated.dxf"
    doc.saveas(path)
    plan = read_dxf(path, calibration_mm_per_unit=2.5)
    assert plan.entities[0].points[1][0] == pytest.approx(250)
    assert plan.metadata["unit_source"] == "calibration_mm_per_unit"
    from continuum_engine.acceptance import validate_import
    assert validate_import(plan).status == "STRUCTURE_VALID"


def test_fidelity_reports_all_core_metrics_for_lines_and_polygons():
    from continuum_engine.fidelity import compare_project_geometry
    project = {
        "units": "mm", "fidelity_tolerance_mm": 1,
        "fidelity_line_corridor_mm": 100,
        "elements": [
            {"id": "wall-1", "type": "wall", "axis": [[0, 0], [1000, 0]],
             "thickness_mm": 100, "height_mm": 3000, "certainty": "observed"},
            {"id": "floor-1", "type": "floor", "polygon": [[0,0],[100,0],[100,100],[0,100]],
             "certainty": "observed"},
        ],
        "reference_geometry": {"elements": [
            {"id": "wall-1", "type": "wall", "axis": [[0, 0], [1000, 5]], "thickness_mm": 100},
            {"id": "floor-1", "type": "floor", "polygon": [[0,0],[100,0],[100,100],[0,100]]},
        ]}
    }
    issues, metrics = compare_project_geometry(project)
    wall = metrics["elements"]["wall-1"]
    floor = metrics["elements"]["floor-1"]
    assert wall["hausdorff_distance_mm"] == pytest.approx(5)
    assert wall["length_delta_mm"] > 0
    assert wall["area_delta_mm2"] is not None
    assert wall["intersection_over_union"] is not None
    assert wall["reference_corridor_width_mm"] == pytest.approx(100)
    assert wall["model_corridor_width_mm"] == pytest.approx(100)
    assert floor["intersection_over_union"] == pytest.approx(1.0)
    assert floor["area_delta_mm2"] == pytest.approx(0)


def test_approved_requires_human_provenance():
    from continuum_engine.models import Certainty, DecisionRecord
    with pytest.raises(ValueError, match="اعتماد بشري"):
        DecisionRecord("promote", Certainty.APPROVED, "auto")
    DecisionRecord("promote", Certainty.APPROVED, "human approval",
                   decision_id="D-1", approved_by="reviewer", approval_note="checked source")


def test_dxf_unknown_entities_are_not_silently_dropped(tmp_path):
    doc = ezdxf.new(setup=True)
    doc.units = ezdxf.units.MM
    # POINT is supported; add an entity type that this normalizer intentionally preserves as UNKNOWN.
    doc.modelspace().add_ray((0, 0), (1, 1))
    path = tmp_path / "unknown-entity.dxf"
    doc.saveas(path)
    plan = read_dxf(path)
    assert any(e.kind.value == "unknown" for e in plan.entities)
    assert any("لم يتم إسقاطه بصمت" in w for w in plan.warnings)


def test_dimension_graphics_survive_ascii_salvage(tmp_path, monkeypatch):
    doc = ezdxf.new(setup=True)
    doc.units = ezdxf.units.MM
    dim = doc.modelspace().add_linear_dim(base=(0, 100), p1=(0, 0), p2=(500, 0))
    dim.render()
    path = tmp_path / "dimension-salvage.dxf"
    doc.saveas(path)
    def fail(*_args, **_kwargs):
        raise RuntimeError("forced parser failure")
    monkeypatch.setattr(ezdxf, "readfile", fail)
    monkeypatch.setattr("continuum_engine.ingest.dxf_reader.recover.readfile", fail)
    plan = read_dxf(path)
    assert any(e.kind.value == "dimension" for e in plan.entities)
    assert len(plan.entities) > 1
    assert plan.metadata["parse_method"] == "continuum_ascii_salvage"
    assert any(d.action == "DIMENSION_GRAPHICS_EXPANSION" for d in plan.decisions)


def test_minsert_array_instances_are_expanded(tmp_path):
    doc = ezdxf.new(setup=True)
    doc.units = ezdxf.units.MM
    block = doc.blocks.new("ARRAY_MARK")
    block.add_line((0, 0), (10, 0))
    insert = doc.modelspace().add_blockref("ARRAY_MARK", (100, 200))
    insert.dxf.row_count = 2
    insert.dxf.column_count = 3
    insert.dxf.column_spacing = 50
    insert.dxf.row_spacing = 25
    path = tmp_path / "minsert.dxf"
    doc.saveas(path)
    plan = read_dxf(path)
    lines = [e for e in plan.entities if e.kind.value == "line"]
    assert len(lines) == 6


def test_rejected_preflight_still_writes_acceptance_report(tmp_path):
    project = {"project": {"name": "invalid"}, "units": "mm",
               "elements": [{"id": "wall-x", "type": "wall", "certainty": "assumed",
                             "axis": [[0, 0], [0, 0]], "thickness_mm": 0, "height_mm": 0}]}
    from continuum_engine.pipeline import build_project
    with pytest.raises(ValueError, match="acceptance-report"):
        build_project(project, tmp_path / "invalid-output")
    report = json.loads((tmp_path / "invalid-output" / "acceptance-report.json").read_text())
    assert report["status"] == "REJECTED"


def test_project_validator_rejects_malformed_records_without_crashing():
    report = validate_project({"units": "mm", "elements": [None, {"id": "x", "type": "floor",
                                          "certainty": "observed", "polygon": "not-a-polygon"}],
                               "unresolved": [None], "decision_log": "bad"})
    assert report.status == "REJECTED"
    assert any(i.code == "INVALID_ELEMENT_RECORD" for i in report.issues)
    assert any(i.code == "INVALID_FOOTPRINT_DATA" for i in report.issues)
