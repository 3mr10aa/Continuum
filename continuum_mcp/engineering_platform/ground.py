"""Subsurface/geotechnical observations with explicit depth datum and evidence."""
from __future__ import annotations
from dataclasses import dataclass, field
from math import isfinite
from typing import Any
from .core.units import length_factor_to_mm

@dataclass(frozen=True)
class SoilStratum:
    id: str
    top_depth: float
    bottom_depth: float
    description: str
    classification_system: str | None = None
    classification_code: str | None = None
    properties: dict[str,Any] = field(default_factory=dict)
    evidence_refs: tuple[str,...] = ()
    def __post_init__(self):
        if not self.id or not self.description: raise ValueError("stratum id and description are required")
        if not isfinite(self.top_depth) or not isfinite(self.bottom_depth): raise ValueError("stratum depths must be finite")
        if self.top_depth<0 or self.bottom_depth<=self.top_depth: raise ValueError("stratum interval must satisfy 0 <= top < bottom")
        if not self.evidence_refs: raise ValueError("stratum description requires source evidence")

@dataclass(frozen=True)
class GroundwaterObservation:
    depth_below_collar: float
    observed_at: str
    method: str
    evidence_refs: tuple[str,...]
    stabilized: bool = False
    def __post_init__(self):
        if not isfinite(self.depth_below_collar) or self.depth_below_collar<0: raise ValueError("groundwater depth must be finite and non-negative")
        if not self.observed_at or not self.method or not self.evidence_refs: raise ValueError("groundwater observation requires date, method and evidence")

@dataclass(frozen=True)
class GeotechnicalBorehole:
    id: str
    x: float
    y: float
    collar_elevation: float
    total_depth: float
    horizontal_crs: str
    vertical_datum: str
    linear_unit: str
    strata: tuple[SoilStratum,...]
    source_refs: tuple[str,...]
    groundwater: tuple[GroundwaterObservation,...] = ()
    def __post_init__(self):
        if not self.id or not self.horizontal_crs or not self.vertical_datum: raise ValueError("borehole identity, CRS and vertical datum are required")
        if not all(isfinite(v) for v in (self.x,self.y,self.collar_elevation,self.total_depth)): raise ValueError("borehole coordinates and depths must be finite")
        if self.total_depth<=0: raise ValueError("borehole total depth must be positive")
        length_factor_to_mm(self.linear_unit)
        if not self.source_refs: raise ValueError("borehole requires source references")
        ordered=sorted(self.strata,key=lambda s:(s.top_depth,s.bottom_depth,s.id))
        if len({layer.id for layer in ordered}) != len(ordered):
            raise ValueError("stratum IDs must be unique within a borehole")
        for layer in ordered:
            if layer.bottom_depth>self.total_depth+1e-9: raise ValueError(f"stratum {layer.id} exceeds borehole total depth")
        for first,second in zip(ordered,ordered[1:]):
            if second.top_depth<first.bottom_depth-1e-9: raise ValueError(f"overlapping strata: {first.id} and {second.id}")
        for observation in self.groundwater:
            if observation.depth_below_collar>self.total_depth: raise ValueError("groundwater observation is below borehole termination")

    @property
    def strata_gaps(self) -> tuple[tuple[float,float],...]:
        ordered=sorted(self.strata,key=lambda s:s.top_depth)
        gaps=[]; cursor=0.0
        for layer in ordered:
            if layer.top_depth>cursor: gaps.append((cursor,layer.top_depth))
            cursor=max(cursor,layer.bottom_depth)
        if cursor<self.total_depth: gaps.append((cursor,self.total_depth))
        return tuple(gaps)

    def depth_to_elevation(self, depth: float) -> float:
        if not isfinite(depth) or depth<0 or depth>self.total_depth: raise ValueError("depth is outside the borehole")
        return self.collar_elevation-depth
