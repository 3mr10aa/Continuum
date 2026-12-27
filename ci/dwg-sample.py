#!/usr/bin/env python3
"""One row per drawing: does the reader open it in 2D, in 3D, and why not.

The matrix the user asked for, measured by the reader the app itself uses - not by the screen.
A row is written for every file, including the ones that refuse: a format that fails on every
file is the first line of the report, and a refusal is a row with a reason, not a missing row.

    python3 ci/dwg-sample.py --dir ci/drawings/dwg-sample --out dwg-sample.json

The 3D column follows the rule the user set: a drawing with walls builds a body, because a
drawing that opens in 2D and not in 3D is refused outright. `height_source` says where the
height came from - declared, default (3000 mm, said out loud), or none.
"""
from __future__ import annotations

import argparse
import os
import json
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))

from continuum_mcp.reader import build_model, classify, open_drawing, recognise  # noqa: E402


def row_for(path: Path) -> dict:
    row = {"file": path.name, "suffix": path.suffix.lower(), "bytes": path.stat().st_size,
           "plan": "no", "solid": "no", "height_source": "none", "reason": ""}
    try:
        drawing = open_drawing(path)
        # What the reader saw, before any question about walls: a file that answers "no wall was
        # recognised" says nothing about whether it holds linework the recogniser could not
        # pair, linework it never read, or no linework at all. The three are different answers
        # and they have different fixes, so each row carries the counts behind it.
        roles = {}
        for prim in drawing.prims:
            role = (drawing.layers.get(prim.get("layer")) or {}).get("role") or "none"
            roles[role] = roles.get(role, 0) + 1
        # Model space against paper space. The recogniser reads the building, not the printed
        # sheet: a drawing whose 25,244 primitives are all on the sheet answers "no wall" with
        # every primitive read, and that is a different defect from a drawing that was not read.
        spaces = {}
        for prim in drawing.prims:
            key = prim.get("space") or "unstated"
            spaces[key] = spaces.get(key, 0) + 1
        print(f"  read: {path.name} prims={len(drawing.prims)} layers={len(drawing.layers)} "
              f"spaces={spaces} roles={roles}")
        # The layer names and the role each one was given. A drawing whose layers are read but
        # land in `other` is a drawing whose wall layer is not a name the classifier knows, and
        # the names are what says which rule is missing.
        named = "; ".join(f"{name} -> {((info or {}).get('role') or 'none')}"
                          for name, info in list(drawing.layers.items())[:40])
        print(f"  layers: {path.name} {named}")
        for key in ("read_by_kind", "unsupported", "expansion", "units_basis"):
            if key in drawing.meta:
                print(f"  read: {path.name} {key}={drawing.meta[key]}")
        # How many axis-aligned segments each layer holds. The geometric wall path examines a
        # layer only when it has at least four, so a layer with thousands of primitives and no
        # segments is a layer whose lines are not axis-aligned, and a layer with segments that
        # still pairs into nothing is a thickness or a connection that the rule does not accept.
        try:
            from continuum_mcp.reader.plan import _segments  # noqa: PLC0415
            per_layer = {name: len(_segments(drawing, {name})) for name in drawing.layers}
            per_layer = {k: v for k, v in sorted(per_layer.items(), key=lambda kv: -kv[1])[:12]}
            print(f"  segments: {path.name} {per_layer}")
        except Exception as error:  # noqa: BLE001 - a probe, never the verdict
            print(f"  segments: {path.name} {type(error).__name__}: {error}")
        # What thickness this drawing actually draws. The wall rule pairs two parallel faces
        # whose gap falls in a band, and on the ten samples every layer came back with thousands
        # of pairs in the band and none of them overlapping: the pairs it was asked about are
        # not the pairs a wall is made of. The histogram is of the nearest parallel face each
        # segment runs alongside, which is the gap a wall's thickness would be - and its peak
        # says whether the band is the wrong range (a drawing in centimetres peaks at 20, one in
        # metres at 0.2) or whether the faces are simply not there.
        try:
            from collections import Counter  # noqa: PLC0415

            from continuum_mcp.reader.plan import _segments  # noqa: PLC0415
            for name in list(dict(sorted(((n, len(_segments(drawing, {n})))
                                          for n in drawing.layers), key=lambda kv: -kv[1])))[:4]:
                segs = _segments(drawing, {name})
                gaps = Counter()
                for axis in ("H", "V"):
                    line = sorted((seg for seg in segs if seg["o"] == axis),
                                  key=lambda seg: seg["off"])
                    for index, first in enumerate(line):
                        for second in line[index + 1:]:
                            gap = second["off"] - first["off"]
                            if gap > 2000.0:
                                break
                            if gap <= 0.0:
                                continue
                            if min(first["b"], second["b"]) - max(first["a"], second["a"]) < 300.0:
                                continue
                            gaps[round(gap, 1)] += 1
                            break
                print(f"  thicknesses: {path.name} layer={name!r} nearest_face_gaps="
                      f"{dict(gaps.most_common(10))}")
        except Exception as error:  # noqa: BLE001 - a probe, never the verdict
            print(f"  thicknesses: {path.name} {type(error).__name__}: {error}")
        plan = recognise(drawing)
        # The turn and the sheet scale the reader applied, with the number that chose the turn:
        # a drawing read at the wrong angle loses every face to the half-millimetre axis test,
        # and the loss is invisible in a wall count of zero.
        print(f"  rotation: {path.name} {(plan or {}).get('rotation')} "
              f"plot_scale={(plan or {}).get('plot_scale', {}).get('factor')}")
        counts = (plan or {}).get("counts") or {}
        # Every wall says which of the three found it and how much of its own evidence is there,
        # so the row carries the two answers beside the count: a drawing that reports walls from
        # one line each is a different reading from one that reports them from paired faces.
        _walls = (plan or {}).get("walls") or []
        by_source = {}
        scores = []
        for _wall in _walls:
            by_source[_wall.get("wall_source")] = by_source.get(_wall.get("wall_source"), 0) + 1
            _score = (_wall.get("confidence") or {}).get("score")
            if _score is not None:
                scores.append(_score)
        if _walls:
            scores.sort()
            print(f"  wall_source: {path.name} {by_source} "
                  f"confidence_median={scores[len(scores) // 2] if scores else None}")
        walls = counts.get("walls", 0)
        print(f"  plan: {path.name} counts={counts}")
        row["plan"] = "yes" if walls else "no"
        row["walls"] = walls
        row["kind"] = classify(drawing, plan).get("kind")
        if not walls:
            row["reason"] = "no wall was recognised in the drawing"
            return row
        model = build_model(path)
        row["height_source"] = model.get("wall_height_source") or "none"
        row["height_mm"] = model.get("wall_height")
        row["solid"] = "yes" if row["height_source"] != "none" else "no"
        if row["height_source"] == "default":
            row["reason"] = "height not stated in the file: 3000 mm used and marked default"
        return row
    except Exception as exc:  # noqa: BLE001 - a refusal is a row, not a crash
        row["reason"] = " ".join(str(exc).split())[:400]
        row["code"] = getattr(exc, "code", type(exc).__name__)
        if "traceback" in str(exc):
            row["trace"] = traceback.format_exc(limit=3)
        return row


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    folder = Path(args.dir)
    files = sorted(p for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else []
    if args.limit:
        files = files[: args.limit]
    if not files:
        print(f"no files under {folder}", file=sys.stderr)
        return 1
    # The geometric wall path's own decisions, layer by layer, on the files that matter: a layer
    # with fifteen thousand segments and no walls is a rule that refused it, and which rule is
    # the number this run exists for.
    os.environ.setdefault("PROTO_WALL_PROBE", "1")
    rows = [row_for(p) for p in files]
    Path(args.out).write_text(json.dumps({"rows": rows}, indent=1, ensure_ascii=False), encoding="utf-8")
    both = sum(1 for r in rows if r["plan"] == "yes" and r["solid"] == "yes")
    plan_only = sum(1 for r in rows if r["plan"] == "yes" and r["solid"] == "no")
    neither = sum(1 for r in rows if r["plan"] == "no")
    reasons: dict[str, int] = {}
    for r in rows:
        if r["reason"]:
            key = r["code"] if r.get("code") else r["reason"][:60]
            reasons[key] = reasons.get(key, 0) + 1
    top = sorted(reasons.items(), key=lambda kv: -kv[1])[:3]
    print(f"rows={len(rows)} both={both} plan_only={plan_only} neither={neither} "
          f"most_common={top}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
