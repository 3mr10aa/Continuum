"""Parametric sketches and deterministic feature regeneration over the native BREP kernel.

The solver intentionally supports a documented 2D constraint subset. It does not
claim a production-grade CAD constraint solver or persistent topological naming.
All lengths are millimetres to match SolidDocument.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import hashlib
import json
import math
from typing import Any, Mapping, Sequence

from .solid_model import SolidDocument, SolidSource, SolidModelError


def _finite(value: float, name: str) -> float:
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    return value


def _text(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} is required")
    return value.strip()


def _json_copy(value: Any) -> Any:
    try:
        return json.loads(json.dumps(value, sort_keys=True, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"parametric data must be finite JSON-compatible values: {exc}") from exc


def _sha(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class SketchPoint:
    id: str
    x_mm: float
    y_mm: float

    def __post_init__(self):
        _text(self.id, "sketch point id")
        _finite(self.x_mm, "point x")
        _finite(self.y_mm, "point y")


@dataclass(frozen=True)
class SketchSegment:
    id: str
    start_point_id: str
    end_point_id: str

    def __post_init__(self):
        for value, label in ((self.id, "segment id"), (self.start_point_id, "segment start"),
                             (self.end_point_id, "segment end")):
            _text(value, label)
        if self.start_point_id == self.end_point_id:
            raise ValueError("sketch segment endpoints must be distinct")


@dataclass(frozen=True)
class SketchConstraint:
    id: str
    kind: str
    refs: tuple[str, ...]
    value: float | None = None
    target_xy_mm: tuple[float, float] | None = None

    def __post_init__(self):
        _text(self.id, "constraint id")
        allowed = {"fixed", "horizontal", "vertical", "coincident", "distance",
                   "equal_length", "parallel", "perpendicular"}
        if self.kind not in allowed:
            raise ValueError(f"unsupported sketch constraint: {self.kind}")
        if not self.refs or any(not isinstance(r, str) or not r for r in self.refs):
            raise ValueError("constraint references are required")
        expected = {"fixed": 1, "horizontal": 1, "vertical": 1, "coincident": 2,
                    "distance": 2, "equal_length": 2, "parallel": 2, "perpendicular": 2}[self.kind]
        if len(self.refs) != expected:
            raise ValueError(f"{self.kind} constraint expects {expected} references")
        if self.kind == "distance":
            if self.value is None or _finite(self.value, "distance") <= 0:
                raise ValueError("distance constraint requires a positive target value")
        elif self.value is not None:
            raise ValueError(f"{self.kind} constraint does not accept value")
        if self.kind == "fixed":
            if self.target_xy_mm is None or len(self.target_xy_mm) != 2:
                raise ValueError("fixed constraint requires target_xy_mm")
            _finite(self.target_xy_mm[0], "fixed x")
            _finite(self.target_xy_mm[1], "fixed y")
        elif self.target_xy_mm is not None:
            raise ValueError("target_xy_mm is only valid for fixed constraints")


@dataclass(frozen=True)
class SketchSolveReport:
    sketch_id: str
    solved: bool
    status: str
    points_mm: Mapping[str, tuple[float, float]]
    max_residual: float
    residuals: Mapping[str, float]
    degrees_of_freedom: int
    jacobian_rank: int
    iterations: int
    digest: str


@dataclass
class ParametricSketch:
    id: str
    points: tuple[SketchPoint, ...]
    segments: tuple[SketchSegment, ...]
    constraints: tuple[SketchConstraint, ...] = ()

    def __post_init__(self):
        _text(self.id, "sketch id")
        point_ids = [p.id for p in self.points]
        segment_ids = [s.id for s in self.segments]
        constraint_ids = [c.id for c in self.constraints]
        if len(point_ids) != len(set(point_ids)) or not point_ids:
            raise ValueError("sketch point IDs must be non-empty and unique")
        if len(segment_ids) != len(set(segment_ids)):
            raise ValueError("sketch segment IDs must be unique")
        if len(constraint_ids) != len(set(constraint_ids)):
            raise ValueError("sketch constraint IDs must be unique")
        pset, sset = set(point_ids), set(segment_ids)
        for seg in self.segments:
            if seg.start_point_id not in pset or seg.end_point_id not in pset:
                raise ValueError(f"{seg.id}: segment references an unknown sketch point")
        for con in self.constraints:
            expects_segments = con.kind in {"horizontal", "vertical", "equal_length", "parallel", "perpendicular"}
            target = sset if expects_segments else pset
            if any(ref not in target for ref in con.refs):
                label = "segment" if expects_segments else "point"
                raise ValueError(f"{con.id}: constraint references an unknown {label}")

    def solve(self, *, tolerance: float = 1e-7, max_evaluations: int = 2000) -> SketchSolveReport:
        """Solve the supported constraints using SciPy least-squares.

        Under-constrained sketches are returned as solved-but-underconstrained;
        inconsistent constraints fail closed and are never used to create solids.
        """
        if not math.isfinite(tolerance) or tolerance <= 0:
            raise ValueError("solver tolerance must be finite and positive")
        try:
            import numpy as np
            from scipy.optimize import least_squares
        except ImportError as exc:
            raise RuntimeError("parametric sketch solving requires NumPy and SciPy") from exc

        point_ids = [p.id for p in self.points]
        point_index = {pid: i for i, pid in enumerate(point_ids)}
        segment_map = {s.id: s for s in self.segments}
        x0 = np.asarray([v for p in self.points for v in (p.x_mm, p.y_mm)], dtype=float)

        def xy(pid, x):
            index = 2 * point_index[pid]
            return x[index], x[index + 1]

        def vector(segment_id, x):
            seg = segment_map[segment_id]
            ax, ay = xy(seg.start_point_id, x)
            bx, by = xy(seg.end_point_id, x)
            return bx - ax, by - ay

        def residual_vector(x):
            out = []
            for con in self.constraints:
                if con.kind == "fixed":
                    px, py = xy(con.refs[0], x)
                    out.extend((px - con.target_xy_mm[0], py - con.target_xy_mm[1]))
                elif con.kind == "horizontal":
                    out.append(vector(con.refs[0], x)[1])
                elif con.kind == "vertical":
                    out.append(vector(con.refs[0], x)[0])
                elif con.kind == "coincident":
                    ax, ay = xy(con.refs[0], x); bx, by = xy(con.refs[1], x)
                    out.extend((ax - bx, ay - by))
                elif con.kind == "distance":
                    ax, ay = xy(con.refs[0], x); bx, by = xy(con.refs[1], x)
                    out.append(math.hypot(bx - ax, by - ay) - float(con.value))
                else:
                    u = vector(con.refs[0], x); v = vector(con.refs[1], x)
                    lu, lv = math.hypot(*u), math.hypot(*v)
                    if lu <= tolerance or lv <= tolerance:
                        out.append(1e6)
                    elif con.kind == "equal_length":
                        out.append(lu - lv)
                    elif con.kind == "parallel":
                        out.append((u[0] * v[1] - u[1] * v[0]) / (lu * lv))
                    elif con.kind == "perpendicular":
                        out.append((u[0] * v[0] + u[1] * v[1]) / (lu * lv))
            return np.asarray(out, dtype=float)

        if not self.constraints:
            residuals = {}
            return SketchSolveReport(self.id, True, "underconstrained", {p.id: (p.x_mm, p.y_mm) for p in self.points},
                                     0.0, residuals, 2 * len(self.points), 0, 0,
                                     _sha({"sketch": self.id, "points": [[p.id,p.x_mm,p.y_mm] for p in self.points]}))
        result = least_squares(residual_vector, x0, method="trf", xtol=1e-12, ftol=1e-12, gtol=1e-12,
                               max_nfev=max_evaluations)
        raw = residual_vector(result.x)
        max_residual = float(np.max(np.abs(raw))) if raw.size else 0.0
        rank = int(np.linalg.matrix_rank(result.jac, tol=max(tolerance, 1e-10))) if result.jac.size else 0
        dof = max(0, len(x0) - rank)
        values = {pid: (float(result.x[2*i]), float(result.x[2*i+1])) for i,pid in enumerate(point_ids)}
        per_constraint = {}
        cursor = 0
        for con in self.constraints:
            width = 2 if con.kind in {"fixed", "coincident"} else 1
            per_constraint[con.id] = float(max((abs(v) for v in raw[cursor:cursor+width]), default=0.0))
            cursor += width
        solved = bool(result.success and max_residual <= tolerance)
        status = "fully_constrained" if solved and dof == 0 else "underconstrained" if solved else "inconsistent_or_not_converged"
        # Hash at the declared solver precision, not at floating-point noise below
        # the acceptance tolerance. The actual solved coordinates remain unrounded.
        precision = max(0, min(12, int(math.ceil(-math.log10(tolerance)))))
        digest_points = [[key, round(values[key][0], precision), round(values[key][1], precision)]
                         for key in sorted(values)]
        digest = _sha({"sketch": self.id, "tolerance": tolerance, "points": digest_points,
                       "constraints": [{"id":c.id,"kind":c.kind,"refs":list(c.refs),
                                       "value":None if c.value is None else float(c.value),
                                       "target":None if c.target_xy_mm is None else
                                           [float(v) for v in c.target_xy_mm]}
                                      for c in self.constraints]})
        return SketchSolveReport(self.id, solved, status, values, max_residual, per_constraint,
                                 dof, rank, int(result.nfev), digest)

    def with_constraint(self, constraint: SketchConstraint) -> "ParametricSketch":
        return replace(self, constraints=(*self.constraints, constraint))


@dataclass(frozen=True)
class ParametricFeature:
    id: str
    operation: str
    output_body_id: str
    name: str
    parameters: Mapping[str, Any]
    input_feature_ids: tuple[str, ...] = ()
    source_refs: tuple[str, ...] = ()
    sketch_id: str | None = None

    def __post_init__(self):
        for v,n in ((self.id,"feature id"),(self.operation,"operation"),(self.output_body_id,"output body id"),(self.name,"feature name")):
            _text(v,n)
        if self.operation not in {"box", "cylinder", "sphere", "extrude_profile", "boolean_cut", "boolean_fuse", "boolean_common", "transform_rigid"}:
            raise ValueError(f"unsupported parametric feature operation: {self.operation}")
        if len(self.input_feature_ids) != len(set(self.input_feature_ids)):
            raise ValueError("feature input references must be unique")
        if len(self.source_refs) != len(set(self.source_refs)):
            raise ValueError("feature source references must be unique")
        if self.operation.startswith("boolean_") and len(self.input_feature_ids) != 2:
            raise ValueError("Boolean parametric feature requires exactly two input features")
        if self.operation == "transform_rigid" and len(self.input_feature_ids) != 1:
            raise ValueError("rigid transform requires exactly one input feature")
        if self.operation == "extrude_profile" and not self.sketch_id:
            raise ValueError("extrude_profile requires a sketch_id")


@dataclass(frozen=True)
class ParametricRebuildReport:
    solved: bool
    status: str
    feature_order: tuple[str, ...]
    sketch_reports: Mapping[str, SketchSolveReport]
    body_ids: tuple[str, ...]
    volumes_mm3: Mapping[str, float]
    warnings: tuple[str, ...]
    model_digest: str


class ParametricDocument:
    """Rebuilds its BREP document transactionally from an explicit feature DAG."""
    schema = "continuum-parametric-document/1"

    def __init__(self, project_id: str, frame_id: str, *, tolerance_mm: float = 1e-7, adapter=None):
        self.project_id = _text(project_id, "project id")
        self.frame_id = _text(frame_id, "frame id")
        self.tolerance_mm = _finite(tolerance_mm, "tolerance")
        if self.tolerance_mm <= 0:
            raise ValueError("tolerance must be positive")
        self.adapter = adapter
        self.sources: dict[str, SolidSource] = {}
        self.sketches: dict[str, ParametricSketch] = {}
        self.features: dict[str, ParametricFeature] = {}
        self.current_document: SolidDocument | None = None
        self.last_report: ParametricRebuildReport | None = None

    def register_source(self, source: SolidSource) -> None:
        if source.id in self.sources:
            raise ValueError(f"duplicate parametric source: {source.id}")
        self.sources[source.id] = source

    def add_sketch(self, sketch: ParametricSketch) -> None:
        if sketch.id in self.sketches:
            raise ValueError(f"duplicate sketch: {sketch.id}")
        self.sketches[sketch.id] = sketch

    def add_feature(self, feature: ParametricFeature) -> None:
        if feature.id in self.features:
            raise ValueError(f"duplicate feature: {feature.id}")
        if any(f.output_body_id == feature.output_body_id for f in self.features.values()):
            raise ValueError(f"duplicate output body id: {feature.output_body_id}")
        missing = set(feature.input_feature_ids) - set(self.features)
        if missing:
            raise KeyError(f"feature inputs must be added before this feature: {sorted(missing)}")
        if feature.operation == "extrude_profile" and feature.sketch_id not in self.sketches:
            raise KeyError(f"unknown sketch: {feature.sketch_id}")
        missing_sources = set(feature.source_refs) - set(self.sources)
        if missing_sources:
            raise KeyError(f"unregistered feature sources: {sorted(missing_sources)}")
        _json_copy(dict(feature.parameters))
        self.features[feature.id] = feature

    def update_feature_parameters(self, feature_id: str, updates: Mapping[str, Any]) -> None:
        if feature_id not in self.features:
            raise KeyError(feature_id)
        current = self.features[feature_id]
        params = dict(current.parameters); params.update(dict(updates)); params = _json_copy(params)
        self.features[feature_id] = replace(current, parameters=params)

    def replace_sketch(self, sketch: ParametricSketch) -> None:
        if sketch.id not in self.sketches:
            raise KeyError(sketch.id)
        self.sketches[sketch.id] = sketch

    def _topological_order(self) -> tuple[str, ...]:
        indegree = {fid: len(f.input_feature_ids) for fid, f in self.features.items()}
        children = {fid: [] for fid in self.features}
        for fid, f in self.features.items():
            for dep in f.input_feature_ids:
                if dep not in self.features:
                    raise KeyError(f"{fid}: missing feature dependency {dep}")
                children[dep].append(fid)
        ready = sorted(fid for fid, n in indegree.items() if n == 0); order = []
        while ready:
            current = ready.pop(0); order.append(current)
            for child in sorted(children[current]):
                indegree[child] -= 1
                if indegree[child] == 0:
                    ready.append(child); ready.sort()
        if len(order) != len(self.features):
            raise ValueError("parametric feature graph contains a cycle")
        return tuple(order)

    def _closed_profile(self, sketch: ParametricSketch, solve: SketchSolveReport, point_ids: Sequence[str], *,
                        allow_underconstrained: bool = False):
        if not solve.solved:
            raise SolidModelError(f"sketch {sketch.id} constraints are inconsistent")
        if solve.status != "fully_constrained" and not allow_underconstrained:
            raise SolidModelError(
                f"sketch {sketch.id} is {solve.status}; set allow_underconstrained=true on the feature only after review"
            )
        if len(point_ids) < 3 or len(set(point_ids)) != len(point_ids):
            raise ValueError("extrusion profile requires at least three unique point IDs")
        if any(pid not in solve.points_mm for pid in point_ids):
            raise KeyError("extrusion profile references an unknown sketch point")
        # An ordered point list is not enough: every side must correspond to an
        # explicitly authored sketch segment. This prevents silently extruding
        # invented edges from disconnected/partial sketch geometry.
        segment_pairs = {}
        for segment in sketch.segments:
            pair = frozenset((segment.start_point_id, segment.end_point_id))
            segment_pairs[pair] = segment_pairs.get(pair, 0) + 1
        for index, start_id in enumerate(point_ids):
            end_id = point_ids[(index + 1) % len(point_ids)]
            pair = frozenset((start_id, end_id))
            count = segment_pairs.get(pair, 0)
            if count != 1:
                raise ValueError(
                    f"sketch {sketch.id} profile edge {start_id}->{end_id} must have exactly one authored segment; found {count}"
                )
        from .solid_model import validate_simple_polygon_xy
        return validate_simple_polygon_xy(tuple(solve.points_mm[pid] for pid in point_ids),
                                           tolerance=self.tolerance_mm)

    def recompute(self) -> tuple[SolidDocument, ParametricRebuildReport]:
        """Build all outputs in a fresh document; publish only after every feature succeeds."""
        if not self.sources and self.features:
            raise ValueError("parametric solids require registered source evidence")
        order = self._topological_order()
        sketch_reports = {sid: sketch.solve() for sid, sketch in sorted(self.sketches.items())}
        unresolved = [sid for sid, report in sketch_reports.items() if not report.solved and any(f.sketch_id == sid for f in self.features.values())]
        if unresolved:
            raise SolidModelError(f"cannot regenerate features from unresolved sketches: {unresolved}")
        document = SolidDocument(self.project_id, self.frame_id, tolerance_mm=self.tolerance_mm, adapter=self.adapter)
        for source in self.sources.values():
            document.register_source(source)
        outputs: dict[str, str] = {}
        warnings = []
        for fid in order:
            feature = self.features[fid]
            p = dict(feature.parameters)
            refs = feature.source_refs
            if feature.operation == "box":
                body = document.make_box(feature.output_body_id, feature.name, p["dx_mm"], p["dy_mm"], p["dz_mm"],
                                         origin_mm=p.get("origin_mm", (0,0,0)), source_refs=refs)
            elif feature.operation == "cylinder":
                body = document.make_cylinder(feature.output_body_id, feature.name, p["radius_mm"], p["height_mm"],
                                              origin_mm=p.get("origin_mm", (0,0,0)), axis=p.get("axis", (0,0,1)), source_refs=refs)
            elif feature.operation == "sphere":
                body = document.make_sphere(feature.output_body_id, feature.name, p["radius_mm"],
                                            center_mm=p.get("center_mm", (0,0,0)), source_refs=refs)
            elif feature.operation == "extrude_profile":
                sketch = self.sketches[feature.sketch_id]
                solved = sketch_reports[sketch.id]
                if solved.status != "fully_constrained" and not bool(p.get("allow_underconstrained", False)):
                    raise SolidModelError(
                        f"sketch {sketch.id} is {solved.status}; explicit allow_underconstrained=true is required"
                    )
                if solved.status != "fully_constrained":
                    warnings.append(f"{sketch.id}: underconstrained profile accepted explicitly by {fid}")
                profile = self._closed_profile(sketch, solved, p["profile_point_ids"],
                                               allow_underconstrained=bool(p.get("allow_underconstrained", False)))
                body = document.extrude_polygon_xy(feature.output_body_id, feature.name, profile, p["height_mm"],
                                                   z_base_mm=p.get("z_base_mm",0.0), source_refs=refs)
            elif feature.operation.startswith("boolean_"):
                left, right = (outputs[x] for x in feature.input_feature_ids)
                op = feature.operation.split("_", 1)[1]
                body = document.boolean(feature.output_body_id, feature.name, op, left, right,
                                        fuzzy_tolerance_mm=p.get("fuzzy_tolerance_mm",0.0),
                                        allow_multi_solid=bool(p.get("allow_multi_solid",False)))
            elif feature.operation == "transform_rigid":
                source_body = outputs[feature.input_feature_ids[0]]
                body = document.transform_rigid(source_body, feature.output_body_id, feature.name,
                                                 matrix=p["matrix"], translation_mm=p.get("translation_mm",(0,0,0)),
                                                 source_refs=refs)
            else:  # guarded by ParametricFeature but kept fail-closed
                raise ValueError(f"unsupported parametric operation: {feature.operation}")
            outputs[fid] = body.id
        validation = document.validate()
        if not validation.get("valid", False):
            raise SolidModelError("regenerated solid document failed integrity validation")
        volumes = {bid: float(body.report.volume) for bid, body in sorted(document.bodies.items())}
        stable_volumes = {key: float(format(value, ".12g")) for key, value in sorted(volumes.items())}
        digest_payload = {"project_id": self.project_id, "frame_id": self.frame_id,
            "tolerance_mm": self.tolerance_mm,
            "features": [{"id":fid,"operation":self.features[fid].operation,"output":self.features[fid].output_body_id,
                          "parameters":_json_copy(dict(self.features[fid].parameters)),
                          "inputs":list(self.features[fid].input_feature_ids),"sketch_id":self.features[fid].sketch_id}
                         for fid in order],
            "sketches": {sid: report.digest for sid,report in sorted(sketch_reports.items())},
            "volumes_mm3": stable_volumes}
        report = ParametricRebuildReport(True, "regenerated", order, sketch_reports,
                                         tuple(sorted(document.bodies)), volumes, tuple(warnings), _sha(digest_payload))
        # Transactional publication: the previous document remains intact if any operation fails.
        self.current_document = document
        self.last_report = report
        return document, report

    @classmethod
    def from_manifest(cls, payload: Mapping[str, Any], *, adapter=None) -> "ParametricDocument":
        """Rehydrate a parametric definition from its JSON manifest (BREP is regenerated)."""
        if not isinstance(payload, Mapping) or payload.get("schema") != cls.schema:
            raise ValueError(f"expected {cls.schema} manifest")
        if payload.get("linear_unit") != "mm":
            raise ValueError("parametric manifest linear_unit must be mm")
        model = cls(str(payload["project_id"]), str(payload["frame_id"]),
                    tolerance_mm=float(payload.get("tolerance_mm", 1e-7)), adapter=adapter)
        for item in payload.get("sources", ()):
            model.register_source(SolidSource(str(item["id"]), str(item["sha256"]),
                                              str(item.get("media_type", "application/octet-stream")),
                                              item.get("revision")))
        for item in payload.get("sketches", ()):
            points = tuple(SketchPoint(str(p["id"]), float(p["x_mm"]), float(p["y_mm"]))
                           for p in item.get("points", ()))
            segments = tuple(SketchSegment(str(seg["id"]), str(seg["start_point_id"]),
                                           str(seg["end_point_id"]))
                             for seg in item.get("segments", ()))
            constraints = tuple(SketchConstraint(str(c["id"]), str(c["kind"]), tuple(c["refs"]),
                                None if c.get("value") is None else float(c["value"]),
                                None if c.get("target_xy_mm") is None else tuple(c["target_xy_mm"]))
                                for c in item.get("constraints", ()))
            model.add_sketch(ParametricSketch(str(item["id"]), points, segments, constraints))
        pending = list(payload.get("features", ()))
        while pending:
            ready = [item for item in pending if set(item.get("input_feature_ids", ())).issubset(model.features)]
            if not ready:
                raise ValueError("parametric manifest feature graph has missing references or a cycle")
            for item in sorted(ready, key=lambda x: str(x["id"])):
                model.add_feature(ParametricFeature(str(item["id"]), str(item["operation"]),
                    str(item["output_body_id"]), str(item["name"]), _json_copy(item.get("parameters", {})),
                    tuple(item.get("input_feature_ids", ())), tuple(item.get("source_refs", ())),
                    item.get("sketch_id")))
                pending.remove(item)
        return model

    def manifest(self) -> dict[str, Any]:
        return {"schema": self.schema, "project_id": self.project_id, "frame_id": self.frame_id,
                "linear_unit": "mm", "tolerance_mm": self.tolerance_mm,
                "sources": [vars(s) for s in sorted(self.sources.values(), key=lambda s:s.id)],
                "sketches": [{"id":s.id,"points":[vars(p) for p in s.points],
                              "segments":[vars(x) for x in s.segments],
                              "constraints":[{"id":c.id,"kind":c.kind,"refs":list(c.refs),"value":c.value,
                                              "target_xy_mm":c.target_xy_mm} for c in s.constraints]}
                             for s in sorted(self.sketches.values(), key=lambda s:s.id)],
                "features": [{"id":f.id,"operation":f.operation,"output_body_id":f.output_body_id,"name":f.name,
                              "parameters":_json_copy(dict(f.parameters)),"input_feature_ids":list(f.input_feature_ids),
                              "source_refs":list(f.source_refs),"sketch_id":f.sketch_id}
                             for f in sorted(self.features.values(), key=lambda f:f.id)]}
