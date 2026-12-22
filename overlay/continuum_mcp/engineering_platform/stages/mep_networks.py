"""Extended MEP network solvers: loop hydraulics, duct pressure loss and AC load flow.

All solvers are intentionally scoped. Hydraulic loop solving uses a supplied
quadratic head-loss coefficient per branch; duct calculations use Darcy-Weisbach;
electrical load flow is balanced positive-sequence per-unit Newton solving.
"""
from __future__ import annotations
from dataclasses import dataclass
from collections import defaultdict, deque
from math import isfinite, log10, pi, sqrt
from typing import Mapping


@dataclass(frozen=True)
class HydraulicBranch:
    id: str
    start: str
    end: str
    resistance_m_per_m6_s2: float
    pump_head_m: float = 0.0
    def __post_init__(self):
        if not self.id or not self.start or not self.end or self.start == self.end:
            raise ValueError("hydraulic branch needs unique identity and distinct endpoints")
        if not isfinite(self.resistance_m_per_m6_s2) or self.resistance_m_per_m6_s2 < 0:
            raise ValueError("hydraulic resistance must be finite and non-negative")
        if not isfinite(self.pump_head_m): raise ValueError("pump head must be finite")


def _scipy_optimize():
    try:
        import numpy as np
        from scipy.optimize import root
        return np, root
    except ImportError as exc:
        raise RuntimeError("extended network solvers require optional dependencies numpy and scipy") from exc


def solve_hydraulic_loop_network(branches, demands_m3_s: Mapping[str, float], *, source_node: str,
                                 source_head_m: float, tolerance: float = 1e-9):
    """Solve signed branch flows and nodal heads for a connected network with loops.

    Positive nodal demand is withdrawal. The source injection is inferred as the
    negative sum of demands. Each branch follows H_start-H_end+pump_head=R*Q*|Q|.
    R must be supplied by the caller in consistent SI units.
    """
    np, root = _scipy_optimize()
    branches = list(branches); demands = {str(k): float(v) for k, v in demands_m3_s.items()}
    if not branches or len({b.id for b in branches}) != len(branches):
        raise ValueError("non-empty branches with unique IDs are required")
    if not source_node or not isfinite(source_head_m) or not isfinite(tolerance) or tolerance <= 0:
        raise ValueError("source node, finite source head and positive tolerance are required")
    if any(not isfinite(v) for v in demands.values()): raise ValueError("demands must be finite")
    nodes = set()
    adjacency = defaultdict(set)
    for b in branches:
        nodes.update((b.start, b.end)); adjacency[b.start].add(b.end); adjacency[b.end].add(b.start)
    if source_node not in nodes or set(demands) - nodes: raise ValueError("source or demand node is not in the network")
    seen = {source_node}; queue = deque([source_node])
    while queue:
        n = queue.popleft()
        for nxt in adjacency[n]:
            if nxt not in seen: seen.add(nxt); queue.append(nxt)
    if seen != nodes: raise ValueError("hydraulic network must be connected to its source")
    node_order = sorted(nodes); non_source = [n for n in node_order if n != source_node]
    node_index = {n: i for i, n in enumerate(node_order)}
    branch_count = len(branches); unknown_heads = non_source
    # Linear continuity provides a useful initial flow guess even in looped systems.
    incidence = np.zeros((len(non_source), branch_count))
    target = np.array([demands.get(n, 0.0) for n in non_source], dtype=float)
    for j, b in enumerate(branches):
        if b.end != source_node: incidence[non_source.index(b.end), j] += 1.0
        if b.start != source_node: incidence[non_source.index(b.start), j] -= 1.0
    q0 = np.linalg.lstsq(incidence, target, rcond=None)[0]
    h0 = np.full(len(non_source), float(source_head_m) * 0.95)
    x0 = np.concatenate((q0, h0))
    flow_scale = max(1e-6, max((abs(v) for v in demands.values()), default=0.0))
    head_scale = max(1.0, abs(float(source_head_m)))

    def residual(x):
        flows = x[:branch_count]
        heads = {source_node: float(source_head_m)}
        heads.update({node: float(x[branch_count + i]) for i, node in enumerate(unknown_heads)})
        energy = [(heads[b.start] - heads[b.end] + b.pump_head_m -
                   b.resistance_m_per_m6_s2 * flows[j] * abs(flows[j])) / head_scale
                  for j, b in enumerate(branches)]
        continuity = []
        for node in non_source:
            net_in = sum(flows[j] for j, b in enumerate(branches) if b.end == node)
            net_out = sum(flows[j] for j, b in enumerate(branches) if b.start == node)
            continuity.append((net_in - net_out - demands.get(node, 0.0)) / flow_scale)
        return np.asarray(energy + continuity, dtype=float)

    result = root(residual, x0, method="hybr", tol=min(1e-10, tolerance))
    final_residual = residual(result.x)
    max_scaled = float(np.max(np.abs(final_residual)))
    if not result.success and max_scaled > tolerance:
        raise ValueError(f"hydraulic loop solver did not converge: {result.message}; scaled residual={max_scaled:g}")
    flows = {b.id: float(result.x[j]) for j, b in enumerate(branches)}
    heads = {source_node: float(source_head_m)}
    heads.update({node: float(result.x[branch_count + i]) for i, node in enumerate(unknown_heads)})
    energy_residuals = {b.id: heads[b.start] - heads[b.end] + b.pump_head_m -
                        b.resistance_m_per_m6_s2 * flows[b.id] * abs(flows[b.id]) for b in branches}
    continuity_residuals = {}
    for node in non_source:
        continuity_residuals[node] = (sum(flows[b.id] for b in branches if b.end == node) -
                                      sum(flows[b.id] for b in branches if b.start == node) - demands.get(node, 0.0))
    max_energy = max(abs(v) for v in energy_residuals.values())
    max_continuity = max((abs(v) for v in continuity_residuals.values()), default=0.0)
    passed = max_energy <= max(tolerance, tolerance * head_scale) and max_continuity <= max(tolerance, tolerance * flow_scale)
    if not passed: raise ValueError(f"hydraulic solution residuals exceed tolerance: energy={max_energy:g}m, continuity={max_continuity:g}m3/s")
    return {"solver": "continuum-hydraulic-loop-newton", "flows_m3_s": flows,
            "heads_m": heads, "energy_residuals_m": energy_residuals,
            "continuity_residuals_m3_s": continuity_residuals,
            "max_energy_residual_m": max_energy, "max_continuity_residual_m3_s": max_continuity,
            "converged": True, "scope": "steady incompressible flow; caller-supplied quadratic resistance and fixed pump head"}


