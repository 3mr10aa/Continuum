"""Native OpenCascade Technology (OCCT) adapter through OCP bindings.

This is a real BREP adapter (not a mesh proxy). The v0.7.0 adapter is fixed to
millimetres; STEP export is not an IFC or engineering-code validation.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
import math


@dataclass(frozen=True)
class ShapeReport:
    valid: bool
    linear_unit: str
    solids: int
    shells: int
    faces: int
    edges: int
    vertices: int
    volume: float | None
    surface_area: float
    bounds: tuple[float, float, float, float, float, float]
    center_of_mass: tuple[float, float, float] | None


class OpenCascadeAdapter:
    """Thin, fail-closed wrapper over OCP's OCCT BREP and STEP APIs."""

    def __init__(self, *, linear_unit: str = "mm"):
        if str(linear_unit).lower() != "mm":
            raise ValueError("v0.7.0 OCCT adapter uses millimetres; convert project coordinates explicitly before calling it")
        self.linear_unit = "mm"
        try:
            from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
            from OCP.BRepBndLib import BRepBndLib
            from OCP.BRepCheck import BRepCheck_Analyzer
            from OCP.BRepGProp import BRepGProp
            from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism, BRepPrimAPI_MakeSphere
            from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon, BRepBuilderAPI_MakeFace
            from OCP.Bnd import Bnd_Box
            from OCP.GProp import GProp_GProps
            from OCP.IFSelect import IFSelect_RetDone
            from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
            from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID, TopAbs_VERTEX
            from OCP.TopExp import TopExp_Explorer
            from OCP.gp import gp_Pnt, gp_Ax2, gp_Dir, gp_Vec, gp_Trsf
            from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
            from OCP.ShapeFix import ShapeFix_Shape
        except ImportError as exc:
            raise RuntimeError("OpenCascade adapter requires OCP (CadQuery OpenCascade bindings)") from exc
        self._api = locals()
        self.kernel_version = self._detect_version()

    @staticmethod
    def _detect_version() -> str:
        try:
            import OCP
            return str(getattr(OCP, "__version__", "unknown"))
        except Exception:
            return "unknown"

    @staticmethod
    def _positive_finite(value: float, name: str) -> float:
        value = float(value)
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be finite and greater than zero")
        return value

    def make_box(self, dx: float, dy: float, dz: float, origin=(0.0, 0.0, 0.0)):
        a = self._api
        dims = [self._positive_finite(v, n) for v, n in zip((dx, dy, dz), ("dx", "dy", "dz"))]
        if len(origin) != 3 or not all(math.isfinite(float(v)) for v in origin):
            raise ValueError("origin must contain three finite coordinates")
        return a["BRepPrimAPI_MakeBox"](a["gp_Pnt"](*map(float, origin)), *dims).Shape()

    def make_prism_from_polygon_xy(self, points, *, height: float, z_base: float = 0.0):
        """Create a solid prism from a simple XY polygon; all dimensions are mm."""
        a = self._api
        height = self._positive_finite(height, "height")
        z_base = float(z_base)
        if not math.isfinite(z_base):
            raise ValueError("z_base must be finite")
        from ..core.solid_model import validate_simple_polygon_xy
        coords = list(validate_simple_polygon_xy(points))
        polygon = a["BRepBuilderAPI_MakePolygon"]()
        for x, y in coords:
            polygon.Add(a["gp_Pnt"](x, y, z_base))
        polygon.Close()
        if not polygon.IsDone():
            raise ValueError("OpenCascade could not construct polygon wire")
        face_builder = a["BRepBuilderAPI_MakeFace"](polygon.Wire())
        if not face_builder.IsDone():
            raise ValueError("OpenCascade could not construct polygon face")
        shape = a["BRepPrimAPI_MakePrism"](face_builder.Face(), a["gp_Vec"](0.0, 0.0, height)).Shape()
        if shape.IsNull():
            raise RuntimeError("OpenCascade prism operation returned a null shape")
        return shape

    def make_sphere(self, radius: float, center=(0.0, 0.0, 0.0)):
        """Create an exact spherical BREP; radius and center coordinates are mm."""
        a = self._api
        radius = self._positive_finite(radius, "radius")
        if len(center) != 3 or not all(math.isfinite(float(v)) for v in center):
            raise ValueError("center must contain three finite coordinates")
        return a["BRepPrimAPI_MakeSphere"](a["gp_Pnt"](*map(float, center)), radius).Shape()

    def transform_rigid(self, shape, matrix, translation=(0.0, 0.0, 0.0)):
        """Apply a rigid 3D transform (orthonormal rotation plus translation)."""
        a = self._api
        if len(matrix) != 3 or any(len(row) != 3 for row in matrix) or len(translation) != 3:
            raise ValueError("matrix must be 3x3 and translation must be an XYZ triple")
        m = [[float(v) for v in row] for row in matrix]
        t = [float(v) for v in translation]
        if not all(math.isfinite(v) for row in m for v in row) or not all(math.isfinite(v) for v in t):
            raise ValueError("transform values must be finite")
        # Reject scale, shear and reflection. Those require explicit, separately
        # reviewed operations because they change physical dimensions/orientation.
        for i in range(3):
            for j in range(3):
                dot = sum(m[k][i] * m[k][j] for k in range(3))
                expected = 1.0 if i == j else 0.0
                if abs(dot - expected) > 1e-9:
                    raise ValueError("transform matrix must be an orthonormal rotation matrix")
        det = (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
               - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
               + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))
        if abs(det - 1.0) > 1e-9:
            raise ValueError("transform matrix must be a proper rotation (determinant +1)")
        transform = a["gp_Trsf"]()
        transform.SetValues(m[0][0], m[0][1], m[0][2], t[0],
                            m[1][0], m[1][1], m[1][2], t[1],
                            m[2][0], m[2][1], m[2][2], t[2])
        builder = a["BRepBuilderAPI_Transform"](shape, transform, True)
        if not builder.IsDone() or builder.Shape().IsNull():
            raise RuntimeError("OpenCascade rigid transform failed")
        return builder.Shape()

    def make_cylinder(self, radius: float, height: float, origin=(0.0, 0.0, 0.0), axis=(0.0, 0.0, 1.0)):
        a = self._api
        radius = self._positive_finite(radius, "radius")
        height = self._positive_finite(height, "height")
        if len(origin) != 3 or len(axis) != 3 or not all(math.isfinite(float(v)) for v in (*origin, *axis)):
            raise ValueError("origin and axis must contain finite triples")
        if math.sqrt(sum(float(v) ** 2 for v in axis)) <= 1e-15:
            raise ValueError("cylinder axis cannot be zero")
        ax = a["gp_Ax2"](a["gp_Pnt"](*map(float, origin)), a["gp_Dir"](*map(float, axis)))
        return a["BRepPrimAPI_MakeCylinder"](ax, radius, height).Shape()

    def boolean(self, operation: str, left, right, *, fuzzy_tolerance: float = 0.0):
        a = self._api
        builders = {"fuse": a["BRepAlgoAPI_Fuse"], "cut": a["BRepAlgoAPI_Cut"], "common": a["BRepAlgoAPI_Common"]}
        if operation not in builders:
            raise ValueError("operation must be one of: fuse, cut, common")
        fuzzy_tolerance = float(fuzzy_tolerance)
        if not math.isfinite(fuzzy_tolerance) or fuzzy_tolerance < 0:
            raise ValueError("fuzzy_tolerance must be finite and nonnegative")
        builder = builders[operation](left, right)
        if hasattr(builder, "SetNonDestructive"):
            builder.SetNonDestructive(True)
        if fuzzy_tolerance:
            builder.SetFuzzyValue(fuzzy_tolerance)
        builder.Build()
        if not builder.IsDone() or builder.Shape().IsNull():
            raise RuntimeError(f"OpenCascade {operation} operation did not produce a shape")
        return builder.Shape()

    def heal(self, shape, *, require_valid: bool = True):
        fixer = self._api["ShapeFix_Shape"](shape)
        fixer.Perform()
        healed = fixer.Shape()
        valid = self._api["BRepCheck_Analyzer"](healed).IsValid()
        if require_valid and not valid:
            raise ValueError("shape remains invalid after ShapeFix_Shape")
        return healed, {"valid": bool(valid), "fix_performed": True}

    def inspect(self, shape) -> ShapeReport:
        a = self._api
        if shape.IsNull():
            raise ValueError("cannot inspect a null shape")
        valid = bool(a["BRepCheck_Analyzer"](shape).IsValid())
        counts = {}
        for label, kind in (("solids", a["TopAbs_SOLID"]), ("shells", a["TopAbs_SHELL"]),
                            ("faces", a["TopAbs_FACE"]), ("edges", a["TopAbs_EDGE"]),
                            ("vertices", a["TopAbs_VERTEX"])):
            exp = a["TopExp_Explorer"](shape, kind)
            n = 0
            while exp.More():
                n += 1
                exp.Next()
            counts[label] = n
        if not any(counts.values()):
            raise ValueError("shape contains no geometric entities")
        box = a["Bnd_Box"]()
        a["BRepBndLib"].Add_s(shape, box)
        bounds = tuple(float(v) for v in box.Get())
        surface_props = a["GProp_GProps"]()
        a["BRepGProp"].SurfaceProperties_s(shape, surface_props)
        volume = None
        center = None
        if counts["solids"]:
            volume_props = a["GProp_GProps"]()
            a["BRepGProp"].VolumeProperties_s(shape, volume_props, True)
            volume = float(volume_props.Mass())
            c = volume_props.CentreOfMass()
            center = (float(c.X()), float(c.Y()), float(c.Z()))
        return ShapeReport(valid, self.linear_unit, counts["solids"], counts["shells"], counts["faces"],
                           counts["edges"], counts["vertices"], volume,
                           float(surface_props.Mass()), bounds, center)

    def read_step(self, path: str | Path):
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(path)
        if path.stat().st_size <= 0:
            raise ValueError(f"STEP file is empty: {path}")
        a = self._api
        reader = a["STEPControl_Reader"]()
        status = reader.ReadFile(str(path))
        if status != a["IFSelect_RetDone"]:
            raise ValueError(f"OpenCascade could not read STEP file: {path}")
        # OCCT's system length unit is millimetres; normalize STEP units on import.
        reader.SetSystemLengthUnit(1.0)
        transferred = reader.TransferRoots()
        if transferred <= 0:
            raise ValueError("STEP file contained no transferable roots")
        shape = reader.OneShape()
        if shape.IsNull():
            raise ValueError("STEP import produced a null shape")
        report = self.inspect(shape)
        if not report.valid or report.solids <= 0 or report.volume is None or report.volume <= 0:
            raise ValueError("STEP import did not produce a valid positive-volume solid BREP")
        return shape

    def write_step(self, shape, path: str | Path):
        path = Path(path)
        report = self.inspect(shape)
        if not report.valid or report.solids <= 0 or report.volume is None or report.volume <= 0:
            raise ValueError("STEP export requires a valid positive-volume solid BREP")
        path.parent.mkdir(parents=True, exist_ok=True)
        a = self._api
        writer = a["STEPControl_Writer"]()
        transfer_status = writer.Transfer(shape, a["STEPControl_AsIs"])
        if transfer_status != a["IFSelect_RetDone"]:
            raise RuntimeError("OpenCascade STEP transfer failed")
        status = writer.Write(str(path))
        if status != a["IFSelect_RetDone"] or not path.is_file() or path.stat().st_size == 0:
            raise RuntimeError("OpenCascade STEP write failed")
        # OCCT emits millimetre length units for the supported STEP writer configuration.
        with path.open("r", encoding="latin-1", errors="ignore") as stream:
            declares_mm = any("SI_UNIT(.MILLI.,.METRE.)" in line for line in stream)
        if not declares_mm:
            raise RuntimeError("STEP export did not declare millimetre length units; refusing ambiguous output")
        return {"path": str(path), "bytes": path.stat().st_size, "kernel_version": self.kernel_version,
                "linear_unit": self.linear_unit, "step_unit_declaration_verified": True}


def probe_opencascade() -> dict[str, Any]:
    try:
        adapter = OpenCascadeAdapter(linear_unit="mm")
        return {"available": True, "kernel": "OCCT", "binding": "OCP", "version": adapter.kernel_version}
    except RuntimeError as exc:
        return {"available": False, "kernel": "OCCT", "binding": "OCP", "reason": str(exc)}
