from __future__ import annotations

import argparse
import json
from pathlib import Path

from .exporters.dxf_writer import export_element_outlines
from .ingest.dxf_reader import read_dxf
from .acceptance import validate_import
from .ingest.image_reader import read_raster_candidates
from .geometry.planar import summarize_plan
from .pipeline import load_project, build_project


def main() -> None:
    parser = argparse.ArgumentParser(prog="continuum-engine", description="Continuum Engineering Reconstruction Engine")
    sub = parser.add_subparsers(dest="command", required=True)

    inspect = sub.add_parser("inspect", help="Inspect DXF or extract raster line candidates")
    inspect.add_argument("input")
    inspect.add_argument("--out", default="inspection.json")
    inspect.add_argument("--assume-unit", choices=["mm", "cm", "m", "in", "ft"])
    inspect.add_argument("--mm-per-pixel", type=float)
    inspect.add_argument("--calibration-mm-per-unit", type=float,
                         help="معايرة صريحة: كم مم تساوي وحدة الرسم الخام")
    inspect.add_argument("--max-entities", type=int, default=200000)
    inspect.add_argument("--include-paperspace", action="store_true",
                         help="ضمّ كيانات Layout/Paper Space إلى نتائج الفحص")

    build = sub.add_parser("build", help="Build explicit parametric 3D project JSON to GLB")
    build.add_argument("project")
    build.add_argument("--out", default="build-output")
    build.add_argument("--export-dxf", action="store_true")

    args = parser.parse_args()
    if args.command == "inspect":
        try:
            suffix = Path(args.input).suffix.lower()
            if suffix == ".dxf":
                from .models import Unit
                assumed = Unit(args.assume_unit) if args.assume_unit else None
                doc = read_dxf(args.input, assumed_unit=assumed,
                               calibration_mm_per_unit=args.calibration_mm_per_unit,
                               max_entities=args.max_entities,
                               include_paperspace=args.include_paperspace)
            else:
                doc = read_raster_candidates(args.input, mm_per_pixel=args.mm_per_pixel)
            result = {"summary": summarize_plan(doc), "document": doc.to_dict(),
                      "acceptance": validate_import(doc).to_dict()}
            Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps({"summary": result["summary"], "acceptance": result["acceptance"]["status"]},
                             ensure_ascii=False, indent=2))
        except Exception as exc:
            failure = {"status": "REJECTED", "input": args.input,
                       "error_type": type(exc).__name__, "error": str(exc),
                       "automatic_repair_performed": False}
            Path(args.out).write_text(json.dumps(failure, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(failure, ensure_ascii=False, indent=2))
            raise SystemExit(2)
    elif args.command == "build":
        project = load_project(args.project)
        result = build_project(project, args.out)
        if args.export_dxf:
            out = export_element_outlines(project, Path(args.out) / "plan-outline.dxf")
            result["dxf_outline"] = str(out)
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
