"""Explicit architectural assemblies and dimension checks.

The kernel validates authored wall layer stacks, hosted opening stations and stair
geometry. It does not infer wall types/openings from CAD layers automatically and
it does not certify local building-code compliance without an adopted rule set.
"""
from __future__ import annotations
from dataclasses import dataclass
from math import hypot, isfinite
from typing import Iterable


@dataclass(frozen=True)
class WallLayer:
    material_id: str
    thickness_mm: float
    function: str = "core"

    def __post_init__(self):
        if not self.material_id or not self.function:
            raise ValueError("wall layer requires material identity and function")
        if not isfinite(self.thickness_mm) or self.thickness_mm <= 0:
            raise ValueError("wall layer thickness must be finite and positive")


@dataclass(frozen=True)
class CompositeWall:
    id: str
    axis: tuple[tuple[float, float, float], ...]
    base_z_mm: float
    height_mm: float
    layers: tuple[WallLayer, ...]
    level_id: str
    external: bool = False

    def __post_init__(self):
        if not self.id or not self.level_id or len(self.axis) < 2 or not self.layers:
            raise ValueError("composite wall requires ID, level, axis and layer stack")
        if not isfinite(self.base_z_mm) or not isfinite(self.height_mm) or self.height_mm <= 0:
            raise ValueError("wall base and positive height must be finite millimetres")
        for p in self.axis:
            if len(p) != 3 or not all(isfinite(v) for v in p):
                raise ValueError("wall axis must contain finite XYZ triples")
        if any(hypot(self.axis[i+1][0]-self.axis[i][0], self.axis[i+1][1]-self.axis[i][1]) <= 1e-9
                   for i in range(len(self.axis)-1)):
            raise ValueError("wall axis contains a zero-length plan segment")

    @property
    def length_mm(self):
        return sum(hypot(self.axis[i+1][0]-self.axis[i][0], self.axis[i+1][1]-self.axis[i][1])
                   for i in range(len(self.axis)-1))

    @property
    def thickness_mm(self):
        return sum(layer.thickness_mm for layer in self.layers)

    @property
    def gross_volume_mm3(self):
        return self.length_mm * self.height_mm * self.thickness_mm


@dataclass(frozen=True)
class HostedOpening:
    id: str
    host_wall_id: str
    centre_station_mm: float
    width_mm: float
    sill_mm: float
    head_mm: float
    kind: str = "opening"

    def __post_init__(self):
        if not self.id or not self.host_wall_id:
            raise ValueError("opening requires identity and host wall ID")
        if self.kind not in {"door", "window", "opening", "service_penetration"}:
            raise ValueError("unsupported opening kind")
        if not all(isfinite(v) for v in (self.centre_station_mm,self.width_mm,self.sill_mm,self.head_mm)):
            raise ValueError("opening dimensions must be finite")
        if self.centre_station_mm < 0 or self.width_mm <= 0 or self.sill_mm < 0 or self.head_mm <= self.sill_mm:
            raise ValueError("opening station/width/sill/head extents are invalid")


@dataclass(frozen=True)
class WallOpeningReport:
    wall_id: str
    length_mm: float
    gross_volume_mm3: float
    opening_area_mm2: float
    net_volume_mm3: float
    opening_ids: tuple[str, ...]
    findings: tuple[str, ...]


