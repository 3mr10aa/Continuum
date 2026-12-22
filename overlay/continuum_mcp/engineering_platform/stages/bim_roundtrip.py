"""BIM identity/semantic round-trip audit and optional IFC 4.3 capability probe.

The snapshot audit is format-neutral. It measures exchange loss once two adapters
provide normalized snapshots; it does not itself parse or serialize IFC STEP files.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from math import isclose, isfinite
from typing import Any, Mapping


@dataclass(frozen=True)
class IfcElementSnapshot:
    global_id: str
    ifc_class: str
    name: str | None = None
    object_type: str | None = None
    placement: tuple[float, ...] = ()
    property_sets: Mapping[str, Any] = field(default_factory=dict)
    quantities: Mapping[str, Any] = field(default_factory=dict)
    relationships: tuple[str, ...] = ()
    unit_assignments: Mapping[str, str] = field(default_factory=dict)
    representation_digest: str | None = None

    def __post_init__(self):
        if not self.global_id or len(self.global_id) != 22:
            raise ValueError("IFC snapshot requires a 22-character GlobalId")
        if not self.ifc_class:
            raise ValueError("IFC snapshot requires an IFC class")
        if any(not isfinite(float(v)) for v in self.placement):
            raise ValueError("IFC placement values must be finite")


@dataclass(frozen=True)
class RoundTripIssue:
    global_id: str
    path: str
    code: str
    source_value: Any = None
    returned_value: Any = None


@dataclass(frozen=True)
class RoundTripReport:
    source_count: int
    returned_count: int
    preserved_count: int
    lost_global_ids: tuple[str, ...]
    added_global_ids: tuple[str, ...]
    issues: tuple[RoundTripIssue, ...]
    passed: bool


def _compare_value(global_id, path, left, right, tolerance, issues):
    if isinstance(left, bool) or isinstance(right, bool):
        if left != right:
            issues.append(RoundTripIssue(global_id,path,"VALUE_CHANGED",left,right))
        return
    if isinstance(left,(int,float)) and isinstance(right,(int,float)):
        if not (isfinite(float(left)) and isfinite(float(right))) or not isclose(float(left),float(right),rel_tol=tolerance,abs_tol=tolerance):
            issues.append(RoundTripIssue(global_id,path,"NUMERIC_VALUE_CHANGED",left,right))
        return
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        for key in sorted(set(left)|set(right),key=str):
            if key not in left:
                issues.append(RoundTripIssue(global_id,f"{path}.{key}","VALUE_ADDED",None,right[key]))
            elif key not in right:
                issues.append(RoundTripIssue(global_id,f"{path}.{key}","VALUE_LOST",left[key],None))
            else:
                _compare_value(global_id,f"{path}.{key}",left[key],right[key],tolerance,issues)
        return
    if isinstance(left,(list,tuple)) and isinstance(right,(list,tuple)):
        if len(left)!=len(right):
            issues.append(RoundTripIssue(global_id,path,"SEQUENCE_LENGTH_CHANGED",len(left),len(right)))
        for i,(a,b) in enumerate(zip(left,right)):
            _compare_value(global_id,f"{path}[{i}]",a,b,tolerance,issues)
        return
    if left != right:
        issues.append(RoundTripIssue(global_id,path,"VALUE_CHANGED",left,right))


def audit_round_trip(source_elements, returned_elements, *, numeric_tolerance=1e-9) -> RoundTripReport:
    """Compare normalized pre-export and post-import elements by immutable GlobalId."""
    if not isfinite(numeric_tolerance) or numeric_tolerance < 0:
        raise ValueError("numeric tolerance must be finite and non-negative")
    source=list(source_elements); returned=list(returned_elements)
    source_map={e.global_id:e for e in source}; returned_map={e.global_id:e for e in returned}
    if len(source_map)!=len(source) or len(returned_map)!=len(returned):
        raise ValueError("duplicate IFC GlobalIds detected; round-trip comparison is ambiguous")
    lost=tuple(sorted(set(source_map)-set(returned_map)))
    added=tuple(sorted(set(returned_map)-set(source_map)))
    issues=[]
    for gid in lost:
        issues.append(RoundTripIssue(gid,"GlobalId","ELEMENT_LOST",gid,None))
    for gid in added:
        issues.append(RoundTripIssue(gid,"GlobalId","UNEXPECTED_ELEMENT_ADDED",None,gid))
    fields=("ifc_class","name","object_type","placement","property_sets","quantities",
            "relationships","unit_assignments","representation_digest")
    for gid in sorted(set(source_map)&set(returned_map)):
        left,right=source_map[gid],returned_map[gid]
        for name in fields:
            if name == "relationships":
                before=set(left.relationships); after=set(right.relationships)
                for relation in sorted(before-after):
                    issues.append(RoundTripIssue(gid,"relationships","RELATIONSHIP_LOST",relation,None))
                for relation in sorted(after-before):
                    issues.append(RoundTripIssue(gid,"relationships","RELATIONSHIP_ADDED",None,relation))
            else:
                _compare_value(gid,name,getattr(left,name),getattr(right,name),numeric_tolerance,issues)
    issues=sorted(issues,key=lambda i:(i.global_id,i.path,i.code))
    return RoundTripReport(len(source),len(returned),len(set(source_map)&set(returned_map)),
                           lost,added,tuple(issues),not issues)


def probe_ifcopenshell_ifc43() -> dict:
    """Report whether a runtime IfcOpenShell build is present; never fake a fallback."""
    try:
        import ifcopenshell
    except ImportError:
        return {"available":False,"supported_schema":"IFC4X3_ADD2","reason":"ifcopenshell_not_installed"}
    version=getattr(ifcopenshell,"version",None)
    return {"available":True,"library_version":version,"supported_schema":"IFC4X3_ADD2",
            "read_write_verified":False,"ids_verified":False,
            "note":"Library availability is not proof of IFC 4.3 schema conformance or round-trip fidelity."}