def calculate_duct_pressure_drop(flow_m3_s: float, width_m: float, height_m: float,
                                 length_m: float, roughness_m: float = 0.00009,
                                 air_density_kg_m3: float = 1.204, dynamic_viscosity_pa_s: float = 1.81e-5,
                                 minor_loss_coefficient: float = 0.0):
    """Rectangular-duct Darcy-Weisbach pressure loss using hydraulic diameter."""
    values = (flow_m3_s, width_m, height_m, length_m, roughness_m, air_density_kg_m3,
              dynamic_viscosity_pa_s, minor_loss_coefficient)
    if not all(isfinite(v) for v in values): raise ValueError("duct inputs must be finite")
    if min(width_m, height_m, air_density_kg_m3, dynamic_viscosity_pa_s) <= 0 or min(length_m, roughness_m, minor_loss_coefficient) < 0:
        raise ValueError("invalid duct dimensions or fluid properties")
    area = width_m * height_m
    perimeter = 2.0 * (width_m + height_m)
    hydraulic_diameter = 4.0 * area / perimeter
    velocity = flow_m3_s / area
    reynolds = abs(velocity) * hydraulic_diameter * air_density_kg_m3 / dynamic_viscosity_pa_s
    if reynolds <= 1e-12:
        friction = 0.0
    elif reynolds < 2300:
        friction = 64.0 / reynolds
    else:
        friction = 0.25 / (log10(roughness_m / (3.7 * hydraulic_diameter) + 5.74 / (reynolds ** 0.9)) ** 2)
    velocity_pressure = 0.5 * air_density_kg_m3 * velocity * velocity
    major = friction * (length_m / hydraulic_diameter) * velocity_pressure
    minor = minor_loss_coefficient * velocity_pressure
    return {"area_m2": area, "hydraulic_diameter_m": hydraulic_diameter, "velocity_m_s": velocity,
            "reynolds_number": reynolds, "friction_factor": friction,
            "major_pressure_drop_pa": major, "minor_pressure_drop_pa": minor,
            "total_pressure_drop_pa": major + minor, "method": "Darcy-Weisbach rectangular hydraulic diameter"}


@dataclass(frozen=True)
class PowerBus:
    id: str
    kind: str
    p_load_mw: float = 0.0
    q_load_mvar: float = 0.0
    voltage_pu: float = 1.0
    angle_deg: float = 0.0
    def __post_init__(self):
        if not self.id or self.kind not in {"slack", "pq"}: raise ValueError("bus requires ID and slack/pq kind")
        if not all(isfinite(v) for v in (self.p_load_mw, self.q_load_mvar, self.voltage_pu, self.angle_deg)):
            raise ValueError("bus values must be finite")
        if self.voltage_pu <= 0: raise ValueError("bus voltage setpoint must be positive")
        if self.kind == "slack" and (self.p_load_mw != 0 or self.q_load_mvar != 0):
            raise ValueError("slack bus load must be represented by the network balance, not specified as PQ demand")


@dataclass(frozen=True)
class PowerBranch:
    id: str
    start: str
    end: str
    r_pu: float
    x_pu: float
    b_pu: float = 0.0
    def __post_init__(self):
        if not self.id or not self.start or not self.end or self.start == self.end: raise ValueError("invalid power branch")
        if not all(isfinite(v) for v in (self.r_pu, self.x_pu, self.b_pu)) or self.r_pu < 0 or self.x_pu < 0 or (self.r_pu == 0 and self.x_pu == 0):
            raise ValueError("branch impedance must be finite and non-zero with nonnegative R/X")


