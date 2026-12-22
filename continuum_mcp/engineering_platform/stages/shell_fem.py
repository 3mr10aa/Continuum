"""Mindlin-Reissner Q4 plate-bending FEM with MITC4 assumed shear strains.

This is a flat, homogeneous, isotropic plate kernel with 3 DOFs/node
(w, theta_x, theta_y). It is not a general 6-DOF shell or a certified design
solver. SI units are mandatory: coordinates [m], E [Pa], loads [N/m2],
thickness [m], displacements [m], moments [N m/m].
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Mapping, Sequence


@dataclass(frozen=True)
class ShellNode:
    id: str
    x_m: float
    y_m: float

    def __post_init__(self):
        if not isinstance(self.id, str) or not self.id.strip():
            raise ValueError("shell node ID is required")
        if not isfinite(self.x_m) or not isfinite(self.y_m):
            raise ValueError("shell node coordinates must be finite")


@dataclass(frozen=True)
class Q4Plate:
    id: str
    nodes: tuple[str, str, str, str]

    def __post_init__(self):
        if not self.id or len(self.nodes) != 4 or len(set(self.nodes)) != 4:
            raise ValueError("Q4 plate requires an ID and four unique node IDs")


def _numpy():
    try:
        import numpy as np
        return np
    except ImportError as exc:
        raise RuntimeError("Mindlin-Reissner FEM requires NumPy") from exc


def _shape(xi: float, eta: float):
    n = [0.25*(1-xi)*(1-eta), 0.25*(1+xi)*(1-eta),
         0.25*(1+xi)*(1+eta), 0.25*(1-xi)*(1+eta)]
    dxi = [0.25*-(1-eta), 0.25*(1-eta), 0.25*(1+eta), 0.25*-(1+eta)]
    deta = [0.25*-(1-xi), 0.25*-(1+xi), 0.25*(1+xi), 0.25*(1-xi)]
    return n, dxi, deta


def _kinematics(np, coords, xi, eta):
    n, dxi, deta = (np.asarray(v, dtype=float) for v in _shape(xi, eta))
    # J rows are coordinate tangents with respect to natural coordinates.
    j = np.array([[np.dot(dxi, coords[:, 0]), np.dot(dxi, coords[:, 1])],
                  [np.dot(deta, coords[:, 0]), np.dot(deta, coords[:, 1])]], dtype=float)
    detj = float(np.linalg.det(j))
    if not isfinite(detj) or detj <= 1e-12:
        raise ValueError("Q4 plate has inverted, degenerate, or badly ordered geometry")
    invj = np.linalg.inv(j)
    grads = np.vstack((dxi, deta)).T @ invj
    return n, dxi, deta, grads, j, detj


def _bending_matrix(np, grads):
    b = np.zeros((3, 12), dtype=float)
    for i, (dx, dy) in enumerate(grads):
        k = 3*i
        b[0, k+1] = dx
        b[1, k+2] = dy
        b[2, k+1] = dy
        b[2, k+2] = dx
    return b


def _covariant_shear_matrix(np, n, dnat, tangent):
    """B for covariant shear gamma_(natural direction), MITC4 tying values."""
    b = np.zeros((12,), dtype=float)
    # gamma_alpha = dw/dalpha - theta_x*x_,alpha - theta_y*y_,alpha
    b[0::3] = dnat
    b[1::3] = -n * tangent[0]
    b[2::3] = -n * tangent[1]
    return b


def _mitc4_shear_matrix(np, coords, xi, eta):
    """Return MITC4 assumed physical shear-strain matrix at one natural point."""
    n_xim, dxi_xim, _, _, j_xim, _ = _kinematics(np, coords, 0.0, -1.0)
    n_xip, dxi_xip, _, _, j_xip, _ = _kinematics(np, coords, 0.0, 1.0)
    b_xim = _covariant_shear_matrix(np, n_xim, dxi_xim, j_xim[0, :])
    b_xip = _covariant_shear_matrix(np, n_xip, dxi_xip, j_xip[0, :])
    n_etm, _, deta_etm, _, j_etm, _ = _kinematics(np, coords, -1.0, 0.0)
    n_etp, _, deta_etp, _, j_etp, _ = _kinematics(np, coords, 1.0, 0.0)
    b_etm = _covariant_shear_matrix(np, n_etm, deta_etm, j_etm[1, :])
    b_etp = _covariant_shear_matrix(np, n_etp, deta_etp, j_etp[1, :])
    _, _, _, _, j, _ = _kinematics(np, coords, xi, eta)
    b_cov = np.vstack((0.5*(1-eta)*b_xim + 0.5*(1+eta)*b_xip,
                       0.5*(1-xi)*b_etm + 0.5*(1+xi)*b_etp))
    return np.linalg.inv(j) @ b_cov


def _element_matrices(np, coords, youngs_modulus_pa, poisson_ratio, thickness_m,
                      shear_correction, *, distributed_load_n_m2=0.0):
    g = 1.0 / (3.0 ** 0.5)
    bending_d = (youngs_modulus_pa * thickness_m**3 / (12.0 * (1.0-poisson_ratio**2))) * np.array(
        [[1.0, poisson_ratio, 0.0], [poisson_ratio, 1.0, 0.0],
         [0.0, 0.0, (1.0-poisson_ratio)/2.0]])
    shear_g = youngs_modulus_pa / (2.0*(1.0+poisson_ratio))
    shear_d = shear_correction * shear_g * thickness_m * np.eye(2)
    ke = np.zeros((12, 12), dtype=float)
    fe = np.zeros(12, dtype=float)
    gauss = ((-g,-g),(g,-g),(g,g),(-g,g))
    # Full 2x2 integration for bending and consistent transverse pressure.
    for xi, eta in gauss:
        n, _, _, grads, _, detj = _kinematics(np, coords, xi, eta)
        bb = _bending_matrix(np, grads)
        ke += bb.T @ bending_d @ bb * detj
        for i, ni in enumerate(n):
            fe[3*i] += ni * distributed_load_n_m2 * detj
    # MITC4 assumed shear avoids the parasitic transverse-shear constraint of
    # a fully integrated low-order Q4 element (shear locking).
    for xi, eta in gauss:
        _, _, _, _, _, detj = _kinematics(np, coords, xi, eta)
        b_s = _mitc4_shear_matrix(np, coords, xi, eta)
        ke += b_s.T @ shear_d @ b_s * detj
    return ke, fe


def solve_mindlin_reissner_q4(nodes: Sequence[ShellNode], elements: Sequence[Q4Plate], *,
                              youngs_modulus_pa: float, poisson_ratio: float, thickness_m: float,
                              restraints: Mapping[str, tuple[bool, bool, bool]],
                              nodal_loads: Mapping[str, tuple[float, float, float]] | None = None,
                              element_pressure_n_m2: Mapping[str, float] | None = None,
                              shear_correction: float = 5.0/6.0,
                              tolerance: float = 1e-8) -> dict:
    """Solve flat Mindlin-Reissner Q4 plate bending with selective assumed shear.

    DOF ordering per node: (w, slope_x, slope_y). ``restraints[node]`` marks
    constrained DOFs. Nodal loads and returned reactions use physical
    (Fz, Mx, My); element pressure is positive
    in +w. The global sign convention is consistent within this module.
    """
    np = _numpy()
    nodes, elements = list(nodes), list(elements)
    if not nodes or not elements:
        raise ValueError("at least one node and one Q4 plate are required")
    if len({n.id for n in nodes}) != len(nodes) or len({e.id for e in elements}) != len(elements):
        raise ValueError("node and element IDs must be unique")
    for value, name in ((youngs_modulus_pa,"Young's modulus"),(thickness_m,"thickness"),
                        (shear_correction,"shear correction"),(tolerance,"tolerance")):
        if not isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be finite and positive")
    if not isfinite(poisson_ratio) or not -1.0 < poisson_ratio < 0.5:
        raise ValueError("Poisson ratio must be between -1 and 0.5")
    index = {n.id:i for i,n in enumerate(nodes)}
    coords_all = np.array([(n.x_m,n.y_m) for n in nodes], dtype=float)
    ndof = 3*len(nodes)
    k_global = np.zeros((ndof,ndof), dtype=float)
    f_global = np.zeros(ndof, dtype=float)
    pressures = dict(element_pressure_n_m2 or {})
    nodal_loads = dict(nodal_loads or {})
    element_cache = {}
    for eid, q in pressures.items():
        if eid not in {e.id for e in elements} or not isfinite(q):
            raise ValueError(f"invalid pressure mapping for element {eid!r}")
    for nid, load in nodal_loads.items():
        if nid not in index or len(load) != 3 or not all(isfinite(v) for v in load):
            raise ValueError(f"invalid nodal load for node {nid!r}")
        # API moments are physical (Mx, My); the plate slope DOFs are the
        # conjugate generalized rotations (rx=-physical_y, ry=physical_x).
        f_global[3*index[nid]:3*index[nid]+3] += np.asarray((load[0],-load[2],load[1]), dtype=float)
    for element in elements:
        if any(nid not in index for nid in element.nodes):
            raise ValueError(f"{element.id}: references an unknown node")
        ids = [index[nid] for nid in element.nodes]
        coords = coords_all[ids]
        ke, fe = _element_matrices(np, coords, youngs_modulus_pa, poisson_ratio, thickness_m,
                                   shear_correction, distributed_load_n_m2=pressures.get(element.id,0.0))
        dofs = [3*i+j for i in ids for j in range(3)]
        k_global[np.ix_(dofs,dofs)] += ke
        f_global[dofs] += fe
        element_cache[element.id] = (ids, coords, dofs)
    constrained = []
    for nid, flags in restraints.items():
        if nid not in index or len(flags) != 3:
            raise ValueError(f"invalid restraint definition for node {nid!r}")
        constrained.extend(3*index[nid]+j for j, flag in enumerate(flags) if bool(flag))
    constrained = sorted(set(constrained))
    if not constrained:
        raise ValueError("at least one restraint is required")
    free = np.array([i for i in range(ndof) if i not in set(constrained)], dtype=int)
    if not len(free):
        raise ValueError("all plate degrees of freedom are restrained")
    kff = k_global[np.ix_(free,free)]
    if np.linalg.matrix_rank(kff, tol=max(1e-12, np.linalg.norm(kff,2)*1e-12)) < len(free):
        raise ValueError("plate stiffness is singular: supports, mesh connectivity, or element quality are insufficient")
    displacement = np.zeros(ndof, dtype=float)
    try:
        displacement[free] = np.linalg.solve(kff, f_global[free])
    except np.linalg.LinAlgError as exc:
        raise ValueError("plate stiffness solve failed; model may contain a mechanism") from exc
    residual = k_global @ displacement - f_global
    reactions = residual.copy()
    force_residual = float(np.sum(f_global[0::3]) + np.sum(reactions[0::3]))
    # Moments about the global origin include nodal couples and vertical force lever arms.
    applied_mx = float(sum(load[1] for load in nodal_loads.values()) +
                       np.dot(coords_all[:,1], f_global[0::3]))
    applied_my = float(sum(load[2] for load in nodal_loads.values()) -
                       np.dot(coords_all[:,0], f_global[0::3]))
    # Convert generalized reaction couples back to physical Cartesian moments.
    physical_reaction_mx = reactions[2::3]
    physical_reaction_my = -reactions[1::3]
    reaction_mx = float(np.sum(physical_reaction_mx) + np.dot(coords_all[:,1], reactions[0::3]))
    reaction_my = float(np.sum(physical_reaction_my) - np.dot(coords_all[:,0], reactions[0::3]))
    force_scale = max(1.0, float(np.sum(np.abs(f_global[0::3]))))
    moment_scale = max(1.0, float(np.sum(np.abs(f_global[1::3])) + np.sum(np.abs(f_global[2::3])) +
                           np.sum(np.abs(coords_all))*np.sum(np.abs(f_global[0::3]))))
    eq = {"force_z_residual_N": force_residual,
          "moment_x_residual_Nm": applied_mx + reaction_mx,
          "moment_y_residual_Nm": applied_my + reaction_my}
    passed = (abs(eq["force_z_residual_N"]) <= tolerance*force_scale and
              abs(eq["moment_x_residual_Nm"]) <= tolerance*moment_scale and
              abs(eq["moment_y_residual_Nm"]) <= tolerance*moment_scale)
    element_results = []
    for element in elements:
        ids, coords, dofs = element_cache[element.id]
        ue = displacement[dofs]
        moments = []
        shear_forces = []
        for xi, eta in ((-1/3**0.5,-1/3**0.5),(1/3**0.5,-1/3**0.5),
                        (1/3**0.5,1/3**0.5),(-1/3**0.5,1/3**0.5)):
            _, _, _, grads, _, _ = _kinematics(np, coords, xi, eta)
            curvature = _bending_matrix(np,grads) @ ue
            d = youngs_modulus_pa*thickness_m**3/(12*(1-poisson_ratio**2)) * np.array(
                [[1,poisson_ratio,0],[poisson_ratio,1,0],[0,0,(1-poisson_ratio)/2]])
            moments.append(d @ curvature)
            b_s = _mitc4_shear_matrix(np,coords,xi,eta)
            gamma = b_s @ ue
            shear_g = youngs_modulus_pa/(2.0*(1.0+poisson_ratio))
            shear_forces.append(shear_correction*shear_g*thickness_m*gamma)
        mean_m = np.mean(np.asarray(moments),axis=0)
        mean_q = np.mean(np.asarray(shear_forces),axis=0)
        element_results.append({"element_id":element.id,
                                "mean_moment_resultants_Nm_per_m":tuple(float(v) for v in mean_m),
                                "mean_shear_resultants_N_per_m":tuple(float(v) for v in mean_q),
                                "max_abs_moment_resultant_Nm_per_m":float(np.max(np.abs(moments)))})
    return {"solver":"continuum-mindlin-reissner-mitc4-q4", "units":"SI",
            "dof_per_node":3,"dof_order":["w_m","slope_x_rad","slope_y_rad"],
            "displacements":{n.id:tuple(float(v) for v in displacement[3*i:3*i+3]) for i,n in enumerate(nodes)},
            "reactions":{n.id:(float(reactions[3*i]),float(reactions[3*i+2]),float(-reactions[3*i+1]))
                         for i,n in enumerate(nodes)},
            "element_results":element_results,"equilibrium":eq,
            "global_equilibrium_passed":bool(passed),
            "max_abs_displacement_m":float(np.max(np.abs(displacement[0::3]))),
            "integration":{"bending":"2x2 Gauss","transverse_shear":"MITC4 assumed covariant shear at tying points; evaluated 2x2 Gauss"},
            "scope":"flat homogeneous isotropic plate; linear small-deflection bending; no membrane, contact, plasticity, geometric nonlinearity, or general 6-DOF shell"}
