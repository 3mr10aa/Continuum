"""Integrated ground model linking terrain TINs, boreholes and groundwater records.

No geological interpolation is performed between boreholes. Unlogged intervals remain
explicit unknown gaps, and terrain/borehole vertical datum mismatches fail closed.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from math import isfinite
from typing import Any
from .ground import GeotechnicalBorehole
from .terrain import TerrainSurface
from .core.units import length_factor_to_mm


@dataclass
class GroundModel:
    id: str
    site_id: str
    horizontal_crs: str
    vertical_datum: str
    linear_unit: str
    surfaces: dict[str, TerrainSurface] = field(default_factory=dict)
    boreholes: dict[str, GeotechnicalBorehole] = field(default_factory=dict)

    def __post_init__(self):
        if not all((self.id, self.site_id, self.horizontal_crs, self.vertical_datum)):
            raise ValueError("ground model requires identity, site, horizontal CRS and vertical datum")
        length_factor_to_mm(self.linear_unit)

    def add_surface(self, surface: TerrainSurface) -> None:
        if surface.id in self.surfaces:
            raise ValueError(f"duplicate terrain surface id: {surface.id}")
        if surface.horizontal_crs != self.horizontal_crs or surface.vertical_datum != self.vertical_datum:
            raise ValueError("terrain surface CRS or vertical datum does not match ground model")
        if surface.linear_unit.casefold() != self.linear_unit.casefold():
            raise ValueError("terrain surface unit does not match ground model unit")
        report = surface.topology_report()
        if report["nonmanifold_edges"] or report["duplicate_triangles"] or report["mixed_triangle_orientation"]:
            raise ValueError("terrain surface topology is not acceptable for the ground model")
        self.surfaces[surface.id] = surface

    def add_borehole(self, borehole: GeotechnicalBorehole) -> None:
        if borehole.id in self.boreholes:
            raise ValueError(f"duplicate borehole id: {borehole.id}")
        if borehole.horizontal_crs != self.horizontal_crs or borehole.vertical_datum != self.vertical_datum:
            raise ValueError("borehole CRS or vertical datum does not match ground model")
        if borehole.linear_unit.casefold() != self.linear_unit.casefold():
            raise ValueError("borehole unit does not match ground model unit")
        self.boreholes[borehole.id] = borehole

    def collar_check(self, borehole_id: str, surface_id: str, tolerance: float) -> dict[str, Any]:
        if not isfinite(tolerance) or tolerance < 0:
            raise ValueError("collar tolerance must be finite and non-negative")
        borehole = self.boreholes[borehole_id]
        surface = self.surfaces[surface_id]
        sample = surface.interpolate(borehole.x, borehole.y)
        delta = borehole.collar_elevation - sample.z
        passed = abs(delta) <= tolerance
        return {"borehole_id": borehole_id, "surface_id": surface_id,
                "terrain_elevation": sample.z, "collar_elevation": borehole.collar_elevation,
                "residual": delta, "tolerance": tolerance, "unit": self.linear_unit,
                "passed": passed, "status": "consistent" if passed else "review_required"}

    def stratigraphy_profile(self, borehole_id: str) -> dict[str, Any]:
        borehole = self.boreholes[borehole_id]
        ordered = sorted(borehole.strata, key=lambda s: (s.top_depth, s.bottom_depth, s.id))
        intervals = []
        cursor = 0.0
        for layer in ordered:
            if layer.top_depth > cursor:
                intervals.append({"kind": "unknown_gap", "top_depth": cursor,
                                  "bottom_depth": layer.top_depth, "evidence_refs": []})
            intervals.append({"kind": "logged_stratum", "id": layer.id,
                              "top_depth": layer.top_depth, "bottom_depth": layer.bottom_depth,
                              "description": layer.description, "classification_system": layer.classification_system,
                              "classification_code": layer.classification_code,
                              "evidence_refs": list(layer.evidence_refs)})
            cursor = max(cursor, layer.bottom_depth)
        if cursor < borehole.total_depth:
            intervals.append({"kind": "unknown_gap", "top_depth": cursor,
                              "bottom_depth": borehole.total_depth, "evidence_refs": []})
        return {"borehole_id": borehole_id, "total_depth": borehole.total_depth,
                "unit": borehole.linear_unit, "intervals": intervals,
                "unknown_depth": sum(i["bottom_depth"]-i["top_depth"] for i in intervals if i["kind"] == "unknown_gap")}

    def groundwater_elevations(self, borehole_id: str) -> list[dict[str, Any]]:
        borehole = self.boreholes[borehole_id]
        return [{"depth_below_collar": obs.depth_below_collar,
                 "groundwater_elevation": borehole.collar_elevation-obs.depth_below_collar,
                 "unit": borehole.linear_unit, "observed_at": obs.observed_at,
                 "method": obs.method, "stabilized": obs.stabilized,
                 "evidence_refs": list(obs.evidence_refs)} for obs in borehole.groundwater]

    def validate(self) -> dict[str, Any]:
        issues = []
        for surface in self.surfaces.values():
            report = surface.topology_report()
            if report["orphan_vertex_indices"]:
                issues.append({"code": "TIN_ORPHAN_VERTICES", "subject": surface.id,
                               "indices": report["orphan_vertex_indices"]})
            if report["boundary_edge_count"] < 3:
                issues.append({"code": "TIN_BOUNDARY_SUSPICIOUS", "subject": surface.id})
        return {"valid": not issues, "ground_model_id": self.id,
                "surface_count": len(self.surfaces), "borehole_count": len(self.boreholes),
                "issues": issues}
