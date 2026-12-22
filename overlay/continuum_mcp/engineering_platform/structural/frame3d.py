"""Space frame finite elements: 3D beam-column, 6 DOF per node.

What is implemented
-------------------
* Prismatic space member with axial, torsional, and biaxial bending stiffness
  (Euler-Bernoulli bending, Saint-Venant torsion).
* Consistent member load vectors for linearly varying local transverse loads
  (y and z) and axial load, integrated by 4-point Gauss-Legendre, plus point
  loads.
* Geometric stiffness (Przemieniecki beam-column matrix) and an iterative
  second-order (P-Delta) solution, because a slender column's design moment
  cannot be taken from a first-order analysis.
* Internal force recovery along the member: N, V_y, V_z, T, M_y, M_z.

Local axes
----------
local x runs from the start node to the end node. When the member is not
parallel to global Z, local z = unit(x cross Zglobal) and local y = z cross x,
so a horizontal beam has local y vertical (its Iz is the strong-axis inertia
for gravity bending). A member parallel to global Z uses global X as the
reference. ``roll_deg`` rotates y/z about local x for members whose strong
axis is not vertical.

Sign conventions
----------------
Moments M_y and M_z are right-hand-rule components about the local axes; with
this axes convention M_z is sagging-positive for gravity load on a horizontal
member. V_y = dM_z/dx and V_z = -dM_y/dx. N is tension-positive, T is the
torque about local +x.

Limits, stated rather than hidden: no shear deformation, no warping torsion,
no plastic hinges, no member imperfections, no semi-rigid connections. Those
are named again in README_AR.md under "not implemented".
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from math import cos, hypot, isfinite, inf, radians, sin
from typing import Iterable, Mapping, Sequence

from .linalg import (SingularMatrixError, cross, dot, matvec, max_abs, norm,
                     positive_definite, solve, unit, zeros)

_GAUSS_XI = (0.06943184420297371, 0.33000947820757187,
             0.6699905217924281, 0.9305681557970262)
_GAUSS_W = (0.1739274225687269, 0.3260725774312731,
            0.3260725774312731, 0.1739274225687269)

GLOBAL_Z = (0.0, 0.0, 1.0)
GLOBAL_X = (1.0, 0.0, 0.0)


@dataclass(frozen=True)
class Node3D:
    id: str
    x: float
    y: float
    z: float

    def __post_init__(self) -> None:
        if not self.id.strip():
            raise ValueError("node id is required")
        if not all(isfinite(v) for v in (self.x, self.y, self.z)):
            raise ValueError(f"node {self.id}: coordinates must be finite")

    @property
    def coords(self) -> tuple[float, float, float]:
        return (self.x, self.y, self.z)


@dataclass(frozen=True)
class Member3D:
    """Prismatic space member. Units N, mm, MPa, mm4."""

    id: str
    start: str
    end: str
    elastic_modulus: float
    shear_modulus: float
    area: float
    inertia_y: float
    inertia_z: float
    torsion_constant: float
    label: str = ""
    roll_deg: float = 0.0

    def __post_init__(self) -> None:
        if not self.id.strip():
            raise ValueError("member id is required")
        if self.start == self.end:
            raise ValueError(f"member {self.id}: a member cannot start and end on the same node")
        for name, value in (("E", self.elastic_modulus), ("G", self.shear_modulus),
                            ("A", self.area), ("Iy", self.inertia_y),
                            ("Iz", self.inertia_z), ("J", self.torsion_constant)):
            if not isfinite(value) or value <= 0.0:
                raise ValueError(f"member {self.id}: {name} must be finite and positive")
        if not isfinite(self.roll_deg):
            raise ValueError(f"member {self.id}: roll angle must be finite")


@dataclass(frozen=True)
class Support3D:
    """Restraint per DOF. True = fixed, False/None = free, float = spring stiffness."""

    node_id: str
    ux: bool | float | None = True
    uy: bool | float | None = True
    uz: bool | float | None = True
    rx: bool | float | None = False
    ry: bool | float | None = False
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
class NodalLoad3D:
    node_id: str
    fx: float = 0.0
    fy: float = 0.0
    fz: float = 0.0
    mx: float = 0.0
    my: float = 0.0
    mz: float = 0.0

    def __post_init__(self) -> None:
        if not self.node_id.strip():
            raise ValueError("nodal load requires a node id")
        if not all(isfinite(v) for v in (self.fx, self.fy, self.fz, self.mx, self.my, self.mz)):
            raise ValueError(f"nodal load on {self.node_id}: components must be finite")


@dataclass(frozen=True)
class UniformLoad3D:
    """Linearly varying load over the member, in LOCAL axes, force per length."""

    member_id: str
    wy_start: float = 0.0
    wy_end: float | None = None
    wz_start: float = 0.0
    wz_end: float | None = None
    wx_start: float = 0.0
    wx_end: float | None = None

    def __post_init__(self) -> None:
        if not self.member_id.strip():
            raise ValueError("uniform load requires a member id")
        for name in ("wy_start", "wz_start", "wx_start", "wy_end", "wz_end", "wx_end"):
            value = getattr(self, name)
            if value is not None and not isfinite(value):
                raise ValueError(f"uniform load on {self.member_id}: {name} must be finite")

    def _at(self, start: float, end: float | None, xi: float) -> float:
        return start if end is None else start + (end - start) * xi

    def wy(self, xi: float) -> float:
        return self._at(self.wy_start, self.wy_end, xi)

    def wz(self, xi: float) -> float:
        return self._at(self.wz_start, self.wz_end, xi)

    def wx(self, xi: float) -> float:
        return self._at(self.wx_start, self.wx_end, xi)


@dataclass(frozen=True)
class PointLoad3D:
    member_id: str
    position: float
    wy: float = 0.0
    wz: float = 0.0
    wx: float = 0.0

    def __post_init__(self) -> None:
        if not self.member_id.strip():
            raise ValueError("point load requires a member id")
        if not isfinite(self.position) or self.position < 0.0:
            raise ValueError(f"point load on {self.member_id}: position must be finite and non-negative")
        if not all(isfinite(v) for v in (self.wy, self.wz, self.wx)):
            raise ValueError(f"point load on {self.member_id}: components must be finite")


@dataclass(frozen=True)
class Frame3DModel:
    nodes: tuple[Node3D, ...]
    members: tuple[Member3D, ...]
    supports: tuple[Support3D, ...]
    loads: tuple[object, ...] = ()

    def __post_init__(self) -> None:
        node_ids = [n.id for n in self.nodes]
        if len(set(node_ids)) != len(node_ids):
            raise ValueError("node ids must be unique")
        member_ids = [m.id for m in self.members]
        if len(set(member_ids)) != len(member_ids):
            raise ValueError("member ids must be unique")
        if not self.nodes or not self.members:
            raise ValueError("a space frame requires at least one node and one member")
        known = set(node_ids)
        for m in self.members:
            if m.start not in known or m.end not in known:
                raise ValueError(f"member {m.id} references an unknown node")
        for s in self.supports:
            if s.node_id not in known:
                raise ValueError(f"support references unknown node {s.node_id}")
        for load in self.loads:
            if isinstance(load, NodalLoad3D) and load.node_id not in known:
                raise ValueError(f"nodal load references unknown node {load.node_id}")
            if isinstance(load, (UniformLoad3D, PointLoad3D)) and load.member_id not in member_ids:
                raise ValueError(f"member load references unknown member {load.member_id}")

    def with_loads(self, loads: Iterable[object]) -> "Frame3DModel":
        return replace(self, loads=tuple(loads))

    def node(self, node_id: str) -> Node3D:
        for n in self.nodes:
            if n.id == node_id:
                return n
        raise KeyError(node_id)

    def member(self, member_id: str) -> Member3D:
        for m in self.members:
            if m.id == member_id:
                return m
        raise KeyError(member_id)

    def axes(self, member_id: str) -> tuple[tuple[float, float, float], ...]:
        """Return (x, y, z) local unit vectors in global coordinates."""
        m = self.member(member_id)
        a, b = self.node(m.start), self.node(m.end)
        x_axis = unit((b.x - a.x, b.y - a.y, b.z - a.z))
        reference = GLOBAL_Z if abs(dot(x_axis, GLOBAL_Z)) < 0.9999 else GLOBAL_X
        z_axis = unit(cross(x_axis, reference))
        y_axis = unit(cross(z_axis, x_axis))
        if m.roll_deg:
            angle = radians(m.roll_deg)
            ca, sa = cos(angle), sin(angle)
            y2 = tuple(ca * y_axis[i] + sa * z_axis[i] for i in range(3))
            z2 = tuple(-sa * y_axis[i] + ca * z_axis[i] for i in range(3))
            y_axis, z_axis = unit(y2), unit(z2)
        return x_axis, y_axis, z_axis

    def length(self, member_id: str) -> float:
        m = self.member(member_id)
        a, b = self.node(m.start), self.node(m.end)
        return hypot(hypot(b.x - a.x, b.y - a.y), b.z - a.z)


@dataclass(frozen=True)
class Frame3DResult:
    model: Frame3DModel
    displacements: Mapping[str, tuple[float, float, float, float, float, float]]
    reactions: Mapping[str, tuple[float, float, float, float, float, float]]
    member_end_forces: Mapping[str, tuple[float, ...]]
    axial_forces: Mapping[str, float]
    max_free_residual: float
    equilibrium: tuple[float, float, float, float, float, float]
    strain_energy: float
    second_order: bool = False
    iterations: int = 1
    amplification: Mapping[str, float] | None = None
    solver: str = "continuum_frame3d_beam_column"

    def diagram(self, member_id: str, samples: int = 11) -> list[tuple[float, float, float, float, float, float, float]]:
        """[(x, N, Vy, Vz, T, My, Mz)] from the start node."""
        if samples < 2:
            raise ValueError("a diagram needs at least two sample points")
        model = self.model
        length = model.length(member_id)
        q = self.member_end_forces[member_id]
        dist_y = [ld for ld in model.loads if isinstance(ld, UniformLoad3D) and ld.member_id == member_id]
        pts = [ld for ld in model.loads if isinstance(ld, PointLoad3D) and ld.member_id == member_id]
        out = []
        for i in range(samples):
            x = length * i / (samples - 1)
            xi_x = x / length
            n_ax = q[6]
            vy = q[7]
            vz = q[8]
            torque = q[9]
            m_y = q[10]
            m_z = q[11] + q[7] * (length - x)
            for ld in dist_y:
                span = length - x
                ay, by = ld.wy(xi_x), ld.wy(1.0)
                az, bz = ld.wz(xi_x), ld.wz(1.0)
                ax, bx = ld.wx(xi_x), ld.wx(1.0)
                vy += 0.5 * (ay + by) * span
                vz += 0.5 * (az + bz) * span
                n_ax += 0.5 * (ax + bx) * span
                m_z += 0.5 * (ay + by) * span * span / 2.0 + (by - ay) * span * span / 12.0
                m_y += -0.5 * (az + bz) * span * span / 2.0 - (bz - az) * span * span / 12.0
            for ld in pts:
                if ld.position >= x - 1e-12:
                    d = ld.position - x
                    vy += ld.wy
                    vz += ld.wz
                    n_ax += ld.wx
                    m_z += ld.wy * d
                    m_y -= ld.wz * d
            out.append((x, n_ax, -vy, -vz, torque, m_y, m_z))
        return out


# ---------------------------------------------------------------- element ---

def local_stiffness(member: Member3D, length: float) -> list[list[float]]:
    e, g = member.elastic_modulus, member.shear_modulus
    a, iy, iz, j = member.area, member.inertia_y, member.inertia_z, member.torsion_constant
    k = zeros(12)
    ea_l = e * a / length
    k[0][0] = ea_l
    k[0][6] = k[6][0] = -ea_l
    k[6][6] = ea_l

    gj_l = g * j / length
    k[3][3] = gj_l
    k[3][9] = k[9][3] = -gj_l
    k[9][9] = gj_l

    l2, l3 = length * length, length ** 3
    # bending in the local x-y plane, governed by Iz (v, rz)
    a12 = 12 * e * iz / l3
    b6 = 6 * e * iz / l2
    c4 = 4 * e * iz / length
    d2 = 2 * e * iz / length
    idx = (1, 5, 7, 11)
    vals = ((a12, b6, -a12, b6),
            (b6, c4, -b6, d2),
            (-a12, -b6, a12, -b6),
            (b6, d2, -b6, c4))
    for r in range(4):
        for c in range(4):
            k[idx[r]][idx[c]] += vals[r][c]

    # bending in the local x-z plane, governed by Iy (w, ry)
    a12 = 12 * e * iy / l3
    b6 = 6 * e * iy / l2
    c4 = 4 * e * iy / length
    d2 = 2 * e * iy / length
    idx = (2, 4, 8, 10)
    vals = ((a12, -b6, -a12, -b6),
            (-b6, c4, b6, d2),
            (-a12, b6, a12, b6),
            (-b6, d2, b6, c4))
    for r in range(4):
        for c in range(4):
            k[idx[r]][idx[c]] += vals[r][c]
    return k


def geometric_stiffness(member: Member3D, length: float, axial_force: float) -> list[list[float]]:
    """Przemieniecki beam-column geometric stiffness, axial_force positive in tension."""
    if not isfinite(axial_force):
        raise ValueError("axial force must be finite")
    kg = zeros(12)
    n_l = axial_force / length
    idx = (1, 5, 7, 11)
    vals = ((6 / 5, length / 10, -6 / 5, length / 10),
            (length / 10, 2 * length ** 2 / 15, -length / 10, -length ** 2 / 30),
            (-6 / 5, -length / 10, 6 / 5, -length / 10),
            (length / 10, -length ** 2 / 30, -length / 10, 2 * length ** 2 / 15))
    for r in range(4):
        for c in range(4):
            kg[idx[r]][idx[c]] += n_l * vals[r][c]
    idx = (2, 4, 8, 10)
    vals = ((6 / 5, -length / 10, -6 / 5, -length / 10),
            (-length / 10, 2 * length ** 2 / 15, length / 10, -length ** 2 / 30),
            (-6 / 5, length / 10, 6 / 5, length / 10),
            (-length / 10, -length ** 2 / 30, length / 10, 2 * length ** 2 / 15))
    for r in range(4):
        for c in range(4):
            kg[idx[r]][idx[c]] += n_l * vals[r][c]
    polar = (member.inertia_y + member.inertia_z) / member.area
    kg[3][3] += n_l * polar
    kg[9][9] += n_l * polar
    kg[3][9] += -n_l * polar
    kg[9][3] += -n_l * polar
    return kg


def transformation(axes: Sequence[Sequence[float]]) -> list[list[float]]:
    t = zeros(12)
    for base in (0, 3, 6, 9):
        for i in range(3):
            for j in range(3):
                t[base + i][base + j] = axes[i][j]
    return t


def _shape_v(xi: float, length: float) -> tuple[float, float, float, float]:
    x2, x3 = xi * xi, xi ** 3
    return (1.0 - 3.0 * x2 + 2.0 * x3,
            length * (xi - 2.0 * x2 + x3),
            3.0 * x2 - 2.0 * x3,
            length * (-x2 + x3))


def consistent_load_vector(member_id: str, length: float, loads: Sequence[object]) -> list[float]:
    feq = [0.0] * 12
    for ld in loads:
        if isinstance(ld, UniformLoad3D) and ld.member_id == member_id:
            for xi, w in zip(_GAUSS_XI, _GAUSS_W):
                n1, n2, n3, n4 = _shape_v(xi, length)
                wy, wz, wx = ld.wy(xi), ld.wz(xi), ld.wx(xi)
                feq[1] += w * wy * n1 * length
                feq[5] += w * wy * n2 * length
                feq[7] += w * wy * n3 * length
                feq[11] += w * wy * n4 * length
                feq[2] += w * wz * n1 * length
                feq[4] += w * wz * n2 * length
                feq[8] += w * wz * n3 * length
                feq[10] += w * wz * n4 * length
                feq[0] += w * wx * (1.0 - xi) * length
                feq[6] += w * wx * xi * length
        elif isinstance(ld, PointLoad3D) and ld.member_id == member_id:
            if ld.position > length + 1e-9:
                raise ValueError(f"point load on {member_id} lies outside the member")
            xi = min(max(ld.position / length, 0.0), 1.0)
            n1, n2, n3, n4 = _shape_v(xi, length)
            feq[1] += ld.wy * n1
            feq[5] += ld.wy * n2
            feq[7] += ld.wy * n3
            feq[11] += ld.wy * n4
            feq[2] += ld.wz * n1
            feq[4] += ld.wz * n2
            feq[8] += ld.wz * n3
            feq[10] += ld.wz * n4
            feq[0] += ld.wx * (1.0 - xi)
            feq[6] += ld.wx * xi
    return feq


def _rotate_local_to_global(axes, vector_local: Sequence[float]) -> tuple[float, ...]:
    return tuple(sum(vector_local[i] * axes[i][j] for i in range(3)) for j in range(3))


# ------------------------------------------------------------------ solve ---

@dataclass
class _Assembly:
    dof: dict[str, tuple[int, ...]]
    size: int
    k_elastic: list[list[float]]
    f_global: list[float]
    element: dict[str, tuple[list[int], list[list[float]], list[list[float]], list[float]]]
    fixed: set[int]
    spring: list[float]


def _assemble(model: Frame3DModel) -> _Assembly:
    node_ids = sorted(n.id for n in model.nodes)
    dof = {nid: tuple(6 * i + k for k in range(6)) for i, nid in enumerate(node_ids)}
    size = 6 * len(node_ids)
    k = zeros(size)
    f = [0.0] * size
    element = {}
    for member in model.members:
        length = model.length(member.id)
        if length <= 1e-9:
            raise ValueError(f"member {member.id} has zero length")
        axes = model.axes(member.id)
        t = transformation(axes)
        kl = local_stiffness(member, length)
        indices = list(dof[member.start]) + list(dof[member.end])
        for i in range(12):
            for j in range(12):
                value = 0.0
                for p in range(12):
                    tip = t[p][i]
                    if tip == 0.0:
                        continue
                    for q in range(12):
                        value += tip * kl[p][q] * t[q][j]
                k[indices[i]][indices[j]] += value
        feq_local = consistent_load_vector(member.id, length, model.loads)
        # local -> global: f_global = T^T f_local
        feq = [sum(t[k][i] * feq_local[k] for k in range(12)) for i in range(12)]
        element[member.id] = (indices, t, kl, feq_local)
        for i, gi in enumerate(indices):
            f[gi] += feq[i]
    for load in model.loads:
        if isinstance(load, NodalLoad3D):
            for i, value in enumerate((load.fx, load.fy, load.fz, load.mx, load.my, load.mz)):
                f[dof[load.node_id][i]] += value
    spring = [0.0] * size
    fixed: set[int] = set()
    for support in model.supports:
        for name, index in zip(("ux", "uy", "uz", "rx", "ry", "rz"), dof[support.node_id]):
            ks = support.stiffness(name)
            if ks is None:
                continue
            if ks == inf:
                fixed.add(index)
            else:
                spring[index] += ks
    return _Assembly(dof, size, k, f, element, fixed, spring)


def analyze(model: Frame3DModel, *, second_order: bool = False,
            max_iterations: int = 30, tolerance: float = 1e-6) -> Frame3DResult:
    """Solve the space frame. ``second_order=True`` runs an iterative P-Delta analysis."""
    asm = _assemble(model)
    if not asm.fixed:
        raise SingularMatrixError("the model has no fixed degree of freedom: the stiffness matrix would be singular")
    free = [i for i in range(asm.size) if i not in asm.fixed]
    axial: dict[str, float] = {m.id: 0.0 for m in model.members}
    iterations = 0
    previous: list[float] | None = None
    amplification: dict[str, float] = {}

    while True:
        iterations += 1
        k_total = [row[:] for row in asm.k_elastic]
        for member in model.members:
            n_force = axial[member.id]
            if n_force == 0.0:
                continue
            indices = asm.element[member.id][0]
            axes = model.axes(member.id)
            t = transformation(axes)
            kg_local = geometric_stiffness(member, model.length(member.id), n_force)
            for i in range(12):
                for j in range(12):
                    value = 0.0
                    for p in range(12):
                        tip = t[p][i]
                        if tip == 0.0:
                            continue
                        for q in range(12):
                            value += tip * kg_local[p][q] * t[q][j]
                    k_total[indices[i]][indices[j]] += value
        for index, ks in enumerate(asm.spring):
            if ks:
                k_total[index][index] += ks
        kff = [[k_total[i][j] for j in free] for i in free]
        ff = [asm.f_global[i] for i in free]
        u = [0.0] * asm.size
        if free and second_order and not positive_definite(kff):
            raise SingularMatrixError(
                "second-order analysis: the tangent stiffness is not positive definite at this axial force, "
                "so the member is at or beyond its elastic buckling load. Reduce the axial force, brace the member, "
                "or use a larger section; the analysis will not return a number here.")
        if free:
            solved = solve(kff, ff)
            for index, value in zip(free, solved):
                u[index] = value

        end_forces = {}
        for member in model.members:
            indices, t, kl, feq = asm.element[member.id]
            ug = [u[i] for i in indices]
            ul = [sum(t[i][j] * ug[j] for j in range(12)) for i in range(12)]
            q = [sum(kl[i][j] * ul[j] for j in range(12)) - feq[i] for i in range(12)]
            end_forces[member.id] = tuple(q)
            # tension-positive axial force; the average of the two ends removes
            # the component of any axial member load held by the end nodes.
            axial[member.id] = 0.5 * (q[6] - q[0])

        if not second_order:
            break
        if previous is not None:
            change = max((abs(u[i] - previous[i]) for i in free), default=0.0)
            scale = max((abs(u[i]) for i in free), default=1.0) or 1.0
            if change <= tolerance * scale:
                break
        if iterations > max_iterations:
            raise SingularMatrixError(
                "second-order analysis did not converge: the axial force is at or beyond the elastic buckling load")
        previous = u[:]

    ku = matvec([row for row in _total_matrix(asm, axial, model)], u)
    residual = [ku[i] - asm.f_global[i] for i in range(asm.size)]
    reactions = {}
    for support in model.supports:
        values = []
        for name, index in zip(("ux", "uy", "uz", "rx", "ry", "rz"), asm.dof[support.node_id]):
            if support.stiffness(name) is None:
                values.append(0.0)
            else:
                values.append(residual[index] - asm.spring[index] * u[index])
        reactions[support.node_id] = tuple(values)

    if second_order:
        first = analyze(model, second_order=False)
        for member in model.members:
            d2 = abs(end_forces[member.id][11])
            d1 = abs(first.member_end_forces[member.id][11])
            amplification[member.id] = d2 / d1 if d1 > 0 else 1.0

    equilibrium = _global_equilibrium(model, reactions)
    energy = 0.5 * sum(u[i] * ku[i] for i in range(asm.size))
    return Frame3DResult(
        model=model,
        displacements={nid: tuple(u[d] for d in asm.dof[nid]) for nid in sorted(asm.dof)},
        reactions=reactions,
        member_end_forces=end_forces,
        axial_forces=axial,
        max_free_residual=max_abs(residual[i] for i in free),
        equilibrium=equilibrium,
        strain_energy=energy,
        second_order=second_order,
        iterations=iterations,
        amplification=amplification if second_order else None,
    )


def _total_matrix(asm: _Assembly, axial: Mapping[str, float], model: Frame3DModel) -> list[list[float]]:
    k_total = [row[:] for row in asm.k_elastic]
    for member in model.members:
        n_force = axial.get(member.id, 0.0)
        if n_force == 0.0:
            continue
        indices = asm.element[member.id][0]
        t = transformation(model.axes(member.id))
        kg_local = geometric_stiffness(member, model.length(member.id), n_force)
        for i in range(12):
            for j in range(12):
                value = 0.0
                for p in range(12):
                    tip = t[p][i]
                    if tip == 0.0:
                        continue
                    for q in range(12):
                        value += tip * kg_local[p][q] * t[q][j]
                k_total[indices[i]][indices[j]] += value
    for index, ks in enumerate(asm.spring):
        if ks:
            k_total[index][index] += ks
    return k_total


def _global_equilibrium(model: Frame3DModel, reactions: Mapping[str, tuple[float, ...]]) -> tuple[float, ...]:
    """Sum of applied loads plus reactions; six components, should be ~0."""
    fx = fy = fz = mx = my = mz = 0.0
    for load in model.loads:
        if isinstance(load, NodalLoad3D):
            n = model.node(load.node_id)
            fx += load.fx
            fy += load.fy
            fz += load.fz
            mx += load.mx + n.y * load.fz - n.z * load.fy
            my += load.my + n.z * load.fx - n.x * load.fz
            mz += load.mz + n.x * load.fy - n.y * load.fx
        elif isinstance(load, UniformLoad3D):
            axes = model.axes(load.member_id)
            length = model.length(load.member_id)
            start = model.node(model.member(load.member_id).start)
            wy = 0.5 * (load.wy(0.0) + load.wy(1.0))
            wz = 0.5 * (load.wz(0.0) + load.wz(1.0))
            wx = 0.5 * (load.wx(0.0) + load.wx(1.0))
            gx, gy, gz = _rotate_local_to_global(axes, (wx, wy, wz))
            fx += gx * length
            fy += gy * length
            fz += gz * length
            cx = start.x + axes[0][0] * length / 2
            cy = start.y + axes[0][1] * length / 2
            cz = start.z + axes[0][2] * length / 2
            mx += cy * gz * length - cz * gy * length
            my += cz * gx * length - cx * gz * length
            mz += cx * gy * length - cy * gx * length
        elif isinstance(load, PointLoad3D):
            axes = model.axes(load.member_id)
            start = model.node(model.member(load.member_id).start)
            gx, gy, gz = _rotate_local_to_global(axes, (load.wx, load.wy, load.wz))
            fx += gx
            fy += gy
            fz += gz
            px = start.x + axes[0][0] * load.position
            py = start.y + axes[0][1] * load.position
            pz = start.z + axes[0][2] * load.position
            mx += py * gz - pz * gy
            my += pz * gx - px * gz
            mz += px * gy - py * gx
    for node_id, values in reactions.items():
        n = model.node(node_id)
        rx, ry, rz, rmx, rmy, rmz = values
        fx += rx
        fy += ry
        fz += rz
        mx += rmx + n.y * rz - n.z * ry
        my += rmy + n.z * rx - n.x * rz
        mz += rmz + n.x * ry - n.y * rx
    return (fx, fy, fz, mx, my, mz)
