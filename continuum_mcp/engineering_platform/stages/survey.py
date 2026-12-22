"""Stage 2: survey control checks and profile chainage interpolation."""
from dataclasses import dataclass
from math import hypot, isfinite
@dataclass(frozen=True)
class ControlPoint:
    id: str; x: float; y: float; z: float; crs: str; horizontal_accuracy: float|None=None; vertical_accuracy: float|None=None
def validate_control_network(points, expected_crs, max_accuracy=None):
    points=list(points); findings=[]; ids=[p.id for p in points]
    if len(set(ids))!=len(ids): findings.append('duplicate control point IDs')
    for p in points:
        if not all(isfinite(v) for v in (p.x,p.y,p.z)):
            findings.append(f'{p.id}: non-finite coordinate')
        if p.crs!=expected_crs: findings.append(f'{p.id}: CRS mismatch')
        if max_accuracy is not None and (p.horizontal_accuracy is None or p.horizontal_accuracy>max_accuracy): findings.append(f'{p.id}: horizontal accuracy absent or outside tolerance')
    return tuple(findings)
def alignment_chainages(vertices):
    """Return cumulative 2D chainage at each (x,y) vertex; zero-length legs rejected."""
    pts=list(vertices)
    if len(pts)<2: raise ValueError('alignment requires at least two vertices')
    result=[0.0]
    for a,b in zip(pts,pts[1:]):
        d=hypot(b[0]-a[0],b[1]-a[1])
        if d<=0: raise ValueError('alignment contains a zero-length segment')
        result.append(result[-1]+d)
    return tuple(result)
