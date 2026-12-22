"""Auditable BIM quantity take-off using explicit element properties/geometry."""
from __future__ import annotations
from dataclasses import dataclass
from math import hypot, isfinite
from typing import Mapping
from ..core.contracts import canonical_digest


@dataclass(frozen=True)
class QuantityRule:
    id: str
    element_kind: str
    output_name: str
    method: str
    unit: str
    property_names: tuple[str, ...] = ()

    def __post_init__(self):
        supported={"property","axis_length","rectangular_area","rectangular_volume","count"}
        if not self.id or not self.element_kind or not self.output_name or not self.unit:
            raise ValueError("quantity rule requires identity, element kind, output and unit")
        if self.method not in supported:
            raise ValueError(f"unsupported quantity method: {self.method}")
        if self.method=="property" and len(self.property_names)!=1:
            raise ValueError("property quantity rule requires exactly one property name")
        if self.method=="rectangular_area" and len(self.property_names)!=2:
            raise ValueError("rectangular area rule requires two dimension property names")
        if self.method=="rectangular_volume" and len(self.property_names)!=3:
            raise ValueError("rectangular volume rule requires three dimension property names")


@dataclass(frozen=True)
class QuantityRecord:
    element_id: str
    rule_id: str
    quantity_name: str
    value: float
    unit: str
    method: str
    input_values: Mapping[str, float]
    source_evidence_ids: tuple[str, ...]
    derivation_digest: str


def extract_bim_quantities(elements, rules):
    """Apply deterministic, explicit take-off rules; absent data is never guessed."""
    items=list(elements); rule_list=list(rules)
    if len({r.id for r in rule_list})!=len(rule_list):
        raise ValueError("quantity rule IDs must be unique")
    records=[]; findings=[]
    for element in items:
        for rule in rule_list:
            if element.get("kind")!=rule.element_kind:
                continue
            props=element.get("properties",{})
            evidence=tuple(sorted(set(element.get("evidence_ids",()))))
            inputs={}; value=None
            try:
                if rule.method=="count":
                    value=1.0
                elif rule.method=="property":
                    key=rule.property_names[0]; raw=props.get(key)
                    if raw is None: raise KeyError(key)
                    inputs[key]=float(raw); value=inputs[key]
                elif rule.method in {"rectangular_area","rectangular_volume"}:
                    for key in rule.property_names:
                        raw=props.get(key)
                        if raw is None: raise KeyError(key)
                        inputs[key]=float(raw)
                        if not isfinite(inputs[key]) or inputs[key]<0: raise ValueError(key)
                    value=1.0
                    for v in inputs.values(): value*=v
                elif rule.method=="axis_length":
                    points=element.get("axis_points")
                    if not points or len(points)<2: raise KeyError("axis_points")
                    if any(len(p)<2 or not all(isfinite(float(v)) for v in p[:2]) for p in points):
                        raise ValueError("axis_points")
                    value=sum(hypot(float(b[0])-float(a[0]),float(b[1])-float(a[1])) for a,b in zip(points,points[1:]))
                    inputs={"vertex_count":float(len(points))}
                if not isfinite(value) or value<0:
                    raise ValueError("computed quantity is negative or non-finite")
            except (KeyError,TypeError,ValueError) as exc:
                findings.append({"element_id":str(element.get("id","")),"rule_id":rule.id,
                                 "code":"QUANTITY_INPUT_MISSING_OR_INVALID","detail":str(exc)})
                continue
            if rule.method!="count" and not evidence:
                findings.append({"element_id":str(element.get("id","")),"rule_id":rule.id,
                                 "code":"QUANTITY_SOURCE_EVIDENCE_MISSING","detail":"Measured quantity has no source evidence reference."})
                continue
            payload={"element_id":element.get("id"),"rule_id":rule.id,"quantity":rule.output_name,
                     "value":value,"unit":rule.unit,"method":rule.method,"inputs":inputs,
                     "source_evidence_ids":evidence}
            records.append(QuantityRecord(str(element.get("id","")),rule.id,rule.output_name,value,rule.unit,
                                          rule.method,inputs,evidence,canonical_digest(payload)))
    return tuple(records),tuple(findings)
