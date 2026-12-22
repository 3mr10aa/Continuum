"""Optional IfcOpenShell bridge for IFC4.3 inspection and round-trip auditing.

IfcOpenShell is an optional dependency. This module deliberately implements IFC
read/write and normalized element snapshots, not an automatic full IFC authoring
mapper from arbitrary CAD/model objects.
"""
from __future__ import annotations
import json
import hashlib
import subprocess
import sys
from pathlib import Path
from typing import Any

from ..stages.bim_roundtrip import IfcElementSnapshot, audit_round_trip


class IfcOpenShellAdapter:
    SUPPORTED_SCHEMA = "IFC4X3_ADD2"

    def __init__(self):
        try:
            import ifcopenshell
            import ifcopenshell.util.element
            import ifcopenshell.util.placement
            import ifcopenshell.geom
        except ImportError as exc:
            raise RuntimeError("IFC adapter requires optional packages: ifcopenshell") from exc
        self.ifcopenshell=ifcopenshell
        self.element_util=ifcopenshell.util.element
        self.placement_util=ifcopenshell.util.placement
        self.geometry_util=ifcopenshell.geom

    def open(self, path, *, require_ifc43=True):
        file_path=Path(path)
        if not file_path.is_file(): raise FileNotFoundError(file_path)
        model=self.ifcopenshell.open(str(file_path))
        schema=getattr(model,"schema",None)
        if callable(schema): schema=schema()
        schema=str(schema or "").upper()
        if require_ifc43 and "IFC4X3" not in schema:
            raise ValueError(f"expected IFC 4.3 schema; received {schema or 'unknown'}")
        return model

    @staticmethod
    def _plain(value):
        if value is None or isinstance(value,(str,int,float,bool)): return value
        if isinstance(value,dict): return {str(k):IfcOpenShellAdapter._plain(v) for k,v in value.items()}
        if isinstance(value,(tuple,list)): return [IfcOpenShellAdapter._plain(v) for v in value]
        if hasattr(value,"tolist"): return IfcOpenShellAdapter._plain(value.tolist())
        return str(value)

    def _representation_digest(self, entity):
        """Hash tessellated geometry deterministically; None means unavailable, never equal-proof."""
        if not getattr(entity, "Representation", None):
            return None
        settings=self.geometry_util.settings()
        try:
            shape=self.geometry_util.create_shape(settings, entity)
            geometry=shape.geometry
            vertices=list(getattr(geometry,"verts",()) or ())
            faces=list(getattr(geometry,"faces",()) or ())
            if not vertices or not faces:
                return None
            # Quantize coordinates to 1e-7 model units to suppress serializer noise.
            points=[tuple(round(float(vertices[i+j])*10_000_000) for j in range(3))
                    for i in range(0,len(vertices),3)]
            if len(vertices)%3 or len(faces)%3:
                return None
            triangles=[]
            for i in range(0,len(faces),3):
                tri=tuple(sorted(points[int(faces[i+j])] for j in range(3)))
                triangles.append(tri)
            # Canonical geometric triangles ignore vertex/index ordering and winding.
            payload=json.dumps(sorted(triangles),separators=(",",":"))
            return hashlib.sha256(payload.encode("utf-8")).hexdigest()
        except Exception:
            # Geometry failure must remain visible as an absent digest; the caller's
            # audit report records that geometry could not be compared.
            return None

    def snapshot(self, model):
        unit_map={}
        for assignment in model.by_type("IfcUnitAssignment"):
            for unit in assignment.Units or ():
                unit_type=getattr(unit,"UnitType",None) or unit.is_a()
                unit_name=getattr(unit,"Name",None) or getattr(unit,"Prefix",None) or unit.is_a()
                unit_map[str(unit_type)]=str(unit_name)
        snapshots=[]
        for entity in model.by_type("IfcProduct"):
            global_id=getattr(entity,"GlobalId",None)
            if not global_id: continue
            placement=()
            if getattr(entity,"ObjectPlacement",None):
                matrix=self.placement_util.get_local_placement(entity.ObjectPlacement)
                placement=tuple(float(v) for row in matrix for v in row)
            psets=self.element_util.get_psets(entity,should_inherit=True)
            inverse=[]
            for relation in model.get_inverse(entity):
                if relation.is_a().startswith("IfcRel"):
                    rel_id=getattr(relation,"GlobalId",None)
                    inverse.append(f"{relation.is_a()}:{rel_id or relation.id()}")
            snapshots.append(IfcElementSnapshot(
                global_id=str(global_id),ifc_class=entity.is_a(),
                name=getattr(entity,"Name",None),object_type=getattr(entity,"ObjectType",None),
                placement=placement,property_sets=self._plain(psets),
                quantities={},relationships=tuple(sorted(set(inverse))),
                unit_assignments=unit_map,representation_digest=self._representation_digest(entity)))
        if len({item.global_id for item in snapshots})!=len(snapshots):
            raise ValueError("IFC model contains duplicate GlobalIds")
        return tuple(sorted(snapshots,key=lambda item:item.global_id))

    def validate_schema(self, path, *, express_rules=True):
        """Run IfcOpenShell's documented schema validator via its CLI module."""
        command=[sys.executable,"-m","ifcopenshell.validate",str(Path(path))]
        if express_rules: command.append("--rules")
        command.append("--json")
        completed=subprocess.run(command,capture_output=True,text=True,check=False)
        return {"passed":completed.returncode==0,"return_code":completed.returncode,
                "stdout":completed.stdout,"stderr":completed.stderr,"command":command}

    def write_and_audit_round_trip(self, model, output_path, *, numeric_tolerance=1e-9):
        output=Path(output_path)
        output.parent.mkdir(parents=True,exist_ok=True)
        before=self.snapshot(model)
        model.write(str(output))
        returned_model=self.open(output,require_ifc43=True)
        after=self.snapshot(returned_model)
        report=audit_round_trip(before,after,numeric_tolerance=numeric_tolerance)
        missing=[x.global_id for x in before if x.representation_digest is None]
        return {"output_path":str(output),"report":report,
                "source_snapshot_count":len(before),"returned_snapshot_count":len(after),
                "geometry_representation_digest_checked":not missing,
                "geometry_digest_missing_global_ids":missing,
                "round_trip_gate_passed":report.passed and not missing,
                "gate_note":"A semantic match is not a full geometry round-trip pass when any source representation lacks a digest." if missing else "Semantic and tessellated geometry digests were compared."}


def probe_ifc_runtime():
    try:
        adapter=IfcOpenShellAdapter()
    except RuntimeError as exc:
        return {"available":False,"schema":"IFC4X3_ADD2","reason":str(exc)}
    return {"available":True,"schema":"IFC4X3_ADD2","adapter":"IfcOpenShellAdapter",
            "geometry_digest_checked":False}
