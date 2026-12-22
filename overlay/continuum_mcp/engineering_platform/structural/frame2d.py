"""Linear-elastic planar frame finite elements (Euler-Bernoulli, 3 DOF/node).

Scope and honesty notes
-----------------------
* Small-displacement, linear-elastic, prismatic Euler-Bernoulli members with
  axial deformation included. Shear deformation (Timoshenko) is not included;
  for the slenderness range where a plane frame is normally used (span/depth
  above about 10) the error in deflection is below ~1-2 %.
* Consistent (work-equivalent) member load vectors are integrated with
  4-point Gauss-Legendre quadrature, which is exact for the cubic Hermitian
  shape functions carrying a linearly varying load.
* Sign conventions, used by every downstream design routine:
    - local x runs from the start node to the end node;
    - local y is local x rotated +90 degrees (counter-clockwise);
    - nodal DOF order is (u along local x, v along local y, rotation rz +CCW);
    - member end forces are the forces the nodes apply to the member;
    - internal M(x) is sagging-positive, V(x) = dM/dx, N(x) tension-positive.

The solver reports a singular matrix instead of guessing; a mechanism in the
analytical model is an error in the model, never a numerical detail.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from math import hypot, isfinite, inf
from typing import Iterable, Mapping, Sequence

from .linalg import (SingularMatrixError, add_scaled, matvec, max_abs, solve,
                     zeros)

# 4-point Gauss-Legendre on [0, 1]: exact for polynomials of degree <= 7.
_GAUSS_XI = (0.06943184420297371, 0.33000947820757187,
             0.6699905217924281, 0.9305681557970262)
_GAUSS_W = (0.1739274225687269, 0.3260725774312731,
            0.3260725774312731, 0.1739274225687269)


@dataclass(frozen=True)
class Node2D:
    id: str
    x: float
    y: float

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id.strip():
            raise ValueError("node id is required")
        if not (isfinite(self.x) and isfinite(self.y)):
            raise ValueError(f"node {self.id}: coordinates must be finite")


@dataclass(frozen=True)
class Member2D:
    """Prismatic member. Units are consistent: N, mm, MPa (N/mm2), mm4."""

    id: str
    start: str
    end: str
    elastic_modulus: float
    area: float
    inertia: float
    label: str = ""

    def __post_init__(self) -> None:
        if not self.id.strip():
            raise ValueError("member id is required")
        if not self.start.strip() or not self.end.strip():
            raise ValueError(f"member {self.id}: both end nodes are required")
        if self.start == self.end:
            raise ValueError(f"member {self.id}: a member cannot start and end on the same node")
        for name, value in (("E", self.elastic_modulus), ("A", self.area), ("I", self.inertia)):
            if not isfinite(value) or value <= 0.0:
                raise ValueError(f"member {self.id}: {name} must be finite and positive")


@dataclass(frozen=True)
class Support2D:
    """Restraint definition per DOF.

    ``True`` fixes the DOF, ``False``/``None`` leaves it free, a positive float
    is a translational/rotational spring stiffness in N/mm or N.mm/rad.
    """

    node_id: str
    ux: bool | float | None = True
    uy: bool | float | None = True
    rz: bool | float | None = False

    def stiffness(self, dof: str) -> float | None:
        value = getattr(self, dof)
        if value is None or value is False:
            return None
        if value is True:
            return inf
        if not isfinite(value) or value <= 0.0:
            raise ValueError(f"support {self.node_id}: {dof} spring stiffness must be positive")
        return float(value)


@dataclass(frozen=True)
class NodalLoad2D:
    node_id: str
    fx: float = 0.0
    fy: float = 0.0
    mz: float = 0.0

    def __post_init__(self) -> None:
        if not self.node_id.strip():
            raise ValueError("nodal load requires a node id")
        if not all(isfinite(v) for v in (self.fx, self.fy, self.mz)):
            raise ValueError(f"nodal load on {self.node_id}: components must be finite")


@dataclass(frozen=True)
class UniformLoad2D:
    """Linearly varying load over the full member length, local axes.

    ``wy_start``/``wy_end`` act in +local y, ``wx_*`` in +local x (axial).
    Values are force per unit length (N/mm).
    """

    member_id: str
    wy_start: float = 0.0
    wy_end: float | None = None
    wx_start: float = 0.0
    wx_end: float | None = None

    def __post_init__(self) -> None:
        if not self.member_id.strip():
            raise ValueError("uniform load requires a member id")
        for name, value in (("wy_start", self.wy_start), ("wx_start", self.wx_start)):
            if not isfinite(value):
                raise ValueError(f"uniform load on {self.member_id}: {name} must be finite")
        for name in ("wy_end", "wx_end"):
            value = getattr(self, name)
            if value is not None and not isfinite(value):
                raise ValueError(f"uniform load on {self.member_id}: {name} must be finite")

    def w_y(self, xi: float) -> float:
        end = self.wy_start if self.wy_end is None else self.wy_end
        return self.wy_start + (end - self.wy_start) * xi

    def w_x(self, xi: float) -> float:
        end = self.wx_start if self.wx_end is None else self.wx_end
        return self.wx_start + (end - self.wx_start) * xi


@dataclass(frozen=True)
class PointLoad2D:
    """Concentrated load at ``position`` (mm from the start node), local axes."""

    member_id: str
    position: float
    wy: float = 0.0
    wx: float = 0.0

    def __post_init__(self) -> None:
        if not self.member_id.strip():
            raise ValueError("point load requires a member id")
        if not isfinite(self.position) or self.position < 0.0:
            raise ValueError(f"point load on {self.member_id}: position must be finite and non-negative")
        if not (isfinite(self.wy) and isfinite(self.wx)):
            raise ValueError(f"point load on {self.member_id}: components must be finite")


@dataclass(frozen=True)
class Frame2DModel:
    nodes: tuple[Node2D, ...]
    members: tuple[Member2D, ...]
    supports: tuple[Support2D, ...]
    loads: tuple[object, ...] = ()

    def __post_init__(self) -> None:
        node_ids = [n.id for n in self.nodes]
        if len(set(node_ids)) != len(node_ids):
            raise ValueError("node ids must be unique")
        member_ids = [m.id for m in self.members]
        if len(set(member_ids)) != len(member_ids):
            raise ValueError("member ids must be unique")
        if not self.nodes or not self.members:
            raise ValueError("a frame requires at least one node and one member")
        known = set(node_ids)
        for m in self.members:
            if m.start not in known or m.end not in known:
                raise ValueError(f"member {m.id} references an unknown node")
        for s in self.supports:
            if s.node_id not in known:
                raise ValueError(f"support references unknown node {s.node_id}")
        for load in self.loads:
            if isinstance(load, NodalLoad2D):
                if load.node_id not in known:
                    raise ValueError(f"nodal load references unknown node {load.node_id}")
            elif isinstance(load, (UniformLoad2D, PointLoad2D)):
                if load.member_id not in member_ids:
                    raise ValueError(f"member load references unknown member {load.member_id}")

    def with_loads(self, loads: Iterable[object]) -> "Frame2DModel":
        return replace(self, loads=tuple(loads))

    def node(self, node_id: str) -> Node2D:
        for n in self.nodes:
            if n.id == node_id:
                return n
        raise KeyError(node_id)

    def member(self, member_id: str) -> Member2D:
        for m in self.members:
            if m.id == member_id:
                return m
        raise KeyError(member_id)

    def length(self, member_id: str) -> float:
        m = self.member(member_id)
        a, b = self.node(m.start), self.node(m.end)
        return hypot(b.x - a.x, b.y - a.y)


@dataclass(frozen=True)
class Frame2DResult:
    model: Frame2DModel
    displacements: Mapping[str, tuple[float, float, float]]
    reactions: Mapping[str, tuple[float, float, float]]
    member_end_forces: Mapping[str, tuple[float, float, float, float, float, float]]
    max_free_residual: float
    equilibrium: tuple[float, float, float]
    strain_energy: float
    solver: str = "continuum_frame2d_euler_bernoulli"

    # -- convenience -----------------------------------------------------
    def displacement(self, node_id: str) -> tuple[float, float, float]:
        return self.displacements[node_id]

    def diagram(self, member_id: str, samples: int = 11) -> list[tuple[float, float, float, float]]:
        """Return [(x, N, V, M)] along the member, x in mm from the start node."""
        if samples < 2:
            raise ValueError("a diagram needs at least two sample points")
        model = self.model
        member = model.member(member_id)
        length = model.length(member_id)
        q = self.member_end_forces[member_id]
        wy = [ld for ld in model.loads if isinstance(ld, UniformLoad2D) and ld.member_id == member_id]
        point = [ld for ld in model.loads if isinstance(ld, PointLoad2D) and ld.member_id == member_id]
        out = []
        for i in range(samples):
            x = length * i / (samples - 1)
            n_axial = q[3]
            v_trans = q[4]
            moment = q[5] + q[4] * (length - x)
            for ld in wy:
                # integral from x to L of w(s) ds and of w(s)(s-x) ds
                xi_x = x / length
                a, b = ld.w_y(xi_x), ld.w_y(1.0)
                span = length - x
                mean_w = 0.5 * (a + b)
                v_trans += mean_w * span
                # integral of w(s)(s-x) over [x, L] for a linearly varying w
                moment += mean_w * span * span / 2.0 + (b - a) * span * span / 12.0
                ax_a, ax_b = ld.w_x(xi_x), ld.w_x(1.0)
                n_axial += 0.5 * (ax_a + ax_b) * span
            for ld in point:
                if ld.position >= x - 1e-12:
                    v_trans += ld.wy
                    moment += ld.wy * (ld.position - x)
                    n_axial += ld.wx
            out.append((x, n_axial, -v_trans, moment))
        return out


# ---------------------------------------------------------------- element ---

def local_stiffness(member: Member2D, length: float) -> list[list[float]]:
    e, a, i = member.elastic_modulus, member.area, member.inertia
    ea_l = e * a / length
    ei = e * i
    l2, l3 = length * length, length ** 3
    return [
        [ea_l, 0.0, 0.0, -ea_l, 0.0, 0.0],
        [0.0, 12 * ei / l3, 6 * ei / l2, 0.0, -12 * ei / l3, 6 * ei / l2],
        [0.0, 6 * ei / l2, 4 * ei / length, 0.0, -6 * ei / l2, 2 * ei / length],
        [-ea_l, 0.0, 0.0, ea_l, 0.0, 0.0],
        [0.0, -12 * ei / l3, -6 * ei / l2, 0.0, 12 * ei / l3, -6 * ei / l2],
        [0.0, 6 * ei / l2, 2 * ei / length, 0.0, -6 * ei / l2, 4 * ei / length],
    ]


def transformation(cosine: float, sine: float) -> list[list[float]]:
    block = [[cosine, sine, 0.0], [-sine, cosine, 0.0], [0.0, 0.0, 1.0]]
    t = zeros(6)
    for base in (0, 3):
        for i in range(3):
            for j in range(3):
                t[base + i][base + j] = block[i][j]
    return t


def _shape_v(xi: float, length: float) -> tuple[float, float, float, float]:
    """Hermitian transverse shape functions for DOF (v1, rz1, v2, rz2)."""
    x2, x3 = xi * xi, xi ** 3
    return (1.0 - 3.0 * x2 + 2.0 * x3,
            length * (xi - 2.0 * x2 + x3),
            3.0 * x2 - 2.0 * x3,
            length * (-x2 + x3))


def consistent_load_vector(member_id: str, length: float, loads: Sequence[object]) -> list[float]:
    """Work-equivalent nodal load vector in local coordinates (6 values).

    Quadrature over the member for distributed loads, closed form for point
    loads (a point load is a singularity, not an integrable function).
    """
    feq = [0.0] * 6
    for ld in loads:
        if isinstance(ld, UniformLoad2D) and ld.member_id == member_id:
            for xi, w in zip(_GAUSS_XI, _GAUSS_W):
                n1, n2, n3, n4 = _shape_v(xi, length)
                wy = ld.w_y(xi)
                feq[1] += w * wy * n1 * length
                feq[2] += w * wy * n2 * length
                feq[4] += w * wy * n3 * length
                feq[5] += w * wy * n4 * length
                wx = ld.w_x(xi)
                feq[0] += w * wx * (1.0 - xi) * length
                feq[3] += w * wx * xi * length
        elif isinstance(ld, PointLoad2D) and ld.member_id == member_id:
            if ld.position > length + 1e-9:
                raise ValueError(f"point load on {member_id} lies outside the member")
            xi = min(max(ld.position / length, 0.0), 1.0)
            n1, n2, n3, n4 = _shape_v(xi, length)
            feq[1] += ld.wy * n1
            feq[2] += ld.wy * n2
            feq[4] += ld.wy * n3
            feq[5] += ld.wy * n4
            feq[0] += ld.wx * (1.0 - xi)
            feq[3] += ld.wx * xi
    return feq


def _member_local_geometry(model: Frame2DModel, member: Member2D) -> tuple[float, float, float]:
    a, b = model.node(member.start), model.node(member.end)
    dx, dy = b.x - a.x, b.y - a.y
    length = hypot(dx, dy)
    if length <= 1e-9:
        raise ValueError(f"member {member.id} has zero length")
    return length, dx / length, dy / length


# ------------------------------------------------------------------ solve ---

def analyze(model: Frame2DModel) -> Frame2DResult:
    """Assemble and solve the plane frame. Raises SingularMatrixError on a mechanism."""
    node_ids = sorted(n.id for n in model.nodes)
    dof = {nid: (3 * i, 3 * i + 1, 3 * i + 2) for i, nid in enumerate(node_ids)}
    size = 3 * len(node_ids)
    kg = zeros(size)
    f_global = [0.0] * size
    element: dict[str, tuple[list[int], list[list[float]], list[list[float]], list[float]]] = {}

    for member in model.members:
        length, c, s = _member_local_geometry(model, member)
        kl = local_stiffness(member, length)
        t = transformation(c, s)
        indices = list(dof[member.start]) + list(dof[member.end])
        # kg_element = T^T kl T
        # kg_element = T^T kl T, because u_local = T u_global
        for i in range(6):
            for j in range(6):
                value = 0.0
                for k in range(6):
                    tk = t[k]
                    tik = tk[i]
                    if tik == 0.0:
                        continue
                    for m in range(6):
                        value += tik * kl[k][m] * t[m][j]
                kg[indices[i]][indices[j]] += value
        feq_local = consistent_load_vector(member.id, length, model.loads)
        # the load vector comes back in local components; the global vector needs T^T f_local
        feq = [sum(t[k][i] * feq_local[k] for k in range(6)) for i in range(6)]
        element[member.id] = (indices, t, kl, feq_local)
        for i, gi in enumerate(indices):
            f_global[gi] += feq[i]

    for load in model.loads:
        if isinstance(load, NodalLoad2D):
            iu, iv, ir = dof[load.node_id]
            f_global[iu] += load.fx
            f_global[iv] += load.fy
            f_global[ir] += load.mz

    # Restraints and springs.
    spring_stiffness = [0.0] * size
    fixed: set[int] = set()
    for support in model.supports:
        for name, index in zip(("ux", "uy", "rz"), dof[support.node_id]):
            k = support.stiffness(name)
            if k is None:
                continue
            if k == inf:
                fixed.add(index)
            else:
                spring_stiffness[index] += k
    for index, k in enumerate(spring_stiffness):
        if k:
            kg[index][index] += k

    free = [i for i in range(size) if i not in fixed]
    if not fixed:
        raise SingularMatrixError("the model has no fixed degree of freedom: the stiffness matrix would be singular")
    kff = [[kg[i][j] for j in free] for i in free]
    ff = [f_global[i] for i in free]
    u = [0.0] * size
    if free:
        solved = solve(kff, ff)
        for index, value in zip(free, solved):
            u[index] = value

    ku = matvec(kg, u)
    residual = [ku[i] - f_global[i] for i in range(size)]
    reactions = {}
    for support in model.supports:
        iu, iv, ir = dof[support.node_id]
        rx, ry, rm = 0.0, 0.0, 0.0
        if support.stiffness("ux") is not None:
            rx = residual[iu] - spring_stiffness[iu] * u[iu]
        if support.stiffness("uy") is not None:
            ry = residual[iv] - spring_stiffness[iv] * u[iv]
        if support.stiffness("rz") is not None:
            rm = residual[ir] - spring_stiffness[ir] * u[ir]
        reactions[support.node_id] = (rx, ry, rm)

    end_forces: dict[str, tuple[float, float, float, float, float, float]] = {}
    for member in model.members:
        indices, t, kl, feq = element[member.id]
        ug = [u[i] for i in indices]
        ul = [sum(t[i][j] * ug[j] for j in range(6)) for i in range(6)]
        q = [sum(kl[i][j] * ul[j] for j in range(6)) - feq[i] for i in range(6)]
        end_forces[member.id] = tuple(q)

    # Independent global equilibrium audit of the returned fields.
    sum_fx = sum(ld.fx for ld in model.loads if isinstance(ld, NodalLoad2D))
    sum_fy = sum(ld.fy for ld in model.loads if isinstance(ld, NodalLoad2D))
    sum_m = sum(ld.mz + model.node(ld.node_id).x * ld.fy - model.node(ld.node_id).y * ld.fx
                for ld in model.loads if isinstance(ld, NodalLoad2D))
    for ld in model.loads:
        if isinstance(ld, UniformLoad2D):
            length, c, s = _member_local_geometry(model, model.member(ld.member_id))
            start = model.node(model.member(ld.member_id).start)
            w_y_avg = 0.5 * (ld.w_y(0.0) + ld.w_y(1.0))
            w_x_avg = 0.5 * (ld.w_x(0.0) + ld.w_x(1.0))
            fx = (w_x_avg * c - w_y_avg * s) * length
            fy = (w_x_avg * s + w_y_avg * c) * length
            xm = start.x + c * length / 2.0
            ym = start.y + s * length / 2.0
            sum_fx += fx
            sum_fy += fy
            sum_m += xm * fy - ym * fx
        elif isinstance(ld, PointLoad2D):
            length, c, s = _member_local_geometry(model, model.member(ld.member_id))
            start = model.node(model.member(ld.member_id).start)
            fx = ld.wx * c - ld.wy * s
            fy = ld.wx * s + ld.wy * c
            xm = start.x + c * ld.position
            ym = start.y + s * ld.position
            sum_fx += fx
            sum_fy += fy
            sum_m += xm * fy - ym * fx
    for nid, (rx, ry, rm) in reactions.items():
        node = model.node(nid)
        sum_fx += rx
        sum_fy += ry
        sum_m += rm + node.x * ry - node.y * rx

    energy = 0.5 * sum(u[i] * ku[i] for i in range(size))
    return Frame2DResult(
        model=model,
        displacements={nid: tuple(u[d] for d in dof[nid]) for nid in node_ids},
        reactions=reactions,
        member_end_forces=end_forces,
        max_free_residual=max_abs(residual[i] for i in free),
        equilibrium=(sum_fx, sum_fy, sum_m),
        strain_energy=energy,
    )


def analyze_cases(model: Frame2DModel,
                  cases: Mapping[str, Sequence[object]]) -> dict[str, Frame2DResult]:
    """Solve one model once per load case (the model's own loads are ignored)."""
    if not cases:
        raise ValueError("at least one load case is required")
    return {name: analyze(model.with_loads(loads)) for name, loads in cases.items()}