def solve_balanced_ac_power_flow(buses, branches, *, base_mva: float, tolerance: float = 1e-9):
    """Balanced positive-sequence AC load flow in per-unit using Newton's method."""
    np, root = _scipy_optimize()
    buses = list(buses); branches = list(branches)
    if not isfinite(base_mva) or base_mva <= 0: raise ValueError("base_mva must be positive")
    ids = [b.id for b in buses]
    if not buses or len(set(ids)) != len(ids) or len({b.id for b in branches}) != len(branches): raise ValueError("bus and branch IDs must be unique")
    slack = [b for b in buses if b.kind == "slack"]
    if len(slack) != 1: raise ValueError("exactly one slack bus is required")
    index = {bus_id: i for i, bus_id in enumerate(ids)}
    ybus = np.zeros((len(buses), len(buses)), dtype=complex)
    adjacency = defaultdict(set)
    for branch in branches:
        if branch.start not in index or branch.end not in index: raise ValueError(f"{branch.id}: unknown bus")
        y = 1.0 / complex(branch.r_pu, branch.x_pu)
        i, j = index[branch.start], index[branch.end]
        ybus[i, i] += y + 0.5j * branch.b_pu
        ybus[j, j] += y + 0.5j * branch.b_pu
        ybus[i, j] -= y; ybus[j, i] -= y
        adjacency[branch.start].add(branch.end); adjacency[branch.end].add(branch.start)
    seen = {slack[0].id}; queue = deque(seen)
    while queue:
        node = queue.popleft()
        for nxt in adjacency[node]:
            if nxt not in seen: seen.add(nxt); queue.append(nxt)
    if seen != set(ids): raise ValueError("all buses must be electrically connected to the slack bus")
    slack_bus = slack[0]; slack_i = index[slack_bus.id]
    pq = [b for b in buses if b.kind == "pq"]
    if not pq: return {"converged": True, "buses": {slack_bus.id: {"voltage_pu": slack_bus.voltage_pu, "angle_deg": slack_bus.angle_deg}}, "base_mva": base_mva, "scope": "balanced positive-sequence steady-state"}
    pq_indices = [index[b.id] for b in pq]
    v_slack = slack_bus.voltage_pu * np.exp(1j * np.deg2rad(slack_bus.angle_deg))
    v0 = np.ones(len(buses), dtype=complex); v0[slack_i] = v_slack
    specified = {index[b.id]: complex(-b.p_load_mw / base_mva, -b.q_load_mvar / base_mva) for b in pq}
    x0 = np.concatenate((v0.real[pq_indices], v0.imag[pq_indices]))

    def residual(x):
        v = v0.copy(); v[pq_indices] = x[:len(pq)] + 1j * x[len(pq):]
        current = ybus @ v
        calculated = v * np.conj(current)
        return np.array([part for i in pq_indices for part in
                         (calculated[i].real - specified[i].real, calculated[i].imag - specified[i].imag)])

    solved = root(residual, x0, method="hybr", tol=tolerance)
    res = residual(solved.x)
    if (not solved.success and np.max(np.abs(res)) > tolerance) or np.max(np.abs(res)) > max(tolerance * 10, 1e-8):
        raise ValueError(f"AC power flow did not converge: {solved.message}; mismatch={np.max(np.abs(res)):g} pu")
    voltages = v0.copy(); voltages[pq_indices] = solved.x[:len(pq)] + 1j * solved.x[len(pq):]
    currents = ybus @ voltages; injections = voltages * np.conj(currents)
    bus_results = {bus.id: {"voltage_pu": float(abs(voltages[index[bus.id]])),
                            "angle_deg": float(np.rad2deg(np.angle(voltages[index[bus.id]]))),
                            "p_injection_mw": float(injections[index[bus.id]].real * base_mva),
                            "q_injection_mvar": float(injections[index[bus.id]].imag * base_mva)} for bus in buses}
    branch_results = {}
    for branch in branches:
        i, j = index[branch.start], index[branch.end]
        y = 1.0 / complex(branch.r_pu, branch.x_pu)
        i_from = (voltages[i] - voltages[j]) * y + 0.5j * branch.b_pu * voltages[i]
        i_to = (voltages[j] - voltages[i]) * y + 0.5j * branch.b_pu * voltages[j]
        s_from = voltages[i] * np.conj(i_from) * base_mva
        s_to = voltages[j] * np.conj(i_to) * base_mva
        branch_results[branch.id] = {"p_from_mw": float(s_from.real), "q_from_mvar": float(s_from.imag),
                                     "p_to_mw": float(s_to.real), "q_to_mvar": float(s_to.imag),
                                     "p_loss_mw": float(s_from.real + s_to.real),
                                     "q_loss_mvar": float(s_from.imag + s_to.imag)}
    return {"converged": True, "solver": "continuum-balanced-ac-newton", "base_mva": base_mva,
            "buses": bus_results, "branches": branch_results,
            "total_real_losses_mw": float(sum(v["p_loss_mw"] for v in branch_results.values())),
            "max_power_mismatch_pu": float(np.max(np.abs(res))),
            "scope": "balanced positive-sequence steady-state; no unbalanced phases, protection or transients"}
