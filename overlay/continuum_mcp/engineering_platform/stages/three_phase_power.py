"""Unbalanced three-phase ABC steady-state Newton power flow.

All electrical quantities are per-unit unless a field explicitly says otherwise.
``base_mva`` is the three-phase system base; each phase load is specified in
per-unit on the corresponding one-third phase base. Loads are positive
consumption; branch impedance is a full 3x3 phase matrix
including mutual coupling. This is a fundamental-frequency steady-state solver,
not a short-circuit, harmonics, protection, grounding-design, or transient tool.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Sequence


DEFAULT_ABC = (1+0j, complex(-0.5,-0.8660254037844386), complex(-0.5,0.8660254037844386))


@dataclass(frozen=True)
class ThreePhaseBus:
    id: str
    kind: str
    load_pu: tuple[complex, complex, complex] = (0j,0j,0j)
    slack_voltage_pu: tuple[complex, complex, complex] = DEFAULT_ABC

    def __post_init__(self):
        if not self.id or self.kind not in {"slack","pq"}:
            raise ValueError("bus requires an ID and kind 'slack' or 'pq'")
        if len(self.load_pu) != 3 or len(self.slack_voltage_pu) != 3:
            raise ValueError("each bus must define exactly three phase values")
        for z in (*self.load_pu,*self.slack_voltage_pu):
            if not isfinite(complex(z).real) or not isfinite(complex(z).imag):
                raise ValueError("three-phase bus values must be finite")
        if self.kind == "slack" and any(abs(complex(z)) > 1e-14 for z in self.load_pu):
            raise ValueError("slack-bus load must be represented by calculated source injection")
        if self.kind == "slack" and any(abs(complex(z)) <= 1e-12 for z in self.slack_voltage_pu):
            raise ValueError("slack phase voltages must be non-zero")


@dataclass(frozen=True)
class ThreePhaseBranch:
    id: str
    start: str
    end: str
    z_abc_pu: tuple[tuple[complex,complex,complex],
                    tuple[complex,complex,complex],
                    tuple[complex,complex,complex]]

    def __post_init__(self):
        if not self.id or not self.start or not self.end or self.start == self.end:
            raise ValueError("branch requires an ID and distinct endpoint buses")
        if len(self.z_abc_pu) != 3 or any(len(row) != 3 for row in self.z_abc_pu):
            raise ValueError("branch z_abc_pu must be a 3x3 phase impedance matrix")
        if not all(isfinite(complex(z).real) and isfinite(complex(z).imag)
                   for row in self.z_abc_pu for z in row):
            raise ValueError("branch impedance entries must be finite")


class PowerFlowConvergenceError(RuntimeError):
    def __init__(self, message: str, *, iterations: int, mismatch_pu: float):
        super().__init__(message)
        self.iterations = int(iterations)
        self.mismatch_pu = float(mismatch_pu)


def _numpy():
    try:
        import numpy as np
        return np
    except ImportError as exc:
        raise RuntimeError("three-phase power flow requires NumPy") from exc


def _phase_matrix(np, matrix, branch_id):
    z = np.asarray(matrix, dtype=complex)
    if z.shape != (3,3):
        raise ValueError(f"{branch_id}: impedance matrix must be 3x3")
    if not np.allclose(z,z.T,rtol=1e-9,atol=1e-12):
        raise ValueError(f"{branch_id}: passive mutual impedance matrix must be symmetric")
    resistance_eigenvalues = np.linalg.eigvalsh(z.real)
    if float(np.min(resistance_eigenvalues)) < -1e-10:
        raise ValueError(f"{branch_id}: real-part resistance matrix must be positive semidefinite")
    cond = float(np.linalg.cond(z))
    if not isfinite(cond) or cond > 1e12:
        raise ValueError(f"{branch_id}: impedance matrix is singular or ill-conditioned")
    return np.linalg.inv(z)


def solve_unbalanced_three_phase_power_flow(buses: Sequence[ThreePhaseBus],
                                             branches: Sequence[ThreePhaseBranch], *,
                                             base_mva: float,
                                             tolerance: float = 1e-9,
                                             max_iterations: int = 40,
                                             minimum_voltage_pu: float = 0.05) -> dict:
    """Newton solve in rectangular phase-voltage coordinates.

    The Ybus is assembled as 3x3 blocks per bus pair. Each PQ bus contributes
    independent P/Q equations for phases A, B and C. The slack bus fixes all
    three phase voltages. A finite-difference Jacobian and damped Newton step
    are used to avoid assumptions about balanced sequence components.
    """
    np = _numpy()
    buses, branches = list(buses), list(branches)
    if not isfinite(base_mva) or base_mva <= 0:
        raise ValueError("base_mva must be finite and positive")
    if not isfinite(tolerance) or tolerance <= 0 or not isinstance(max_iterations,int) or max_iterations < 1:
        raise ValueError("tolerance and max_iterations must be positive")
    if not isfinite(minimum_voltage_pu) or minimum_voltage_pu <= 0:
        raise ValueError("minimum_voltage_pu must be positive")
    bus_ids = [b.id for b in buses]
    branch_ids = [b.id for b in branches]
    if not buses or len(set(bus_ids)) != len(bus_ids) or len(set(branch_ids)) != len(branch_ids):
        raise ValueError("bus and branch IDs must be non-empty and unique")
    slack = [b for b in buses if b.kind == "slack"]
    if len(slack) != 1:
        raise ValueError("exactly one three-phase slack bus is required")
    bus_index = {bus_id:i for i,bus_id in enumerate(bus_ids)}
    nb = len(buses)
    ybus = np.zeros((3*nb,3*nb),dtype=complex)
    adjacency = {bid:set() for bid in bus_ids}
    branch_y = {}
    for branch in branches:
        if branch.start not in bus_index or branch.end not in bus_index:
            raise ValueError(f"{branch.id}: unknown endpoint bus")
        y = _phase_matrix(np,branch.z_abc_pu,branch.id)
        branch_y[branch.id] = y
        i,j = bus_index[branch.start],bus_index[branch.end]
        si,sj = slice(3*i,3*i+3),slice(3*j,3*j+3)
        ybus[si,si] += y; ybus[sj,sj] += y
        ybus[si,sj] -= y; ybus[sj,si] -= y
        adjacency[branch.start].add(branch.end); adjacency[branch.end].add(branch.start)
    # Connectivity is required for every bus; isolated buses do not get silently ignored.
    seen = {slack[0].id}; pending = [slack[0].id]
    while pending:
        current = pending.pop()
        for nxt in adjacency[current]:
            if nxt not in seen:
                seen.add(nxt); pending.append(nxt)
    if seen != set(bus_ids):
        raise ValueError("all buses must be connected to the slack bus")
    slack_i = bus_index[slack[0].id]
    slack_slice = slice(3*slack_i,3*slack_i+3)
    v_fixed = np.asarray(slack[0].slack_voltage_pu,dtype=complex)
    pq_indices = [i for i,b in enumerate(buses) if b.kind == "pq"]
    unknown_bus_phases = [3*i+p for i in pq_indices for p in range(3)]
    fixed_indices = [i for i in range(3*nb) if i not in set(unknown_bus_phases)]
    v_start = np.ones(3*nb,dtype=complex)
    # Initial non-slack voltage follows the corresponding slack phase phasor.
    for i in range(nb):
        v_start[3*i:3*i+3] = v_fixed
    v_start[slack_slice] = v_fixed
    specified = np.zeros(3*nb,dtype=complex)
    for i in pq_indices:
        specified[3*i:3*i+3] = -np.asarray(buses[i].load_pu,dtype=complex)
    x = np.concatenate((v_start[unknown_bus_phases].real,v_start[unknown_bus_phases].imag))

    def unpack(xv):
        v = v_start.copy()
        n = len(unknown_bus_phases)
        v[unknown_bus_phases] = xv[:n] + 1j*xv[n:]
        return v

    def mismatch(xv):
        v = unpack(xv)
        current = ybus @ v
        calculated = v*np.conj(current)
        delta = calculated[unknown_bus_phases]-specified[unknown_bus_phases]
        return np.concatenate((delta.real,delta.imag))

    if len(x):
        norm = float(np.max(np.abs(mismatch(x))))
        iteration = 0
        for iteration in range(1,max_iterations+1):
            r = mismatch(x); norm = float(np.max(np.abs(r)))
            if norm <= tolerance:
                break
            nvar = len(x)
            jac = np.empty((len(r),nvar),dtype=float)
            for col in range(nvar):
                step = 1e-7*max(1.0,abs(float(x[col])))
                trial = x.copy(); trial[col] += step
                jac[:,col] = (mismatch(trial)-r)/step
            try:
                delta = np.linalg.solve(jac,-r)
            except np.linalg.LinAlgError as exc:
                raise PowerFlowConvergenceError("Newton Jacobian is singular; check network topology and operating point",
                                                iterations=iteration,mismatch_pu=norm) from exc
            # Backtracking prevents a Newton step from jumping to a nonphysical low-voltage branch.
            accepted = False
            alpha = 1.0
            for _ in range(14):
                candidate = x + alpha*delta
                candidate_v = unpack(candidate)
                min_v = min(abs(candidate_v[k]) for k in unknown_bus_phases)
                candidate_norm = float(np.max(np.abs(mismatch(candidate))))
                if min_v >= minimum_voltage_pu and candidate_norm < norm:
                    x = candidate; accepted = True; break
                alpha *= 0.5
            if not accepted:
                raise PowerFlowConvergenceError("damped Newton step failed to reduce mismatch; operating point may be infeasible",
                                                iterations=iteration,mismatch_pu=norm)
        final_residual = mismatch(x)
        mismatch_max = float(np.max(np.abs(final_residual))) if len(final_residual) else 0.0
        if mismatch_max > tolerance:
            raise PowerFlowConvergenceError(f"three-phase power flow did not converge within {max_iterations} iterations",
                                            iterations=max_iterations,mismatch_pu=mismatch_max)
    else:
        iteration=0; mismatch_max=0.0
    voltage = unpack(x)
    current_injection = ybus @ voltage
    s_injection = voltage*np.conj(current_injection)
    bus_results = {}
    for i,bus in enumerate(buses):
        phase = {}
        for p,label in enumerate("ABC"):
            v = voltage[3*i+p]; s = s_injection[3*i+p]
            phase[label] = {"voltage_pu":float(abs(v)),"angle_deg":float(np.rad2deg(np.angle(v))),
                            "p_injection_pu":float(s.real),"q_injection_pu":float(s.imag),
                            "p_load_pu":float(bus.load_pu[p].real),"q_load_pu":float(bus.load_pu[p].imag)}
        va,vb,vc = voltage[3*i:3*i+3]
        a = np.exp(2j*np.pi/3.0)
        v0 = (va+vb+vc)/3.0
        v1 = (va+a*vb+(a*a)*vc)/3.0
        v2 = (va+(a*a)*vb+a*vc)/3.0
        spread = 100*(max(abs(va),abs(vb),abs(vc))-min(abs(va),abs(vb),abs(vc)))/max(abs(va),abs(vb),abs(vc))
        bus_results[bus.id] = {"phases":phase,
                               "positive_sequence_voltage_pu":{"magnitude":float(abs(v1)),"angle_deg":float(np.rad2deg(np.angle(v1)))},
                               "negative_sequence_voltage_pu":{"magnitude":float(abs(v2)),"angle_deg":float(np.rad2deg(np.angle(v2)))},
                               "zero_sequence_voltage_pu":{"magnitude":float(abs(v0)),"angle_deg":float(np.rad2deg(np.angle(v0)))},
                               "voltage_unbalance_factor_percent":float(100*abs(v2)/max(abs(v1),1e-15)),
                               "phase_voltage_magnitude_spread_percent":float(spread)}
    branch_results = {}
    for branch in branches:
        i,j = bus_index[branch.start],bus_index[branch.end]
        vf,vt = voltage[3*i:3*i+3],voltage[3*j:3*j+3]
        ib = branch_y[branch.id] @ (vf-vt)
        sf = vf*np.conj(ib); st = vt*np.conj(-ib)
        phase = {label:{"i_from_pu_real":float(ib[p].real),"i_from_pu_imag":float(ib[p].imag),
                        "p_loss_pu":float((sf[p]+st[p]).real),"q_loss_pu":float((sf[p]+st[p]).imag)}
                 for p,label in enumerate("ABC")}
        branch_results[branch.id] = {"phases":phase,
                                     "p_loss_pu":float(np.sum((sf+st).real)/3.0),
                                     "q_loss_pu":float(np.sum((sf+st).imag)/3.0)}
    total_loss = float(sum(v["p_loss_pu"] for v in branch_results.values()))
    total_load = float(sum(sum(complex(z).real for z in bus.load_pu) for bus in buses)/3.0)
    source_p = float(sum(s_injection[slack_slice].real)/3.0)
    balance_residual = source_p-total_load-total_loss
    return {"solver":"continuum-unbalanced-abc-newton-rectangular", "converged":True,
            "iterations":iteration,"base_mva":float(base_mva),"buses":bus_results,
            "branches":branch_results,"total_real_losses_pu":total_loss,
            "total_real_losses_mw":total_loss*base_mva,
            "source_real_injection_mw":source_p*base_mva,
            "total_real_load_mw":total_load*base_mva,
            "real_power_balance_residual_pu":float(balance_residual),
            "max_power_mismatch_pu":mismatch_max,
            "model":{"phases":["A","B","C"],"mutual_coupling":True,
                     "neutral_displacement":"not modeled; three-wire phase-to-reference formulation",
                     "delta_load_conversion":"not implemented; input must be phase-to-neutral equivalent wye loads",
                     "harmonics":"not modeled","transformers":"ideal series-equivalent branches only; no vector groups/taps","fault_studies":"not modeled"},
            "base_convention":"base_mva is the three-phase aggregate base; per-phase load_pu values use base_mva/3",
            "scope":"fundamental-frequency unbalanced steady-state power flow; no protection, harmonics, neutral conductor, transformer vector-group, or transient analysis"}
