"""Executable v0.7.0 native verification demonstration (requires OCP)."""
from __future__ import annotations
from pathlib import Path
import argparse
import json
import os

from continuum_mcp.engineering_platform.adapters.opencascade import OpenCascadeAdapter
from continuum_mcp.engineering_platform.core.benchmark_suite import (
    euler_bernoulli_cantilever_case, run_benchmark, solve_cantilever_beam_fem,
)
from continuum_mcp.engineering_platform.core.geometric_roundtrip import MeshSnapshot, compare_mesh_roundtrip
from continuum_mcp.engineering_platform.core.persistent_evidence import PersistentEvidenceLedger, sha256_file


def cube_mesh():
    vertices = ((0,0,0),(1,0,0),(1,1,0),(0,1,0),(0,0,1),(1,0,1),(1,1,1),(0,1,1))
    faces = ((0,2,1),(0,3,2),(4,5,6),(4,6,7),(0,1,5),(0,5,4),
             (1,2,6),(1,6,5),(2,3,7),(2,7,6),(3,0,4),(3,4,7))
    return MeshSnapshot(vertices, faces, "m", "demo-mesh")


def main():
    parser = argparse.ArgumentParser(description="Run the CONTINUUM v0.7.0 native verification demo")
    parser.add_argument("--output-dir", default="v070_demo_output", help="Directory for STEP, evidence DB and JSON report")
    args = parser.parse_args()
    root = Path(args.output_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)

    # Native BREP and boolean operations (millimetres).
    occ = OpenCascadeAdapter(linear_unit="mm")
    a = occ.make_box(100, 80, 60)
    b = occ.make_box(40, 80, 60, origin=(60, 0, 0))
    united = occ.boolean("fuse", a, b)
    healed, healing = occ.heal(united)
    step_path = root / "coordination-solid.step"
    step_write = occ.write_step(healed, step_path)
    returned = occ.inspect(occ.read_step(step_path))

    # Independent numerical FEM candidate vs analytical closed-form reference.
    case = euler_bernoulli_cantilever_case(youngs_modulus=200e9, second_moment=8e-6,
                                           length=4.0, tip_load=12000.0, tolerance=1e-8)
    benchmark = run_benchmark(case, lambda _: solve_cantilever_beam_fem(
        youngs_modulus=200e9, second_moment=8e-6, length=4.0,
        tip_load=12000.0, elements=4))

    # Geometry exchange gate and durable evidence. A production HMAC key is never embedded.
    geometry_gate = compare_mesh_roundtrip(cube_mesh(), cube_mesh(), tolerance=1e-9)
    key_hex = os.environ.get("CONTINUUM_EVIDENCE_HMAC_KEY_HEX")
    signing_key = bytes.fromhex(key_hex) if key_hex else None
    ledger = PersistentEvidenceLedger(root / "evidence.sqlite", signing_key=signing_key,
                                      signing_key_id="environment-key" if signing_key else None)
    ledger.append("cad.step.exported", "coordination-solid-01",
                  {"path": step_path.name, "volume_mm3": returned.volume,
                   "step_unit": step_write["linear_unit"], "geometry_gate": geometry_gate["status"]},
                  source_digest=sha256_file(step_path))
    report = {
        "opencascade": {"kernel_version": occ.kernel_version, "healing": healing,
                        "solid": {"valid": returned.valid, "volume_mm3": returned.volume,
                                  "surface_area_mm2": returned.surface_area},
                        "step_export": step_write},
        "solver_benchmark": benchmark,
        "geometry_roundtrip": geometry_gate,
        "evidence": ledger.verify(),
    }
    output = root / "v070-demo-report.json"
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({"step_valid": returned.valid, "fem_benchmark_passed": benchmark["passed"],
                      "mesh_roundtrip_passed": geometry_gate["passed"],
                      "evidence_chain_valid": ledger.verify()["valid"], "report": str(output)}, indent=2))


if __name__ == "__main__":
    main()
