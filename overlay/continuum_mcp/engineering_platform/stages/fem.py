"""Small-strain linear-elastic 2D Euler-Bernoulli frame finite elements.

The solver supports prismatic planar frame members, nodal loads and zero-valued
supports. It is a transparent benchmark/adapter kernel, not a building-code
design engine, 3D solver, nonlinear solver, or substitute for peer review.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import hypot, isfinite
from typing import Mapping


@dataclass(frozen=True)
class FrameNode:
    id: str
    x: float
    y: float

    def __post_init__(self):
        if not self.id or not isfinite(self.x) or not isfinite(self.y):
            raise ValueError("frame node requires an ID and finite XY coordinates")


@dataclass(frozen=True)
class FrameMember:
    id: str
    start: str
    end: str
    elastic_modulus: float
    area: float
    second_moment: float

    def __post_init__(self):
        if not self.id or not self.start or not self.end or self.start == self.end:
            raise ValueError("frame member requires an ID and distinct end nodes")
        if any(not isfinite(v) or v <= 0 for v in (self.elastic_modulus, self.area, self.second_moment)):
            raise ValueError("E, A and I must be finite and positive")


@dataclass(frozen=True)
class NodalLoad:
    node_id: str
    fx: float = 0.0
    fy: float = 0.0
    moment: float = 0.0

    def __post_init__(self):
        if not self.node_id or not all(isfinite(v) for v in (self.fx, self.fy, self.moment)):
            raise ValueError("nodal load requires a node and finite load components")


@dataclass(frozen=True)
class FrameResult:
    displacements: Mapping[str, tuple[float, float, float]]
    reactions: Mapping[str, tuple[float, float, float]]
    member_local_end_forces: Mapping[str, tuple[float, float, float, float, float, float]]
    max_free_dof_residual: float
    equilibrium_residual: tuple[float, float, float]
    strain_energy: float
    solver: str = "continuum_dense_linear_frame_2d"


def _zeros(n):
    return [[0.0 for _ in range(n)] for _ in range(n)]


def _gaussian_solve(matrix, rhs, tolerance=1e-12):
    n = len(rhs)
    a = [list(map(float, row)) + [float(rhs[i])] for i, row in enumerate(matrix)]
    scales = [max((abs(v) for v in row[:-1]), default=0.0) for row in a]
    if any(v == 0.0 for v in scales):
        raise ValueError("structural stiffness matrix is singular (unrestrained mechanism)")
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(a[r][col]) / scales[r])
        if abs(a[pivot][col]) <= tolerance * scales[pivot]:
            raise ValueError("structural stiffness matrix is singular or ill-conditioned")
        if pivot != col:
            a[col], a[pivot] = a[pivot], a[col]
            scales[col], scales[pivot] = scales[pivot], scales[col]
        p = a[col][col]
        for j in range(col, n + 1):
            a[col][j] /= p
        for r in range(n):
            if r == col:
                continue
            f = a[r][col]
            if f:
                for j in range(col, n + 1):
                    a[r][j] -= f * a[col][j]
    return [a[i][n] for i in range(n)]


def _matmul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(len(b))) for j in range(len(b[0]))] for i in range(len(a))]


def _transpose(a):
    return [list(row) for row in zip(*a)]


def _local_stiffness(member, length):
    e, area, inertia = member.elastic_modulus, member.area, member.second_moment
    axial = e * area / length
    a = e * inertia
    l2, l3 = length * length, length * length * length
    return [
        [axial, 0, 0, -axial, 0, 0],
        [0, 12*a/l3, 6*a/l2, 0, -12*a/l3, 6*a/l2],
        [0, 6*a/l2, 4*a/length, 0, -6*a/l2, 2*a/length],
        [-axial, 0, 0, axial, 0, 0],
        [0, -12*a/l3, -6*a/l2, 0, 12*a/l3, -6*a/l2],
        [0, 6*a/l2, 2*a/length, 0, -6*a/l2, 4*a/length],
    ]


def _transformation(c, s):
    t = _zeros(6)
    block = ((c, s, 0.0), (-s, c, 0.0), (0.0, 0.0, 1.0))
    for base in (0, 3):
        for i in range(3):
            for j in range(3):
                t[base+i][base+j] = block[i][j]
    return t


def solve_linear_frame_2d(nodes, members, supports, loads=()) -> FrameResult:
    """Solve a small planar frame with three DOFs/node: ux, uy, rz."""
    node_list, member_list = list(nodes), list(members)
    by_node = {n.id: n for n in node_list}
    by_member = {m.id: m for m in member_list}
    if len(by_node) != len(node_list) or len(by_member) != len(member_list):
        raise ValueError("node and member IDs must be unique")
    if not by_node or not by_member:
        raise ValueError("frame model requires nodes and members")
    if any(m.start not in by_node or m.end not in by_node for m in member_list):
        raise ValueError("frame member references an unknown node")
    support_ids = set(supports)
    if not support_ids or not support_ids.issubset(by_node):
        raise ValueError("frame has no valid restrained node; the stiffness matrix would be singular")
    dof = {node_id: (3*i, 3*i+1, 3*i+2) for i, node_id in enumerate(sorted(by_node))}
    size = 3 * len(by_node)
    k_global = _zeros(size)
    f_global = [0.0] * size
    element_data = {}
    for member in member_list:
        ni, nj = by_node[member.start], by_node[member.end]
        dx, dy = nj.x-ni.x, nj.y-ni.y
        length = hypot(dx, dy)
        if length <= 1e-12:
            raise ValueError(f"{member.id}: zero-length frame member")
        c, s = dx/length, dy/length
        t = _transformation(c, s)
        kl = _local_stiffness(member, length)
        kg = _matmul(_matmul(_transpose(t), kl), t)
        indices = dof[member.start] + dof[member.end]
        for i, gi in enumerate(indices):
            for j, gj in enumerate(indices):
                k_global[gi][gj] += kg[i][j]
        element_data[member.id] = (indices, t, kl)
    for load in loads:
        if load.node_id not in dof:
            raise ValueError(f"load references unknown node {load.node_id}")
        ix, iy, ir = dof[load.node_id]
        f_global[ix] += load.fx
        f_global[iy] += load.fy
        f_global[ir] += load.moment
    fixed_dofs = {d for node_id in support_ids for d in dof[node_id]}
    free_dofs = [i for i in range(size) if i not in fixed_dofs]
    k_ff = [[k_global[i][j] for j in free_dofs] for i in free_dofs]
    f_f = [f_global[i] for i in free_dofs]
    u = [0.0] * size
    if free_dofs:
        solved = _gaussian_solve(k_ff, f_f)
        for index, value in zip(free_dofs, solved):
            u[index] = value
    ku = [sum(k_global[i][j] * u[j] for j in range(size)) for i in range(size)]
    residual = [ku[i] - f_global[i] for i in range(size)]
    reactions = {}
    for node_id in sorted(support_ids):
        ix, iy, ir = dof[node_id]
        reactions[node_id] = (residual[ix], residual[iy], residual[ir])
    local_forces = {}
    for member in member_list:
        indices, t, kl = element_data[member.id]
        ug = [u[i] for i in indices]
        ul = [sum(t[i][j] * ug[j] for j in range(6)) for i in range(6)]
        q = [sum(kl[i][j] * ul[j] for j in range(6)) for i in range(6)]
        local_forces[member.id] = tuple(q)
    displacement_map = {node_id: tuple(u[d] for d in dof[node_id]) for node_id in sorted(by_node)}
    # Independent global force and moment balance check (not a code/design check).
    sum_fx = sum(load.fx for load in loads) + sum(v[0] for v in reactions.values())
    sum_fy = sum(load.fy for load in loads) + sum(v[1] for v in reactions.values())
    sum_m = sum(load.moment + by_node[load.node_id].x*load.fy - by_node[load.node_id].y*load.fx for load in loads)
    sum_m += sum(v[2] + by_node[node_id].x*v[1] - by_node[node_id].y*v[0] for node_id, v in reactions.items())
    free_residual = max((abs(residual[i]) for i in free_dofs), default=0.0)
    energy = 0.5 * sum(u[i] * ku[i] for i in range(size))
    return FrameResult(displacement_map, reactions, local_forces, free_residual,
                       (sum_fx, sum_fy, sum_m), energy)


def verify_frame_result(nodes, members, supports, loads, result: FrameResult,
                        *, force_tolerance: float = 1e-6, moment_tolerance: float = 1e-6) -> dict:
    """Recheck static equilibrium and free-DOF residuals from returned fields."""
    node_map = {n.id: n for n in nodes}
    member_map = {m.id: m for m in members}
    if set(result.displacements) != set(node_map) or set(result.member_local_end_forces) != set(member_map):
        raise ValueError("result identity set does not match the supplied analytical model")
    fx = sum(load.fx for load in loads) + sum(v[0] for v in result.reactions.values())
    fy = sum(load.fy for load in loads) + sum(v[1] for v in result.reactions.values())
    moment = sum(load.moment + node_map[load.node_id].x*load.fy - node_map[load.node_id].y*load.fx for load in loads)
    for node_id, reaction in result.reactions.items():
        node = node_map[node_id]
        moment += reaction[2] + node.x*reaction[1] - node.y*reaction[0]
    balance = (fx, fy, moment)
    passed = abs(fx) <= force_tolerance and abs(fy) <= force_tolerance and abs(moment) <= moment_tolerance
    return {"equilibrium_passed": passed, "force_moment_residual": balance,
            "reported_free_dof_residual": result.max_free_dof_residual,
            "energy_nonnegative": result.strain_energy >= -1e-12,
            "scope": "independent_global_equilibrium_check_only"}
