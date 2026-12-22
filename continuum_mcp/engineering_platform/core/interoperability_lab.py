"""Interoperability lab: canonical snapshots, semantic diffs and explicit round-trip gates."""
from dataclasses import dataclass
from typing import Any
import json, hashlib

def canonical_snapshot(elements):
    """Input is adapter-neutral mappings; caller must record source adapter and file digest."""
    out={}
    for e in elements:
        gid=e.get("global_id") or e.get("id")
        if not gid: raise ValueError("every exchanged element needs a stable id")
        if gid in out: raise ValueError(f"duplicate exchanged id: {gid}")
        out[gid]={"class":e.get("class"),"name":e.get("name"),
                  "properties":e.get("properties",{}),"geometry":e.get("geometry"),
                  "relationships":sorted(e.get("relationships",[]))}
    return out

def compare_snapshots(before,after,geometry_tolerance=0.0):
    if geometry_tolerance<0: raise ValueError("geometry tolerance must be nonnegative")
    b=canonical_snapshot(before); a=canonical_snapshot(after)
    missing=sorted(set(b)-set(a)); added=sorted(set(a)-set(b)); changes=[]
    for gid in sorted(set(a)&set(b)):
        x,y=b[gid],a[gid]
        for field in ("class","name","properties","geometry","relationships"):
            if x[field]!=y[field]:
                changes.append({"id":gid,"field":field,"before":x[field],"after":y[field]})
    # Geometry is exact unless an adapter supplies a separately computed metric; never invent a distance.
    geometry_changes=[c for c in changes if c["field"]=="geometry"]
    return {"passed":not missing and not added and not changes,
            "missing":missing,"added":added,"changes":changes,
            "geometry_tolerance_declared":geometry_tolerance,
            "geometry_tolerance_applied":False if geometry_changes else True,
            "note":"Tolerance requires adapter-provided geometric deviation metrics; raw payload equality is not a geometric proof."}

def interoperability_gate(report,required_checks):
    absent=[x for x in required_checks if report.get("checks",{}).get(x) is not True]
    return {"accepted":not absent,"missing_or_failed_checks":absent,
            "status":"roundtrip_passed" if not absent else "review_required"}
