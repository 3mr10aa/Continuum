"""Phase 4 demo: exact OCCT BREP creation, opening cut, audit and STEP bundle."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from continuum_mcp.engineering_platform import SolidDocument, SolidSource


def main() -> int:
    design_contract = {
        "project": "CONTINUUM-PHASE4-DEMO",
        "units": "mm",
        "wall": {"length": 4000, "thickness": 200, "height": 3000},
        "opening": {"width": 1000, "height": 2100, "offset_x": 1500},
    }
    source_bytes = json.dumps(design_contract, sort_keys=True, separators=(",", ":")).encode("utf-8")
    source = SolidSource("concept-design-contract", hashlib.sha256(source_bytes).hexdigest(),
                         "application/json", "demo-r1")
    document = SolidDocument("CONTINUUM-PHASE4-DEMO", "DEMO-SITE-MM")
    document.register_source(source)

    wall = document.make_box("WALL-SOURCE", "Wall before opening", 4000, 200, 3000,
        origin_mm=(0, 0, 0), source_refs=(source.id,), engineering_element_id="E-WALL-01")
    cutter = document.make_box("OPENING-TOOL", "Door opening cutting tool", 1000, 202, 2100,
        origin_mm=(1500, -1, 0), source_refs=(source.id,))
    finished_wall = document.boolean("WALL-WITH-OPENING", "Wall with door opening", "cut",
        wall.id, cutter.id, expected_volume_mm3=1_980_000_000.0)
    pile = document.make_cylinder("PILE-01", "Circular pile", 300, 12000,
        origin_mm=(5000, 0, -12000), source_refs=(source.id,), engineering_element_id="E-PILE-01")
    sphere = document.make_sphere("NODE-SPHERE", "Coordination reference sphere", 50,
        center_mm=(5000, 500, 1500), source_refs=(source.id,))

    report = document.validate()
    if not report["valid"]:
        raise RuntimeError(f"solid document rejected: {report['issues']}")

    output = Path(__file__).resolve().parents[2] / "phase4-demo-solid-document.zip"
    export = document.export_bundle(output)
    restored = SolidDocument.load_bundle(output)
    if not restored.validate()["valid"]:
        raise RuntimeError("restored solid document did not pass validation")
    if set(restored.bodies) != set(document.bodies):
        raise RuntimeError("body inventory changed during bundle round-trip")

    print(json.dumps({
        "phase": "4 — Native BREP Solid Kernel",
        "kernel": "OpenCascade",
        "kernel_version": document.adapter.kernel_version,
        "status": "passed",
        "body_count": len(document.bodies),
        "feature_count": len(document.features),
        "wall_before_opening_mm3": wall.report.volume,
        "wall_after_opening_mm3": finished_wall.report.volume,
        "pile_volume_mm3": pile.report.volume,
        "coordination_sphere_volume_mm3": sphere.report.volume,
        "bundle": str(output),
        "bundle_sha256": export["sha256"],
        "restored_digest": restored.digest(),
        "source_evidence": source.id,
        "acceptance_scope": report["acceptance_scope"],
    }, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
