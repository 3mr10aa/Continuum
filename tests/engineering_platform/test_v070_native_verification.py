import json
import math
import sqlite3
import sys
import threading
import zipfile
from pathlib import Path

import pytest

from continuum_mcp.engineering_platform.adapters.opencascade import OpenCascadeAdapter, probe_opencascade
from continuum_mcp.engineering_platform.adapters.ifc_services import validate_bcf_package, probe_ifc_services
from continuum_mcp.engineering_platform.core.benchmark_suite import (
    ExternalJSONSolver, euler_bernoulli_cantilever_case, run_benchmark,
)
from continuum_mcp.engineering_platform.core.solver_framework import SolverResult
from continuum_mcp.engineering_platform.core.geometric_roundtrip import (
    MeshSnapshot, mesh_fingerprint, compare_mesh_roundtrip,
)
from continuum_mcp.engineering_platform.core.persistent_evidence import PersistentEvidenceLedger


def test_opencascade_real_brep_boolean_and_step_roundtrip(tmp_path):
    adapter = OpenCascadeAdapter()
    left = adapter.make_box(10, 10, 10)
    right = adapter.make_box(10, 10, 10, origin=(5, 0, 0))
    fused = adapter.boolean("fuse", left, right)
    cut = adapter.boolean("cut", left, right)
    common = adapter.boolean("common", left, right)
    assert adapter.inspect(left).valid
    assert adapter.inspect(left).linear_unit == "mm"
    assert adapter.inspect(left).volume == pytest.approx(1000.0, rel=1e-9)
    assert adapter.inspect(fused).volume == pytest.approx(1500.0, rel=1e-8)
    assert adapter.inspect(cut).volume == pytest.approx(500.0, rel=1e-8)
    assert adapter.inspect(common).volume == pytest.approx(500.0, rel=1e-8)
    step = tmp_path / "box.step"
    written = adapter.write_step(left, step)
    restored = adapter.read_step(step)
    report = adapter.inspect(restored)
    assert written["bytes"] > 0
    assert written["linear_unit"] == "mm"
    assert written["step_unit_declaration_verified"] is True
    assert report.valid
    assert report.volume == pytest.approx(1000.0, rel=1e-8)
    assert report.faces == 6


def test_opencascade_rejects_bad_dimensions_and_unknown_boolean():
    adapter = OpenCascadeAdapter()
    with pytest.raises(ValueError):
        OpenCascadeAdapter(linear_unit="m")
    with pytest.raises(ValueError):
        adapter.make_box(1, 0, 1)
    with pytest.raises(ValueError):
        adapter.boolean("intersect", adapter.make_box(1, 1, 1), adapter.make_box(1, 1, 1))
    assert probe_opencascade()["available"] is True


def test_bcf_package_structure_and_missing_viewpoint(tmp_path):
    good = tmp_path / "good.bcfzip"
    with zipfile.ZipFile(good, "w") as z:
        z.writestr("bcf.version", '<Version VersionId="3.0"/>')
        z.writestr("topic-1/markup.bcf", '<Markup><Viewpoints><ViewPoint>viewpoint.bcfv</ViewPoint></Viewpoints></Markup>')
        z.writestr("topic-1/viewpoint.bcfv", '<VisualizationInfo/>')
    result = validate_bcf_package(good)
    assert result["passed"] is True
    assert result["version"] == "3.0"
    bad = tmp_path / "bad.bcfzip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("bcf.version", '<Version VersionId="3.0"/>')
        z.writestr("topic-1/markup.bcf", '<Markup><Viewpoints><ViewPoint>missing.bcfv</ViewPoint></Viewpoints></Markup>')
    result = validate_bcf_package(bad)
    assert result["passed"] is False
    assert any("missing BCF topic reference" in e for e in result["errors"])


def test_bcf_rejects_unsafe_paths_and_corrupt_archive(tmp_path):
    archive = tmp_path / "unsafe.bcfzip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("../escape.txt", "x")
        z.writestr("bcf.version", '<Version VersionId="3.0"/>')
    assert validate_bcf_package(archive)["passed"] is False
    assert probe_ifc_services()["ifcopenshell_available"] is False


