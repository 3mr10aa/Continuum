"""Native IFC semantic authoring through IfcOpenShell's public API.

IfcOpenShell remains an optional runtime dependency. This adapter authors an IFC
project, spatial hierarchy, products, property sets and (for simple walls) an
extruded wall representation. It is not an IDS/COBie certification service.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
import math


@dataclass
class IfcAuthoringSession:
    model: Any
    project: Any
    model_context: Any
    body_context: Any
    schema: str
    spatial: dict[str, Any] = field(default_factory=dict)
    created_products: list[Any] = field(default_factory=list)


class IfcNativeAuthoring:
    SUPPORTED_SCHEMA_PREFIX = "IFC4X3"

    def __init__(self, *, api_runner=None, ifcopenshell_module=None):
        if api_runner is None or ifcopenshell_module is None:
            try:
                import ifcopenshell
                import ifcopenshell.api
            except ImportError as exc:
                raise RuntimeError("native IFC authoring requires optional dependency ifcopenshell>=0.8") from exc
            self.ifcopenshell = ifcopenshell
            self.api_runner = ifcopenshell.api.run
        else:
            self.ifcopenshell = ifcopenshell_module
            self.api_runner = api_runner

    def _run(self, usecase: str, model, **kwargs):
        if usecase == "project.create_file":
            return self.api_runner(usecase, **kwargs)
        return self.api_runner(usecase, model, **kwargs)

    def create_project(self, name: str, *, schema: str = "IFC4X3") -> IfcAuthoringSession:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("project name is required")
        if not schema.upper().startswith(self.SUPPORTED_SCHEMA_PREFIX):
            raise ValueError("v0.8 authoring is restricted to IFC 4.3 schemas")
        model = self._run("project.create_file", None, version="IFC4X3")
        actual_schema = str(getattr(model, "schema", "") or "").upper()
        if not actual_schema.startswith(self.SUPPORTED_SCHEMA_PREFIX):
            raise RuntimeError(f"IfcOpenShell returned unexpected schema {actual_schema!r}")
        project = self._run("root.create_entity", model, ifc_class="IfcProject", name=name.strip())
        units = [
            self._run("unit.add_si_unit", model, unit_type="LENGTHUNIT"),
            self._run("unit.add_si_unit", model, unit_type="AREAUNIT"),
            self._run("unit.add_si_unit", model, unit_type="VOLUMEUNIT"),
        ]
        self._run("unit.assign_unit", model, units=units)
        model_context = self._run("context.add_context", model, context_type="Model")
        body_context = self._run("context.add_context", model, context_type="Model",
                                 context_identifier="Body", target_view="MODEL_VIEW", parent=model_context)
        return IfcAuthoringSession(model, project, model_context, body_context, actual_schema)

    def create_spatial_hierarchy(self, session: IfcAuthoringSession, *, site_name: str,
                                 building_name: str, storey_name: str, elevation_m: float = 0.0):
        if not all(isinstance(x, str) and x.strip() for x in (site_name, building_name, storey_name)):
            raise ValueError("site, building and storey names are required")
        if not math.isfinite(float(elevation_m)):
            raise ValueError("storey elevation must be finite")
        site = self._run("root.create_entity", session.model, ifc_class="IfcSite", name=site_name)
        building = self._run("root.create_entity", session.model, ifc_class="IfcBuilding", name=building_name)
        storey = self._run("root.create_entity", session.model, ifc_class="IfcBuildingStorey", name=storey_name)
        storey.Elevation = float(elevation_m)
        self._run("aggregate.assign_object", session.model, products=[site], relating_object=session.project)
        self._run("aggregate.assign_object", session.model, products=[building], relating_object=site)
        self._run("aggregate.assign_object", session.model, products=[storey], relating_object=building)
        session.spatial["site"], session.spatial["building"], session.spatial["storey"] = site, building, storey
        return dict(session.spatial)

    @staticmethod
    def _validate_properties(properties):
        if not isinstance(properties, dict):
            raise ValueError("properties must be a dictionary")
        for key, value in properties.items():
            if not isinstance(key, str) or not key.strip():
                raise ValueError("property names must be non-empty strings")
            if not (value is None or isinstance(value, (str, bool, int, float))):
                raise ValueError(f"property {key!r} must be a scalar IFC value")
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError(f"property {key!r} is non-finite")

    def add_product(self, session: IfcAuthoringSession, *, ifc_class: str, name: str,
                    properties: dict[str, Any] | None = None, tag: str | None = None,
                    placement_m=(0.0, 0.0, 0.0), wall_geometry: dict[str, float] | None = None,
                    pset_name: str = "Pset_ContinuumProperties"):
        if "storey" not in session.spatial:
            raise RuntimeError("create spatial hierarchy before authoring products")
        if ifc_class not in {"IfcWall", "IfcSlab", "IfcDoor", "IfcWindow", "IfcColumn", "IfcBeam", "IfcSpace", "IfcFlowSegment", "IfcFlowTerminal"}:
            raise ValueError("unsupported product class for this authoring adapter")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("product name is required")
        if len(placement_m) != 3 or not all(math.isfinite(float(v)) for v in placement_m):
            raise ValueError("placement_m must be a finite XYZ triple")
        properties = dict(properties or {})
        self._validate_properties(properties)
        product = self._run("root.create_entity", session.model, ifc_class=ifc_class,
                            name=name.strip(), predefined_type=None)
        if tag is not None:
            product.Tag = str(tag)
        self._run("spatial.assign_container", session.model, products=[product],
                  relating_structure=session.spatial["storey"])
        if properties:
            pset = self._run("pset.add_pset", session.model, product=product, name=pset_name)
            self._run("pset.edit_pset", session.model, pset=pset, properties=properties)
        if wall_geometry is not None:
            if ifc_class != "IfcWall":
                raise ValueError("wall_geometry is supported only for IfcWall")
            required = ("length_m", "height_m", "thickness_m")
            if set(wall_geometry) != set(required):
                raise ValueError(f"wall_geometry must contain exactly {required}")
            dims = {k: float(wall_geometry[k]) for k in required}
            if not all(math.isfinite(v) and v > 0 for v in dims.values()):
                raise ValueError("wall geometry dimensions must be finite and positive metres")
            representation = self._run("geometry.add_wall_representation", session.model,
                context=session.body_context, length=dims["length_m"], height=dims["height_m"],
                thickness=dims["thickness_m"])
            self._run("geometry.assign_representation", session.model, product=product,
                      representation=representation)
            try:
                import numpy as np
            except ImportError as exc:
                raise RuntimeError("wall placement requires optional dependency numpy") from exc
            matrix = np.eye(4, dtype=float)
            matrix[:3, 3] = [float(v) for v in placement_m]
            self._run("geometry.edit_object_placement", session.model, product=product,
                      matrix=matrix, is_si=True)
        session.created_products.append(product)
        return product

    def write(self, session: IfcAuthoringSession, path: str | Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        session.model.write(str(path))
        if not path.is_file() or path.stat().st_size == 0:
            raise RuntimeError("IfcOpenShell did not produce a non-empty IFC file")
        return {"path": str(path), "bytes": path.stat().st_size, "schema": session.schema,
                "products": len(session.created_products), "status": "authored_not_certified"}


def probe_ifc_authoring() -> dict[str, Any]:
    try:
        import ifcopenshell
        import ifcopenshell.api
        return {"available": True, "version": str(getattr(ifcopenshell, "version", "unknown")),
                "api": "ifcopenshell.api", "schema_target": "IFC4X3"}
    except ImportError:
        return {"available": False, "reason": "ifcopenshell is not installed", "schema_target": "IFC4X3"}
