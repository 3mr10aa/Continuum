"""Parametric wall + door opening BREP; rebuild manifest and STEP bundle round-trip."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from continuum_mcp.engineering_platform import (
    ParametricDocument, ParametricFeature, ParametricSketch, SketchConstraint,
    SketchPoint, SketchSegment, SolidSource, SolidDocument,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, default=Path.cwd() / "continuum-v095-solid-demo")
    args = parser.parse_args()
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=True)
    design = {"project_id":"CONTINUUM-PARAMETRIC-DEMO","units":"mm",
              "wall":{"length":5000,"thickness":200,"height":3000},
              "door":{"width":900,"height":2100,"offset":1000}}
    source_raw = json.dumps(design, sort_keys=True, separators=(",", ":")).encode("utf-8")
    source = SolidSource("design-contract", hashlib.sha256(source_raw).hexdigest(), "application/json", "r1")
    points = (SketchPoint("p0",0,0), SketchPoint("p1",5000,2),
              SketchPoint("p2",5003,200), SketchPoint("p3",-2,202))
    segments = (SketchSegment("s0","p0","p1"), SketchSegment("s1","p1","p2"),
                SketchSegment("s2","p2","p3"), SketchSegment("s3","p3","p0"))
    constraints = (
        SketchConstraint("anchor","fixed",("p0",),target_xy_mm=(0,0)),
        SketchConstraint("bottom-horizontal","horizontal",("s0",)),
        SketchConstraint("right-vertical","vertical",("s1",)),
        SketchConstraint("top-horizontal","horizontal",("s2",)),
        SketchConstraint("left-vertical","vertical",("s3",)),
        SketchConstraint("length","distance",("p0","p1"),value=5000),
        SketchConstraint("thickness","distance",("p1","p2"),value=200),
    )
    sketch = ParametricSketch("wall-profile", points, segments, constraints)
    model = ParametricDocument("CONTINUUM-PARAMETRIC-DEMO", "LOCAL-MM")
    model.register_source(source)
    model.add_sketch(sketch)
    model.add_feature(ParametricFeature("wall-profile-extrusion","extrude_profile","wall-source","Wall", 
        {"profile_point_ids":["p0","p1","p2","p3"],"height_mm":3000},
        source_refs=(source.id,),sketch_id=sketch.id))
    model.add_feature(ParametricFeature("door-tool","box","door-tool-body","Door opening tool",
        {"dx_mm":900,"dy_mm":220,"dz_mm":2100,"origin_mm":[1000,-10,0]},
        source_refs=(source.id,)))
    model.add_feature(ParametricFeature("wall-with-door","boolean_cut","wall-with-door-body","Wall with door opening",
        {"fuzzy_tolerance_mm":1e-7},input_feature_ids=("wall-profile-extrusion","door-tool")))
    document, rebuild = model.recompute()
    if not document.validate()["valid"]:
        raise RuntimeError("parametric BREP document failed validation")
    manifest_path = out / "parametric-model.json"
    manifest_path.write_text(json.dumps(model.manifest(),indent=2,ensure_ascii=False,allow_nan=False),encoding="utf-8")
    restored_definition = ParametricDocument.from_manifest(json.loads(manifest_path.read_text(encoding="utf-8")))
    restored_document, restored_report = restored_definition.recompute()
    if restored_report.model_digest != rebuild.model_digest:
        raise RuntimeError("parametric manifest regeneration digest changed")
    bundle_path = out / "wall-with-door.stepbundle.zip"
    bundle = document.export_bundle(bundle_path)
    reopened = SolidDocument.load_bundle(bundle_path)
    if not reopened.validate()["valid"]:
        raise RuntimeError("STEP bundle round-trip failed validation")
    result = {
        "status":"passed", "kernel":"OpenCascade",
        "kernel_version":document.adapter.kernel_version,
        "sketch_status":rebuild.sketch_reports[sketch.id].status,
        "degrees_of_freedom":rebuild.sketch_reports[sketch.id].degrees_of_freedom,
        "feature_order":list(rebuild.feature_order), "body_count":len(document.bodies),
        "wall_gross_volume_mm3":document.bodies["wall-source"].report.volume,
        "wall_net_volume_mm3":document.bodies["wall-with-door-body"].report.volume,
        "parametric_manifest_rebuild_digest":restored_report.model_digest,
        "step_bundle_sha256":bundle["sha256"],
        "step_bundle_reopened_bodies":len(reopened.bodies),
        "professional_design_approval":False,
    }
    print(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