def test_analytic_solver_benchmark_passes_and_units_fail_closed():
    case = euler_bernoulli_cantilever_case(youngs_modulus=200e9, second_moment=8e-6, length=4.0,
                                           tip_load=12000.0, tolerance=1e-10)
    def candidate(c):
        return SolverResult(dict(c.reference_values), c.units, {"method": "test solver"}, "candidate")
    result = run_benchmark(case, candidate)
    assert result["passed"] is True
    def wrong_units(c):
        return SolverResult(dict(c.reference_values), "mm-N", {}, "wrong-units")
    assert run_benchmark(case, wrong_units)["status"] == "unit_mismatch"


def test_external_json_solver_uses_no_shell_and_parses_contract():
    code = ("import sys,json; d=json.load(sys.stdin); "
            "print(json.dumps({'solver':'external-fixture','units':d['units'],"
            "'values':d['reference_values'],'converged':True,'diagnostics':{'fixture':True}}))")
    case = euler_bernoulli_cantilever_case(youngs_modulus=210e9, second_moment=1e-5, length=3.0,
                                           tip_load=5000.0)
    solver = ExternalJSONSolver([sys.executable, "-c", code])
    result = run_benchmark(case, solver)
    assert result["passed"] is True
    assert result["candidate"]["solver"] == "external-fixture"


def cube_mesh(units="m", delta=0.0):
    vertices = ((0,0,0),(1,0,0),(1,1,0),(0,1,0),(0,0,1),(1,0,1),(1,1,1+delta),(0,1,1))
    faces = ((0,2,1),(0,3,2),(4,5,6),(4,6,7),(0,1,5),(0,5,4),
             (1,2,6),(1,6,5),(2,3,7),(2,7,6),(3,0,4),(3,4,7))
    return MeshSnapshot(vertices, faces, units, "fixture-mesh")


def test_mesh_fingerprint_is_order_independent_and_roundtrip_tolerance_applies():
    mesh = cube_mesh()
    reordered = MeshSnapshot(mesh.vertices, tuple(reversed(mesh.faces)), "m", "roundtrip")
    assert mesh_fingerprint(mesh)["sha256"] == mesh_fingerprint(reordered)["sha256"]
    changed = cube_mesh(delta=0.0005)
    assert compare_mesh_roundtrip(mesh, changed, tolerance=0.001)["passed"] is True
    assert compare_mesh_roundtrip(mesh, changed, tolerance=0.0001)["passed"] is False


def test_mesh_roundtrip_rejects_unit_mismatch_and_degenerate_faces():
    a = cube_mesh("m")
    b = cube_mesh("mm")
    assert compare_mesh_roundtrip(a, b, tolerance=1)["status"] == "unit_mismatch"
    invalid = MeshSnapshot(((0,0,0),(1,0,0),(2,0,0)), ((0,1,2),), "m", "bad")
    with pytest.raises(ValueError, match="degenerate"):
        mesh_fingerprint(invalid)


def test_persistent_ledger_survives_reopen_and_prevents_accidental_update_delete(tmp_path):
    db = tmp_path / "evidence.sqlite"
    ledger = PersistentEvidenceLedger(db)
    first = ledger.append("model.imported", "wall-1", {"ifc_class": "IfcWall", "source": "plan.ifc"})
    second = ledger.append("quantity.reviewed", "wall-1", {"volume_m3": 1.25}, source_digest="a"*64)
    assert second["previous_hash"] == first["event_hash"]
    assert PersistentEvidenceLedger(db).verify()["valid"] is True
    conn = sqlite3.connect(db)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE evidence_events SET subject_id='tampered' WHERE sequence=0")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM evidence_events WHERE sequence=0")
    conn.close()


def test_persistent_ledger_concurrent_writers_and_atomic_batch(tmp_path):
    db = tmp_path / "concurrent.sqlite"
    ledger = PersistentEvidenceLedger(db)
    errors = []
    def writer(index):
        try:
            local = PersistentEvidenceLedger(db)
            for j in range(8):
                local.append("measurement", f"sensor-{index}", {"sample": j})
        except Exception as exc:
            errors.append(exc)
    threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
    for thread in threads: thread.start()
    for thread in threads: thread.join()
    assert not errors
    assert ledger.verify()["events"] == 32
    with pytest.raises(ValueError):
        ledger.append_batch([{"event_type":"ok", "subject_id":"a", "payload":{}},
                             {"event_type":"", "subject_id":"b", "payload":{}}])
    assert ledger.verify()["events"] == 32
    batch = ledger.append_batch([{"event_type":"a", "subject_id":"s", "payload":{"x":1}},
                                 {"event_type":"b", "subject_id":"s", "payload":{"x":2}}])
    assert len(batch) == 2
    assert ledger.verify()["events"] == 34