def validate_wall_openings(wall: CompositeWall, openings: Iterable[HostedOpening]) -> WallOpeningReport:
    hosted = [o for o in openings if o.host_wall_id == wall.id]
    findings=[]
    if len({o.id for o in hosted}) != len(hosted):
        raise ValueError("opening IDs must be unique per wall")
    intervals=[]
    opening_area=0.0
    for opening in hosted:
        left=opening.centre_station_mm-opening.width_mm/2
        right=opening.centre_station_mm+opening.width_mm/2
        if left < -1e-6 or right > wall.length_mm+1e-6:
            findings.append(f"{opening.id}: opening extends beyond host wall axis")
        if opening.head_mm > wall.height_mm+1e-6:
            findings.append(f"{opening.id}: opening head exceeds host wall height")
        for other_left,other_right,other_bottom,other_top,other_id in intervals:
            horizontal_overlap=min(right,other_right)-max(left,other_left)
            vertical_overlap=min(opening.head_mm,other_top)-max(opening.sill_mm,other_bottom)
            if horizontal_overlap > 1e-6 and vertical_overlap > 1e-6:
                findings.append(f"{opening.id}: opening overlaps hosted opening {other_id}")
        intervals.append((left,right,opening.sill_mm,opening.head_mm,opening.id))
        opening_area += opening.width_mm*(opening.head_mm-opening.sill_mm)
    gross=wall.gross_volume_mm3
    # Subtract opening voids only for their explicit wall thickness; out-of-bounds
    # openings remain findings and are excluded from any trusted net quantity.
    if findings:
        net=None
    else:
        net=gross-opening_area*wall.thickness_mm
        if net < -1e-6:
            findings.append("opening void volume exceeds wall gross volume")
            net=None
    return WallOpeningReport(wall.id,wall.length_mm,gross,opening_area,net,
                             tuple(sorted(o.id for o in hosted)),tuple(findings))


@dataclass(frozen=True)
class StairFlight:
    id: str
    riser_count: int
    total_rise_mm: float
    going_mm: float
    clear_width_mm: float
    headroom_mm: float
    landing_count: int = 0

    def __post_init__(self):
        if not self.id or self.riser_count < 1 or self.landing_count < 0:
            raise ValueError("stair requires ID, positive riser count and non-negative landing count")
        if not all(isfinite(v) for v in (self.total_rise_mm,self.going_mm,self.clear_width_mm,self.headroom_mm)):
            raise ValueError("stair dimensions must be finite")
        if min(self.total_rise_mm,self.going_mm,self.clear_width_mm,self.headroom_mm) <= 0:
            raise ValueError("stair dimensions must be positive")

    @property
    def riser_height_mm(self):
        return self.total_rise_mm/self.riser_count

    @property
    def going_sum_mm(self):
        return max(0,self.riser_count-1)*self.going_mm

    @property
    def comfort_sum_mm(self):
        return 2*self.riser_height_mm+self.going_mm


def validate_stair_flight(stair: StairFlight, *, min_riser_mm=None, max_riser_mm=None,
                          min_going_mm=None, min_width_mm=None, min_headroom_mm=None,
                          comfort_range_mm=None) -> tuple[str, ...]:
    """Check authored dimensions against caller-supplied project criteria only."""
    findings=[]
    checks=((min_riser_mm,stair.riser_height_mm,"RISER_TOO_LOW"),
            (max_riser_mm,stair.riser_height_mm,"RISER_TOO_HIGH"),
            (min_going_mm,stair.going_mm,"GOING_TOO_SHORT"),
            (min_width_mm,stair.clear_width_mm,"WIDTH_TOO_SMALL"),
            (min_headroom_mm,stair.headroom_mm,"HEADROOM_TOO_LOW"))
    for limit,value,code in checks:
        if limit is not None:
            if not isfinite(limit) or limit <= 0: raise ValueError("stair criteria must be finite and positive")
            if code=="RISER_TOO_HIGH" and value>limit: findings.append(code)
            elif code!="RISER_TOO_HIGH" and value<limit: findings.append(code)
    if comfort_range_mm is not None:
        low,high=comfort_range_mm
        if not (isfinite(low) and isfinite(high) and 0<low<=high):
            raise ValueError("comfort range must be a finite increasing pair")
        if not low <= stair.comfort_sum_mm <= high:
            findings.append("STAIR_COMFORT_SUM_OUTSIDE_PROJECT_CRITERIA")
    return tuple(findings)
