"""Explicit coordinate reference frames and validated affine transforms.

Coordinates are never relabelled as another CRS. A transform must be supplied when
frames differ. Matrices are row-major 4x4 homogeneous affine transforms.
"""
from __future__ import annotations
from dataclasses import dataclass
from math import isfinite
from typing import Iterable, Tuple

Matrix4 = Tuple[float, ...]


def _det3(m: Matrix4) -> float:
    a,b,c,d,e,f,g,h,i = m[0],m[1],m[2],m[4],m[5],m[6],m[8],m[9],m[10]
    return a*(e*i-f*h)-b*(d*i-f*g)+c*(d*h-e*g)


@dataclass(frozen=True)
class ReferenceFrame:
    id: str
    horizontal_crs: str
    vertical_datum: str
    linear_unit: str
    coordinate_epoch: float | None = None
    axis_order: str = "x,y,z"
    local_origin: tuple[float,float,float] = (0.0,0.0,0.0)

    def __post_init__(self):
        if not self.id.strip(): raise ValueError("reference frame id is required")
        if not self.horizontal_crs.strip(): raise ValueError("horizontal CRS is required")
        if not self.vertical_datum.strip(): raise ValueError("vertical datum is required")
        if not self.linear_unit.strip(): raise ValueError("linear unit is required")
        if self.coordinate_epoch is not None and not isfinite(self.coordinate_epoch):
            raise ValueError("coordinate epoch must be finite")
        if len(self.local_origin) != 3 or not all(isfinite(v) for v in self.local_origin):
            raise ValueError("local_origin must contain three finite coordinates")


@dataclass(frozen=True)
class CoordinateTransform:
    id: str
    source_frame_id: str
    target_frame_id: str
    matrix: Matrix4
    operation: str
    authority: str
    accuracy_m: float | None = None

    def __post_init__(self):
        if len(self.matrix) != 16 or not all(isfinite(v) for v in self.matrix):
            raise ValueError("transform matrix must contain 16 finite values")
        if any(abs(self.matrix[i]-v) > 1e-12 for i,v in zip((12,13,14,15),(0,0,0,1))):
            raise ValueError("only affine homogeneous transforms are supported")
        if abs(_det3(self.matrix)) < 1e-15:
            raise ValueError("transform linear component is singular")
        if not self.source_frame_id or not self.target_frame_id or not self.authority:
            raise ValueError("transform source, target and authority are required")
        if self.accuracy_m is not None and (not isfinite(self.accuracy_m) or self.accuracy_m < 0):
            raise ValueError("accuracy_m must be finite and non-negative")

    def apply(self, xyz: Iterable[float]) -> tuple[float,float,float]:
        x,y,z = tuple(xyz)
        if not all(isfinite(v) for v in (x,y,z)): raise ValueError("point coordinates must be finite")
        m=self.matrix
        return (m[0]*x+m[1]*y+m[2]*z+m[3],
                m[4]*x+m[5]*y+m[6]*z+m[7],
                m[8]*x+m[9]*y+m[10]*z+m[11])

    def inverse(self, *, transform_id: str | None = None) -> "CoordinateTransform":
        m=self.matrix
        a,b,c,d,e,f,g,h,i = m[0],m[1],m[2],m[4],m[5],m[6],m[8],m[9],m[10]
        det=_det3(m)
        inv=( (e*i-f*h)/det, (c*h-b*i)/det, (b*f-c*e)/det,
              (f*g-d*i)/det, (a*i-c*g)/det, (c*d-a*f)/det,
              (d*h-e*g)/det, (b*g-a*h)/det, (a*e-b*d)/det )
        tx,ty,tz=m[3],m[7],m[11]
        t=(-inv[0]*tx-inv[1]*ty-inv[2]*tz,
           -inv[3]*tx-inv[4]*ty-inv[5]*tz,
           -inv[6]*tx-inv[7]*ty-inv[8]*tz)
        matrix=(inv[0],inv[1],inv[2],t[0], inv[3],inv[4],inv[5],t[1], inv[6],inv[7],inv[8],t[2], 0,0,0,1)
        return CoordinateTransform(transform_id or self.id+":inverse",self.target_frame_id,self.source_frame_id,
                                   matrix,"inverse("+self.operation+")",self.authority,self.accuracy_m)

    def then(self, next_transform: "CoordinateTransform", *, transform_id: str) -> "CoordinateTransform":
        if self.target_frame_id != next_transform.source_frame_id:
            raise ValueError("coordinate transform chain has incompatible frames")
        a,b=self.matrix,next_transform.matrix
        out=[]
        for r in range(4):
            for c in range(4): out.append(sum(b[r*4+k]*a[k*4+c] for k in range(4)))
        accuracy=None if self.accuracy_m is None or next_transform.accuracy_m is None else (self.accuracy_m**2+next_transform.accuracy_m**2)**0.5
        return CoordinateTransform(transform_id,self.source_frame_id,next_transform.target_frame_id,tuple(out),
                                   self.operation+" -> "+next_transform.operation,
                                   self.authority+";"+next_transform.authority,accuracy)


def require_transform(source: ReferenceFrame, target: ReferenceFrame,
                      transform: CoordinateTransform | None) -> None:
    if source.id == target.id: return
    if transform is None:
        raise ValueError("coordinate frames differ; explicit transform required")
    if transform.source_frame_id != source.id or transform.target_frame_id != target.id:
        raise ValueError("provided transform does not connect requested frames")