def test_persistent_ledger_detects_direct_database_tampering(tmp_path):
    db = tmp_path / "tamper.sqlite"
    ledger = PersistentEvidenceLedger(db)
    ledger.append("fact", "element-1", {"value": 4})
    conn = sqlite3.connect(db)
    conn.execute("DROP TRIGGER evidence_no_update")
    conn.execute("UPDATE evidence_events SET subject_id='changed' WHERE sequence=0")
    conn.commit(); conn.close()
    report = ledger.verify()
    assert report["valid"] is False
    assert report["failed_sequence"] == 0


def test_mesh_roundtrip_rejects_changed_face_connectivity_even_if_vertices_match():
    a = cube_mesh()
    # Preserve all vertices and face count but alter one triangle's connectivity.
    changed_faces = list(a.faces)
    changed_faces[0] = (0, 1, 3)
    changed_faces[1] = (1, 2, 3)
    b = MeshSnapshot(a.vertices, tuple(changed_faces), "m", "altered-topology")
    report = compare_mesh_roundtrip(a, b, tolerance=0.0)
    assert report["same_topology_counts"] is True
    assert report["same_face_connectivity"] is False
    assert report["passed"] is False


def test_ifc_cobie_extract_preserves_unknowns_as_blank_and_reports_them(tmp_path):
    from types import SimpleNamespace
    from continuum_mcp.engineering_platform.adapters.ifc_services import IfcNativeServices
    class Element:
        GlobalId = "2abc"
        Name = "Wall 01"
        Description = "Test wall"
        Tag = "W-01"
        IsTypedBy = []
        ContainedInStructure = []
        def is_a(self): return "IfcWall"
    class Model:
        def by_type(self, name): return [Element()] if name == "IfcElement" else []
    service = object.__new__(IfcNativeServices)
    service.element_util = SimpleNamespace(get_psets=lambda element, should_inherit=True: {})
    output = tmp_path / "Component.csv"
    report = service.export_cobie_component_extract(Model(), output)
    assert report["components"] == 1
    assert report["cobie_conformance"] == "not_claimed"
    content = output.read_text(encoding="utf-8-sig")
    assert "Wall 01" in content and "2abc" in content
    assert report["missing_values_by_column"]["CreatedBy"] == 1


def test_ifctester_cli_bridge_invocation_is_explicit_and_reported(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from continuum_mcp.engineering_platform.adapters.ifc_services import IfcNativeServices
    import continuum_mcp.engineering_platform.adapters.ifc_services as ifc_services_module
    model = tmp_path / "model.ifc"; model.write_text("IFC fixture")
    ids = tmp_path / "requirements.ids"; ids.write_text("IDS fixture")
    service = object.__new__(IfcNativeServices)
    calls = []
    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout="IDS checks passed", stderr="")
    monkeypatch.setattr(ifc_services_module.subprocess, "run", fake_run)
    report = service.validate_ids(model, ids, report_path=tmp_path / "ids.html")
    assert report["passed"] is True
    assert calls[0][0][1:3] == ["-m", "ifctester"]
    assert calls[0][1].get("shell", False) is False
    assert report["report_created"] is False  # the mocked CLI did not write it


def test_persistent_ledger_backup_is_consistent_and_verifiable(tmp_path):
    source = tmp_path / "source.sqlite"
    backup = tmp_path / "backups" / "evidence.sqlite"
    ledger = PersistentEvidenceLedger(source)
    ledger.append("asset.created", "asset-9", {"name": "Pump"})
    result = ledger.backup_to(backup)
    assert result["passed"] is True
    assert result["bytes"] > 0
    assert len(result["sha256"]) == 64
    assert PersistentEvidenceLedger(backup).events()[0]["subject_id"] == "asset-9"


def test_persistent_evidence_hmac_signatures_verify_with_key_and_fail_with_wrong_key(tmp_path):
    db = tmp_path / "signed.sqlite"
    key = b"continuum-test-signing-key-material-32bytes+"
    ledger = PersistentEvidenceLedger(db, signing_key=key, signing_key_id="test-key-v1")
    ledger.append("approval.recorded", "beam-1", {"reviewer": "engineer-1", "decision": "approved"})
    assert ledger.verify()["signature_status"] == "verified"
    assert PersistentEvidenceLedger(db).verify()["signature_status"] == "not_checked"
    wrong = PersistentEvidenceLedger(db, signing_key=b"x" * 40, signing_key_id="test-key-v1")
    assert wrong.verify()["valid"] is False
    assert wrong.verify()["reason"] == "HMAC signature mismatch"


