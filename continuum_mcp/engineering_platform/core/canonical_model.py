"""Canonical project graph with stable IDs, explicit units/CRS, typed relationships."""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
import json, hashlib
from typing import Any

class Relation(str,Enum):
    CONTAINS="contains"; HOSTS="hosts"; CONNECTS="connects"; SUPPORTS="supports"
    SERVES="serves"; DERIVED_FROM="derived_from"; DEPENDS_ON="depends_on"; LOCATED_IN="located_in"

@dataclass
class CanonicalObject:
    id: str
    ifc_class: str
    discipline: str
    properties: dict[str,Any]=field(default_factory=dict)
    geometry_ref: str|None=None
    unit_system: str|None=None
    crs: str|None=None
    evidence_ids: list[str]=field(default_factory=list)
    status: str="unverified"
    def __post_init__(self):
        if not self.id.strip() or not self.ifc_class.strip() or not self.discipline.strip(): raise ValueError("object identity, class and discipline are required")
        if self.status not in {"unverified","derived","reviewed","approved","rejected"}: raise ValueError("invalid status")

@dataclass(frozen=True)
class Relationship:
    source: str
    relation: Relation
    target: str
    evidence_ids: tuple[str,...]=()

class CanonicalProject:
    def __init__(self, project_id, units, crs):
        if not project_id or not units or not crs: raise ValueError("project id, units and CRS must be explicit")
        self.project_id=project_id; self.units=units; self.crs=crs
        self.objects={}; self.relationships=[]
    def add_object(self,obj):
        if obj.id in self.objects: raise ValueError(f"duplicate object id: {obj.id}")
        if obj.unit_system is None: obj.unit_system=self.units
        if obj.crs is None: obj.crs=self.crs
        self.objects[obj.id]=obj
    def relate(self,rel):
        if rel.source not in self.objects or rel.target not in self.objects: raise ValueError("relationship endpoint missing")
        if rel.source==rel.target: raise ValueError("self relationship is not allowed")
        if rel not in self.relationships: self.relationships.append(rel)
    def validate(self):
        errors=[]
        for r in self.relationships:
            if r.source not in self.objects or r.target not in self.objects: errors.append("dangling relationship")
        for o in self.objects.values():
            if not o.evidence_ids and o.status in {"reviewed","approved"}: errors.append(f"{o.id}: approval without evidence")
            if o.crs!=self.crs: errors.append(f"{o.id}: CRS mismatch")
        return {"valid":not errors,"errors":errors,"objects":len(self.objects),"relationships":len(self.relationships)}
    def canonical_dict(self):
        return {"project_id":self.project_id,"units":self.units,"crs":self.crs,
          "objects":[vars(self.objects[k]) for k in sorted(self.objects)],
          "relationships":[{"source":r.source,"relation":r.relation.value,"target":r.target,"evidence_ids":list(r.evidence_ids)}
                           for r in sorted(self.relationships,key=lambda x:(x.source,x.relation.value,x.target))]}
    def digest(self):
        raw=json.dumps(self.canonical_dict(),sort_keys=True,separators=(",",":"),default=str).encode()
        return hashlib.sha256(raw).hexdigest()
