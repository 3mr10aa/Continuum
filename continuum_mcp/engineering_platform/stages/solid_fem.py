"""Small-strain 3D linear-elastic Tet4 solid FEM and constrained modal analysis.

SI units are mandatory: metres, newtons, pascals, kilograms. This is a compact
verification kernel for tetrahedral solids, not a code-design or production mesh
solver; it has no contact, plasticity, geometric nonlinearity or shell bending.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Mapping
import math


@dataclass(frozen=True)
class SolidNode:
    id: str
    x: float
    y: float
    z: float
    def __post_init__(self):
        if not self.id or not all(math.isfinite(v) for v in (self.x, self.y, self.z)):
            raise ValueError("solid node requires an ID and finite SI coordinates")


@dataclass(frozen=True)
class Tet4:
    id: str
    nodes: tuple[str, str, str, str]
    def __post_init__(self):
        if not self.id or len(set(self.nodes)) != 4:
            raise ValueError("Tet4 requires a unique ID and four distinct node IDs")


def _numpy():
    try:
        import numpy as np
        return np
    except ImportError as exc:
        raise RuntimeError("Tet4 solid FEM requires optional dependency numpy") from exc


def _element_matrices(coords, youngs_modulus, poisson_ratio, density):
    np = _numpy()
    matrix = np.column_stack((np.ones(4), coords))
    determinant = float(np.linalg.det(matrix))
    volume = abs(determinant) / 6.0
    if not math.isfinite(volume) or volume <= 1e-15:
        raise ValueError("Tet4 element is degenerate or has negligible volume")
    coefficients = np.linalg.inv(matrix)
    gradients = coefficients[1:, :].T
    b = np.zeros((6, 12), dtype=float)
    for i, (dx, dy, dz) in enumerate(gradients):
        j = 3 * i
        b[0, j] = dx
        b[1, j + 1] = dy
        b[2, j + 2] = dz
        b[3, j] = dy; b[3, j + 1] = dx
        b[4, j + 1] = dz; b[4, j + 2] = dy
        b[5, j] = dz; b[5, j + 2] = dx
    lam = youngs_modulus * poisson_ratio / ((1 + poisson_ratio) * (1 - 2 * poisson_ratio))
    mu = youngs_modulus / (2 * (1 + poisson_ratio))
    d = np.zeros((6, 6), dtype=float)
    d[:3, :3] = lam
    for i in range(3): d[i, i] += 2 * mu
    d[3, 3] = d[4, 4] = d[5, 5] = mu
    ke = volume * (b.T @ d @ b)
    # Row-sum lumped translational mass; rotational inertia is absent in Tet4 solids.
    nodal_mass = density * volume / 4.0
    me = np.diag([nodal_mass] * 12)
    return volume, b, d, ke, me


def _prepare(nodes, elements, youngs_modulus, poisson_ratio, density):
    np = _numpy()
    nodes = list(nodes); elements = list(elements)
    by_id = {n.id: n for n in nodes}
    if not nodes or len(by_id) != len(nodes) or not elements or len({e.id for e in elements}) != len(elements):
        raise ValueError("unique nodes and elements are required")
    if not math.isfinite(youngs_modulus) or youngs_modulus <= 0 or not math.isfinite(density) or density <= 0:
        raise ValueError("Young's modulus and density must be finite and positive SI values")
    if not math.isfinite(poisson_ratio) or not (-1.0 < poisson_ratio < 0.5):
        raise ValueError("Poisson ratio must be between -1 and 0.5")
    ids = sorted(by_id); index = {node_id: i for i, node_id in enumerate(ids)}
    coords = np.array([[by_id[k].x, by_id[k].y, by_id[k].z] for k in ids], dtype=float)
    size = 3 * len(ids); k_global = np.zeros((size, size)); m_global = np.zeros((size, size))
    cache = []
    for element in elements:
        if any(node_id not in index for node_id in element.nodes):
            raise ValueError(f"{element.id}: references unknown node")
        local_coords = np.array([[by_id[k].x, by_id[k].y, by_id[k].z] for k in element.nodes], dtype=float)
        volume, b, d, ke, me = _element_matrices(local_coords, youngs_modulus, poisson_ratio, density)
        dofs = [3 * index[n] + axis for n in element.nodes for axis in range(3)]
        k_global[np.ix_(dofs, dofs)] += ke
        m_global[np.ix_(dofs, dofs)] += me
        cache.append((element.id, dofs, b, d, volume))
    return ids, index, k_global, m_global, cache


def solve_tet4_static(nodes, elements, *, youngs_modulus_pa: float, poisson_ratio: float,
                      density_kg_m3: float, restraints: Mapping[str, tuple[bool, bool, bool]],
                      loads_n: Mapping[str, tuple[float, float, float]]):
    """Solve a 3D Tet4 static system; restraint flags fix global x/y/z translations."""
    np = _numpy()
    ids, index, k, m, cache = _prepare(nodes, elements, youngs_modulus_pa, poisson_ratio, density_kg_m3)
    total_dof = k.shape[0]; force = np.zeros(total_dof); fixed = set()
    for node_id, values in loads_n.items():
        if node_id not in index or len(values) != 3 or not all(math.isfinite(float(v)) for v in values):
            raise ValueError("loads_n must reference known nodes and finite XYZ triples")
        for axis, value in enumerate(values): force[3 * index[node_id] + axis] += float(value)
    for node_id, flags in restraints.items():
        if node_id not in index or len(flags) != 3:
            raise ValueError("restraints must map known nodes to three Boolean flags")
        if any(not isinstance(flag, bool) for flag in flags): raise ValueError("restraint flags must be Boolean")
        fixed.update(3 * index[node_id] + axis for axis, flag in enumerate(flags) if flag)
    free = np.array([i for i in range(total_dof) if i not in fixed], dtype=int)
    if len(free) == 0: raise ValueError("all solid DOFs are restrained")
    try:
        displacement = np.zeros(total_dof)
        displacement[free] = np.linalg.solve(k[np.ix_(free, free)], force[free])
    except np.linalg.LinAlgError as exc:
        raise ValueError("solid FEM stiffness is singular: insufficient restraints or a mechanism") from exc
    residual = k @ displacement - force
    element_results = []
    for element_id, dofs, b, d, volume in cache:
        strain = b @ displacement[dofs]
        stress = d @ strain
        sx, sy, sz, txy, tyz, txz = stress
        vm = math.sqrt(max(0.0, 0.5 * ((sx-sy)**2 + (sy-sz)**2 + (sz-sx)**2) + 3*(txy*txy+tyz*tyz+txz*txz)))
        element_results.append({"element_id": element_id, "volume_m3": volume,
                                "strain": strain.tolist(), "stress_pa": stress.tolist(),
                                "von_mises_pa": vm})
    applied = force.reshape((-1, 3)).sum(axis=0)
    reactions = residual.reshape((-1, 3)).sum(axis=0)
    balance = applied + reactions
    return {"units": "SI", "solver": "continuum-tet4-linear-elastic-static", "node_order": ids,
            "displacements_m": {node_id: displacement[3*i:3*i+3].tolist() for i, node_id in enumerate(ids)},
            "element_results": element_results, "reactions_N": reactions.tolist(),
            "applied_load_N": applied.tolist(), "global_force_residual_N": balance.tolist(),
            "global_force_balance_passed": bool(np.linalg.norm(balance) <= max(1e-7, np.linalg.norm(applied)*1e-8)),
            "free_dof_residual_max_N": float(np.max(np.abs(residual[free]))) if len(free) else 0.0,
            "certification": "not_certified", "scope": "small-strain isotropic Tet4 linear elasticity"}


def solve_tet4_modal(nodes, elements, *, youngs_modulus_pa: float, poisson_ratio: float,
                     density_kg_m3: float, restraints: Mapping[str, tuple[bool, bool, bool]],
                     mode_count: int = 6):
    """Compute constrained natural frequencies with a lumped mass matrix."""
    np = _numpy()
    try:
        from scipy.linalg import eigh
    except ImportError as exc:
        raise RuntimeError("modal analysis requires optional dependency scipy") from exc
    ids, index, k, m, _cache = _prepare(nodes, elements, youngs_modulus_pa, poisson_ratio, density_kg_m3)
    if not isinstance(mode_count, int) or mode_count < 1:
        raise ValueError("mode_count must be a positive integer")
    fixed = set()
    for node_id, flags in restraints.items():
        if node_id not in index or len(flags) != 3 or any(not isinstance(f, bool) for f in flags):
            raise ValueError("restraints must map known nodes to three Boolean flags")
        fixed.update(3 * index[node_id] + axis for axis, flag in enumerate(flags) if flag)
    free = np.array([i for i in range(k.shape[0]) if i not in fixed], dtype=int)
    if len(free) < 1: raise ValueError("modal model has no free DOFs")
    try:
        values, vectors = eigh(k[np.ix_(free, free)], m[np.ix_(free, free)], check_finite=True)
    except Exception as exc:
        raise ValueError(f"generalized eigenproblem failed: {exc}") from exc
    positive = [(float(value), vectors[:, i]) for i, value in enumerate(values) if value > 1e-9]
    if not positive: raise ValueError("no positive eigenmodes found; check connectivity and restraints")
    positive = positive[:mode_count]
    modes = []
    for i, (eigenvalue, vector) in enumerate(positive, 1):
        frequency = math.sqrt(eigenvalue) / (2 * math.pi)
        full = np.zeros(k.shape[0]); full[free] = vector
        modes.append({"mode": i, "eigenvalue_rad2_s2": eigenvalue,
                      "frequency_hz": frequency, "period_s": 1.0/frequency,
                      "shape": {node_id: full[3*j:3*j+3].tolist() for j, node_id in enumerate(ids)}})
    return {"units": "SI", "solver": "continuum-tet4-lumped-mass-modal", "modes": modes,
            "mass_model": "row-sum lumped translational mass", "certification": "not_certified"}
