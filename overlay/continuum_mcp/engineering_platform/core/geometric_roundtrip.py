"""Mesh round-trip comparison with explicit units and conservative proof scope.

The metric is symmetric vertex-cloud Hausdorff distance (not exact surface
Hausdorff distance). Manifold and topology counts are checked separately.
"""
from __future__ import annotations
from dataclasses import dataclass
from collections import Counter
from math import isfinite, sqrt
from typing import Sequence
import hashlib
import json

from .geometry_kernel import Vec3, Triangle, mesh_topology


@dataclass(frozen=True)
class MeshSnapshot:
    vertices: tuple[tuple[float, float, float], ...]
    faces: tuple[tuple[int, int, int], ...]
    units: str
    source_format: str
    source_digest: str | None = None

    def __post_init__(self):
        if not self.units or not self.source_format:
            raise ValueError("mesh units and source format must be explicit")
        if not self.vertices or not self.faces:
            raise ValueError("mesh snapshot requires vertices and triangular faces")
        for point in self.vertices:
            if len(point) != 3 or not all(isfinite(float(v)) for v in point):
                raise ValueError("mesh vertex must be a finite coordinate triple")
        for face in self.faces:
            if len(face) != 3 or len(set(face)) != 3 or any(i < 0 or i >= len(self.vertices) for i in face):
                raise ValueError("invalid triangular face indices")
        if self.source_digest and (not isinstance(self.source_digest, str) or len(self.source_digest) != 64 or any(c not in "0123456789abcdef" for c in self.source_digest.lower())):
            raise ValueError("source_digest must be a SHA-256 hex digest")


def _canonical_triangle_coords(snapshot: MeshSnapshot, quantum: float):
    triangles = []
    points = [Vec3(*map(float, p)) for p in snapshot.vertices]
    for face in snapshot.faces:
        tri = Triangle(*(points[i] for i in face))
        if tri.area() <= 1e-15:
            raise ValueError("degenerate triangle in mesh snapshot")
        qpoints = [tuple(int(round(c / quantum)) for c in p) for p in (tri.a, tri.b, tri.c)]
        triangles.append(tuple(sorted(qpoints)))
    return sorted(triangles)


def mesh_fingerprint(snapshot: MeshSnapshot, *, quantum: float = 1e-9) -> dict:
    quantum = float(quantum)
    if not isfinite(quantum) or quantum <= 0:
        raise ValueError("quantum must be finite and positive")
    topo = mesh_topology([Vec3(*p) for p in snapshot.vertices], list(snapshot.faces))
    payload = {"units": snapshot.units, "triangles": _canonical_triangle_coords(snapshot, quantum)}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return {"sha256": hashlib.sha256(raw).hexdigest(), "vertices": len(snapshot.vertices),
            "faces": len(snapshot.faces), "topology": topo, "units": snapshot.units,
            "quantum": quantum}


def _nearest_vertex_map(source: Sequence[tuple[float, float, float]], target: Sequence[tuple[float, float, float]]):
    """Map each source vertex to a distinct nearest target index; ambiguous matches fail closed."""
    if len(source) != len(target):
        return None, None
    try:
        from scipy.spatial import cKDTree
        distances, indices = cKDTree(target).query(source, k=1)
        distances = [float(x) for x in distances]
        indices = [int(x) for x in indices]
    except ImportError:
        if len(source) > 512:
            raise RuntimeError("mesh round-trip matching above 512 vertices requires optional scipy")
        pairs = []
        for i, point in enumerate(source):
            for j, other in enumerate(target):
                distance = sqrt(sum((point[k] - other[k]) ** 2 for k in range(3)))
                pairs.append((distance, i, j))
        pairs.sort()
        assigned_source, assigned_target = set(), set()
        distances, indices = [float("inf")] * len(source), [-1] * len(source)
        for distance, i, j in pairs:
            if i not in assigned_source and j not in assigned_target:
                assigned_source.add(i); assigned_target.add(j)
                distances[i], indices[i] = distance, j
        if len(assigned_source) != len(source):
            return None, None
    if len(set(indices)) != len(indices):
        return None, None
    mapping = {source_index: target_index for source_index, target_index in enumerate(indices)}
    return mapping, distances


def _directed_hausdorff(a: Sequence[tuple[float, float, float]], b: Sequence[tuple[float, float, float]]) -> float:
    try:
        from scipy.spatial import cKDTree
        distances, _ = cKDTree(b).query(a, k=1)
        return max(float(x) for x in distances)
    except ImportError:
        if len(a) * len(b) > 25_000_000:
            raise RuntimeError("large mesh Hausdorff check requires optional scipy")
        return max(min(sqrt(sum((x[i] - y[i]) ** 2 for i in range(3))) for y in b) for x in a)


def symmetric_vertex_hausdorff(a: MeshSnapshot, b: MeshSnapshot) -> float:
    if a.units != b.units:
        raise ValueError(f"unit mismatch: {a.units} vs {b.units}")
    return max(_directed_hausdorff(a.vertices, b.vertices), _directed_hausdorff(b.vertices, a.vertices))


def compare_mesh_roundtrip(before: MeshSnapshot, after: MeshSnapshot, *, tolerance: float,
                           quantum: float = 1e-9) -> dict:
    tolerance = float(tolerance)
    if not isfinite(tolerance) or tolerance < 0:
        raise ValueError("tolerance must be finite and nonnegative")
    if before.units != after.units:
        return {"passed": False, "status": "unit_mismatch", "before_units": before.units,
                "after_units": after.units, "tolerance": tolerance}
    fa, fb = mesh_fingerprint(before, quantum=quantum), mesh_fingerprint(after, quantum=quantum)
    distance = symmetric_vertex_hausdorff(before, after)
    same_topology_counts = all(fa["topology"][k] == fb["topology"][k]
                               for k in ("vertices", "faces", "edges", "boundary_edges", "nonmanifold_edges", "closed_two_manifold"))
    same_manifold_status = fa["topology"]["closed_two_manifold"] == fb["topology"]["closed_two_manifold"]
    vertex_map, matched_distances = _nearest_vertex_map(after.vertices, before.vertices)
    connectivity_match = False
    if vertex_map is not None:
        mapped_after_faces = Counter(tuple(sorted(vertex_map[i] for i in face)) for face in after.faces)
        before_faces = Counter(tuple(sorted(face)) for face in before.faces)
        connectivity_match = mapped_after_faces == before_faces
    passed = distance <= tolerance and same_topology_counts and same_manifold_status and connectivity_match
    return {"passed": passed, "status": "roundtrip_passed" if passed else "review_required",
            "vertex_cloud_hausdorff": distance, "tolerance": tolerance,
            "same_canonical_fingerprint": fa["sha256"] == fb["sha256"],
            "same_topology_counts": same_topology_counts, "same_manifold_status": same_manifold_status,
            "same_face_connectivity": connectivity_match,
            "one_to_one_vertex_match": vertex_map is not None,
            "maximum_matched_vertex_deviation": max(matched_distances) if matched_distances else None,
            "before": fa, "after": fb,
            "proof_scope": "symmetric vertex-cloud Hausdorff plus one-to-one vertex correspondence, face connectivity and manifold counts; not exact surface Hausdorff or semantic BIM equivalence",
            "source_digests": {"before": before.source_digest, "after": after.source_digest}}
