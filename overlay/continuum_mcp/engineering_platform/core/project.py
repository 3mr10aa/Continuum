"""Project/site/building/level foundation with explicit spatial references."""
from __future__ import annotations
from dataclasses import dataclass, field
from math import isfinite
from typing import Any
from .contracts import UnitContext
from .coordinates import ReferenceFrame

@dataclass(frozen=True)
class ProjectLevel:
    id: str
    name: str
    elevation: float
    units: UnitContext
    usage: str = "unknown"
    def __post_init__(self):
        if not self.id or not self.name: raise ValueError("level id and name are required")
        if not isfinite(self.elevation): raise ValueError("level elevation must be finite")
        if self.units.to_mm is None: raise ValueError("level elevation requires a declared unit")

@dataclass(frozen=True)
class Building:
    id: str
    name: str
    site_id: str
    level_ids: tuple[str,...]
    usage: str = "unknown"
    def __post_init__(self):
        if not all((self.id,self.name,self.site_id)): raise ValueError("building identity and site reference are required")
        if not self.level_ids: raise ValueError("building requires at least one level")

@dataclass(frozen=True)
class Site:
    id: str
    name: str
    reference_frame: ReferenceFrame
    boundary_element_ids: tuple[str,...] = ()
    terrain_surface_ids: tuple[str,...] = ()
    def __post_init__(self):
        if not self.id or not self.name: raise ValueError("site id and name are required")

@dataclass
class ProjectModel:
    id: str
    name: str
    units: UnitContext
    sites: dict[str,Site] = field(default_factory=dict)
    buildings: dict[str,Building] = field(default_factory=dict)
    levels: dict[str,ProjectLevel] = field(default_factory=dict)
    schema: str = "continuum-project/1"
    revision: int = 0
    def __post_init__(self):
        if not self.id or not self.name: raise ValueError("project id and name are required")
    def add_site(self, site: Site):
        if site.id in self.sites: raise ValueError(f"duplicate site id: {site.id}")
        self.sites[site.id]=site; self.revision+=1
    def add_level(self, level: ProjectLevel):
        if level.id in self.levels: raise ValueError(f"duplicate level id: {level.id}")
        self.levels[level.id]=level; self.revision+=1
    def add_building(self, building: Building):
        if building.id in self.buildings: raise ValueError(f"duplicate building id: {building.id}")
        if building.site_id not in self.sites: raise KeyError(f"unknown site: {building.site_id}")
        missing=set(building.level_ids)-set(self.levels)
        if missing: raise KeyError(f"unknown levels: {sorted(missing)}")
        self.buildings[building.id]=building; self.revision+=1
    def validate(self) -> list[str]:
        issues=[]
        for b in self.buildings.values():
            if b.site_id not in self.sites: issues.append(f"BUILDING_SITE_MISSING:{b.id}")
            for lid in b.level_ids:
                if lid not in self.levels: issues.append(f"BUILDING_LEVEL_MISSING:{b.id}:{lid}")
        # Equal elevations are valid (e.g. adjacent buildings sharing a datum); uniqueness
        # is a project authoring rule, not a universal geometric invariant.
        return issues