def test_signed_evidence_backup_preserves_verifiable_signatures(tmp_path):
    key = b"backup-signing-key-material-at-least-32bytes"
    ledger = PersistentEvidenceLedger(tmp_path / "signed.sqlite", signing_key=key, signing_key_id="backup-key")
    ledger.append("source.registered", "dwg-1", {"sha256": "a" * 64})
    report = ledger.backup_to(tmp_path / "backup.sqlite")
    assert report["passed"] is True
    assert report["verification"]["signature_status"] == "verified"


def test_cantilever_fem_candidate_matches_independent_closed_form_reference():
    from continuum_mcp.engineering_platform.core.benchmark_suite import solve_cantilever_beam_fem
    case = euler_bernoulli_cantilever_case(youngs_modulus=200e9, second_moment=8e-6,
                                           length=4.0, tip_load=12000.0, tolerance=1e-8)
    for element_count in (1, 2, 4, 8):
        result = run_benchmark(case, lambda _: solve_cantilever_beam_fem(
            youngs_modulus=200e9, second_moment=8e-6, length=4.0,
            tip_load=12000.0, elements=element_count))
        assert result["passed"] is True
        assert result["candidate"]["diagnostics"]["free_dof_residual_max"] < 1e-6


def test_cantilever_fem_rejects_invalid_model_inputs():
    from continuum_mcp.engineering_platform.core.benchmark_suite import solve_cantilever_beam_fem
    with pytest.raises(ValueError):
        solve_cantilever_beam_fem(youngs_modulus=1, second_moment=1, length=0, tip_load=1)
    with pytest.raises(ValueError):
        solve_cantilever_beam_fem(youngs_modulus=1, second_moment=1, length=1, tip_load=1, elements=0)


def test_opencascade_shape_fix_returns_valid_shape_and_report():
    adapter = OpenCascadeAdapter()
    source = adapter.make_box(7, 8, 9)
    healed, report = adapter.heal(source)
    assert report == {"valid": True, "fix_performed": True}
    assert adapter.inspect(healed).volume == pytest.approx(504.0, rel=1e-9)


def test_bcf_archive_resource_limits_fail_before_decompression(tmp_path):
    archive = tmp_path / "large-logical-size.bcfzip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("bcf.version", '<Version VersionId="3.0"/>')
        z.writestr("topic/markup.bcf", "x" * 10000)
    result = validate_bcf_package(archive, max_total_uncompressed_bytes=1000)
    assert result["passed"] is False
    assert result["status"] == "resource_limit_exceeded"


def test_mesh_roundtrip_handles_vertex_reordering_with_face_reindexing():
    a = cube_mesh()
    permutation = (6, 2, 0, 4, 7, 1, 5, 3)  # new-index -> old-index
    old_to_new = {old: new for new, old in enumerate(permutation)}
    vertices = tuple(a.vertices[old] for old in permutation)
    faces = tuple(tuple(old_to_new[i] for i in face) for face in a.faces)
    b = MeshSnapshot(vertices, faces, "m", "reordered-mesh")
    report = compare_mesh_roundtrip(a, b, tolerance=0.0)
    assert report["passed"] is True
    assert report["same_face_connectivity"] is True


def test_external_solver_timeout_is_enforced():
    import time
    case = euler_bernoulli_cantilever_case(youngs_modulus=200e9, second_moment=8e-6,
                                           length=4.0, tip_load=12000.0)
    solver = ExternalJSONSolver([sys.executable, "-c", "import time; time.sleep(0.2)"], timeout_seconds=0.03)
    with pytest.raises(TimeoutError):
        solver(case)


def test_bcf_windows_style_path_traversal_is_rejected(tmp_path):
    archive = tmp_path / "winpath.bcf"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("bcf.version", '<Version VersionId="3.0"/>')
        z.writestr(r"..\\..\\outside.txt", "x")
    report = validate_bcf_package(archive)
    assert report["passed"] is False
    assert any("unsafe archive path" in issue for issue in report["errors"])
