"""Fire protection: NFPA 13 sprinkler layout, hydraulics and NFPA 20 pump check.

What the engine does
--------------------
* Picks the density, design area, hose allowance and duration for a hazard class
  from the NFPA 13 tables, and lays out standard spray sprinklers so that the
  protection area and the spacing limits are satisfied.
* Runs a real hydraulic calculation on the pipe tree: every head discharges
  Q = K sqrt(P), Hazen-Williams friction on each pipe from the total downstream
  flow, elevation pressure, and an outer iteration that re-balances the head
  flows as the upstream pressure raises them. The output is the demand at the
  supply point: flow including the hose allowance, and pressure.
* Checks a fire pump curve against the NFPA 20 envelope (150 % of rated flow at
  no less than 65 % of rated head, shut-off no more than 140 % of rated head)
  and against the system demand.

The SI form of Hazen-Williams used here (10.67, exponents 1.852 / 4.871) is
validated in the tests against the NFPA 13 imperial worked example.

Not implemented, by name: hanging and bracing (NFPA 13 Ch. 17-18), storage
commodity classification, ESFR and special sprinklers, standpipes and hydrant
calculations, water supply test interpretation, and the tank/pump room design.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from math import ceil, isfinite, sqrt
from typing import Iterable, Mapping, Sequence

from ..structural.report import CalculationReport
from . import references as _references  # noqa: F401  registers this discipline's clause list

BAR_PER_M_WATER = 0.0980665
PSI_PER_FT_WATER = 0.433527


@dataclass(frozen=True)
class HazardClass:
    key: str
    density_mm_per_min: float
    design_area_m2: float
    hose_allowance_lpm: float
    duration_min: float
    max_coverage_m2: float
    max_spacing_m: float
    label_ar: str

    def __post_init__(self) -> None:
        if self.density_mm_per_min <= 0 or self.design_area_m2 <= 0:
            raise ValueError("density and design area must be positive")


HAZARDS: dict[str, HazardClass] = {
    "light": HazardClass("light", 4.1, 140.0, 380.0, 30.0, 20.9, 4.6, "خطورة خفيفة"),
    "ordinary_1": HazardClass("ordinary_1", 6.1, 140.0, 946.0, 60.0, 12.1, 4.6, "خطورة عادية 1"),
    "ordinary_2": HazardClass("ordinary_2", 8.1, 140.0, 946.0, 60.0, 12.1, 4.6, "خطورة عادية 2"),
    "extra_1": HazardClass("extra_1", 12.2, 232.0, 1893.0, 90.0, 9.3, 3.7, "خطورة إضافية 1"),
    "extra_2": HazardClass("extra_2", 16.3, 232.0, 1893.0, 120.0, 9.3, 3.7, "خطورة إضافية 2"),
}

MIN_SPRINKLER_SPACING_M = 1.8      # NFPA 13 §8.5.1: 6 ft between sprinklers


@dataclass
class SprinklerLayout:
    report: CalculationReport
    rows: int
    columns: int
    count: int
    spacing_along_m: float
    spacing_between_m: float
    coverage_m2: float
    status: str


def sprinkler_layout(room_length_m: float, room_width_m: float, hazard: HazardClass, *,
                     spacing_limit_m: float | None = None) -> SprinklerLayout:
    """Grid layout of standard spray sprinklers over a rectangular room."""
    if room_length_m <= 0 or room_width_m <= 0:
        raise ValueError("room dimensions must be positive")
    limit = min(hazard.max_spacing_m, spacing_limit_m) if spacing_limit_m else hazard.max_spacing_m
    report = CalculationReport("توزيع الرشاشات", "Sprinkler layout", "fire",
                               ("NFPA 13-2019",), scope_note="standard spray sprinklers on a rectangular ceiling")
    # The grid must satisfy both limits at once: the maximum spacing and the
    # maximum protection area per head. A square grid at the tighter of the two
    # is the starting point, then the count is reduced while both still hold.
    s_max = min(limit, sqrt(hazard.max_coverage_m2))
    n_length = max(2, ceil(room_length_m / s_max) + 1)
    n_width = max(2, ceil(room_width_m / s_max) + 1)

    def acceptable(along: int, across: int) -> bool:
        sa = room_length_m / (along - 1)
        sw = room_width_m / (across - 1)
        return (sa <= limit + 1e-9 and sw <= limit + 1e-9
                and sa * sw <= hazard.max_coverage_m2 + 1e-9)

    while n_length > 2 and acceptable(n_length - 1, n_width):
        n_length -= 1
    while n_width > 2 and acceptable(n_length, n_width - 1):
        n_width -= 1
    spacing_along = room_length_m / (n_length - 1)
    spacing_between = room_width_m / (n_width - 1)
    coverage = spacing_along * spacing_between
    count = n_length * n_width
    report.step("spacing_limit", "أقصى مسافة بين الرشاشات", "min(4.6 m, project limit)",
                limit, "m", "NFPA13.spacing", substitution=f"{hazard.label_ar}")
    report.step("count", "عدد الرشاشات", "n = rows x columns",
                count, "-", "NFPA13.spacing", substitution=f"{n_length} x {n_width}")
    report.step("spacing_along", "المسافة في اتجاه الطول", "L/(rows-1)", spacing_along, "m", "NFPA13.spacing")
    report.step("spacing_between", "المسافة في اتجاه العرض", "W/(cols-1)", spacing_between, "m", "NFPA13.spacing")
    report.step("coverage", "المساحة المحمية لكل رشاش", "S x L",
                coverage, "m2", "NFPA13.spacing",
                substitution=f"limit = {hazard.max_coverage_m2:g} m2")
    if coverage > hazard.max_coverage_m2 + 1e-9:
        report.finding("SPRINKLER_COVERAGE", "error",
                       f"coverage {coverage:.1f} m2 exceeds {hazard.max_coverage_m2:.1f} m2 for {hazard.key}",
                       "NFPA13.spacing")
    if max(spacing_along, spacing_between) > hazard.max_spacing_m + 1e-9:
        report.finding("SPRINKLER_SPACING", "error",
                       f"spacing {max(spacing_along, spacing_between):.2f} m exceeds {hazard.max_spacing_m:.1f} m",
                       "NFPA13.spacing")
    if min(spacing_along, spacing_between) < MIN_SPRINKLER_SPACING_M - 1e-9:
        report.finding("SPRINKLER_TOO_CLOSE", "review",
                       f"spacing {min(spacing_along, spacing_between):.2f} m is below the 1.8 m minimum: "
                       "adjacent heads can cool each other's element (cold soldering)",
                       "NFPA13.spacing")
    report.metrics.update({"count": count, "coverage_m2": coverage, "rows": n_length, "columns": n_width,
                           "spacing_along_m": spacing_along, "spacing_between_m": spacing_between})
    report.status = "failed" if report.errors else ("review_required" if report.findings else "checks_passed")
    return SprinklerLayout(report, n_length, n_width, count, spacing_along, spacing_between, coverage,
                           report.status)


def hazen_williams_head_loss_m(flow_m3s: float, diameter_m: float, length_m: float,
                               c_factor: float = 120.0) -> float:
    """Head loss in metres: h_f = 10.67 Q^1.852 / (C^1.852 D^4.871) per metre."""
    if flow_m3s < 0 or diameter_m <= 0 or length_m < 0:
        raise ValueError("flow, diameter and length must be non-negative with a positive diameter")
    if c_factor <= 0:
        raise ValueError("the Hazen-Williams C factor must be positive")
    if flow_m3s == 0.0:
        return 0.0
    return 10.67 * flow_m3s ** 1.852 / (c_factor ** 1.852 * diameter_m ** 4.871) * length_m


def hazen_williams_bar_per_m(flow_m3s: float, diameter_m: float, c_factor: float = 120.0) -> float:
    return hazen_williams_head_loss_m(flow_m3s, diameter_m, 1.0, c_factor) * BAR_PER_M_WATER


@dataclass(frozen=True)
class SprinklerHead:
    id: str
    node: str
    k_factor_lpm_bar: float
    coverage_m2: float

    def __post_init__(self) -> None:
        if self.k_factor_lpm_bar <= 0 or self.coverage_m2 <= 0:
            raise ValueError(f"head {self.id}: K factor and coverage must be positive")

    def flow_lpm(self, pressure_bar: float) -> float:
        if pressure_bar <= 0:
            return 0.0
        return self.k_factor_lpm_bar * sqrt(pressure_bar)

    def pressure_for_flow_bar(self, flow_lpm: float) -> float:
        if flow_lpm <= 0:
            return 0.0
        return (flow_lpm / self.k_factor_lpm_bar) ** 2


@dataclass(frozen=True)
class Pipe:
    id: str
    upstream: str
    downstream: str
    length_m: float
    diameter_mm: float
    c_factor: float = 120.0
    elevation_change_m: float = 0.0   # positive when the flow goes up

    def __post_init__(self) -> None:
        if self.length_m < 0 or self.diameter_mm <= 0:
            raise ValueError(f"pipe {self.id}: length must be non-negative and diameter positive")


@dataclass
class HydraulicResult:
    report: CalculationReport
    head_flows_lpm: dict[str, float]
    head_pressures_bar: dict[str, float]
    node_pressures_bar: dict[str, float]
    total_flow_lpm: float
    supply_flow_lpm: float
    supply_pressure_bar: float
    iterations: int
    status: str


def solve_sprinkler_tree(heads: Sequence[SprinklerHead], pipes: Sequence[Pipe], source_node: str,
                          hazard: HazardClass, *, hose_allowance_lpm: float | None = None,
                          tolerance: float = 1e-6, max_iterations: int = 100) -> HydraulicResult:
    """Hydraulic calculation of a tree system to the supply point."""
    if not heads:
        raise ValueError("at least one sprinkler head is required")
    head_by_node = {h.node: h for h in heads}
    if len(head_by_node) != len(heads):
        raise ValueError("two heads cannot sit on the same node")
    parent_pipe: dict[str, Pipe] = {}
    children: dict[str, list[str]] = {}
    for pipe in pipes:
        if pipe.downstream in parent_pipe:
            raise ValueError(f"node {pipe.downstream} has two upstream pipes: the network is not a tree")
        parent_pipe[pipe.downstream] = pipe
        children.setdefault(pipe.upstream, []).append(pipe.downstream)
    reachable = {source_node}
    stack = [source_node]
    while stack:
        node = stack.pop()
        for child in children.get(node, ()):
            if child in reachable:
                raise ValueError(f"pipe loop detected at node {child}")
            reachable.add(child)
            stack.append(child)
    missing = [h.node for h in heads if h.node not in reachable]
    if missing:
        raise ValueError(f"heads not connected to the source: {missing}")

    report = CalculationReport("الحساب الهيدروليكي للرشاشات", "Sprinkler hydraulic calculation", "fire",
                               ("NFPA 13-2019",), scope_note="tree system, density/area design, Hazen-Williams friction")
    required_flow = {h.id: hazard.density_mm_per_min * h.coverage_m2 for h in heads}
    flows = dict(required_flow)
    head_pressure = {h.id: h.pressure_for_flow_bar(required_flow[h.id]) for h in heads}
    node_actual: dict[str, float] = {}
    iterations = 0

    def flow_through(node: str) -> float:
        """Flow passing through a node: its own head plus every head downstream."""
        total = flows[head_by_node[node].id] if node in head_by_node else 0.0
        for child in children.get(node, ()):
            total += flow_through(child)
        return total

    def loss_bar(pipe: Pipe) -> float:
        q = flow_through(pipe.downstream) / 60000.0        # L/min -> m3/s
        friction = hazen_williams_head_loss_m(q, pipe.diameter_mm / 1000.0, pipe.length_m,
                                              pipe.c_factor) * BAR_PER_M_WATER
        return friction + pipe.elevation_change_m * BAR_PER_M_WATER

    def required_at(node: str) -> float:
        """Pressure the node must have so that everything downstream still works."""
        value = head_pressure[head_by_node[node].id] if node in head_by_node else 0.0
        for child in children.get(node, ()):
            value = max(value, required_at(child) + loss_bar(parent_pipe[child]))
        return value

    while iterations < max_iterations:
        iterations += 1
        # Bottom-up: what each node needs. Top-down: what each node actually gets.
        node_actual[source_node] = required_at(source_node)

        def deliver(node: str) -> None:
            for child in children.get(node, ()):
                node_actual[child] = node_actual[node] - loss_bar(parent_pipe[child])
                deliver(child)

        deliver(source_node)
        change = 0.0
        for head in heads:
            pressure = max(node_actual[head.node], 1e-9)
            head_pressure[head.id] = pressure
            new_flow = max(head.flow_lpm(pressure), required_flow[head.id])
            change = max(change, abs(new_flow - flows[head.id]))
            flows[head.id] = new_flow
        if change <= tolerance * max(1.0, max(flows.values())):
            break

    for head in heads:
        report.step(f"head_{head.id}", f"رشاش {head.id}",
                    "Q = K sqrt(P), minimum Q = density x coverage",
                    flows[head.id], "L/min", "NFPA13.k_factor",
                    substitution=f"K = {head.k_factor_lpm_bar:g}, coverage = {head.coverage_m2:g} m2, "
                                 f"P = {head_pressure[head.id]:.3f} bar")
    for pipe in pipes:
        q_lpm = flow_through(pipe.downstream)
        q_m3s = q_lpm / 60000.0
        loss = hazen_williams_head_loss_m(q_m3s, pipe.diameter_mm / 1000.0, pipe.length_m,
                                          pipe.c_factor) * BAR_PER_M_WATER
        report.step(f"pipe_{pipe.id}", f"ماسورة {pipe.id}",
                    "h_f = 10.67 Q^1.852/(C^1.852 D^4.871) L ; dp = h_f x 0.09807",
                    loss, "bar", "NFPA13.hazen_williams_si",
                    substitution=f"Q = {q_lpm:.1f} L/min, D = {pipe.diameter_mm:g} mm, C = {pipe.c_factor:g}, "
                                 f"L = {pipe.length_m:g} m, dz = {pipe.elevation_change_m:g} m")

    total_flow = flow_through(source_node)
    hose = hazard.hose_allowance_lpm if hose_allowance_lpm is None else hose_allowance_lpm
    supply_flow = total_flow + hose
    source_pressure = node_actual[source_node]
    report.step("system_flow", "تصرف الشبكة", "sum of the sprinkler flows", total_flow, "L/min",
                "NFPA13.density_area")
    report.step("hose", "بدل خراطيم الإطفاء", "hose allowance by hazard class", hose, "L/min",
                "NFPA13.density_area")
    report.step("supply_flow", "التصرف المطلوب عند المصدر", "Q_supply = Q_sprinklers + hose",
                supply_flow, "L/min", "NFPA13.density_area")
    report.step("supply_pressure", "الضغط المطلوب عند المصدر", "pressure at the source after all friction and elevation",
                source_pressure, "bar", "NFPA13.hazen_williams_si")
    protected_area = sum(h.coverage_m2 for h in heads)
    if protected_area < hazard.design_area_m2 - 1e-6:
        report.finding("DESIGN_AREA_SHORT", "error",
                       f"the modelled heads protect {protected_area:.0f} m2 against a design area of "
                       f"{hazard.design_area_m2:.0f} m2: the calculation must cover the full remote area",
                       "NFPA13.density_area")
    if iterations >= max_iterations:
        report.finding("HYDRAULIC_NOT_CONVERGED", "error",
                       "the head-flow iteration did not converge; check the network for a closed path or an impossible demand")
    report.metrics.update({"total_flow_lpm": total_flow, "supply_flow_lpm": supply_flow,
                           "supply_pressure_bar": source_pressure, "iterations": iterations,
                           "protected_area_m2": protected_area})
    status = "failed" if report.errors else ("review_required" if report.findings else "checks_passed")
    report.status = status
    return HydraulicResult(report, flows, head_pressure, node_actual, total_flow, supply_flow,
                           source_pressure, iterations, status)


@dataclass
class PumpCheckResult:
    report: CalculationReport
    head_at_150_percent_bar: float
    head_at_zero_flow_bar: float
    status: str


def fire_pump_check(curve: Sequence[tuple[float, float]], *, rated_flow_lpm: float,
                    rated_head_bar: float, demand_flow_lpm: float,
                    demand_pressure_bar: float) -> PumpCheckResult:
    """Check a pump curve against NFPA 20 and against the system demand."""
    if len(curve) < 2:
        raise ValueError("a pump curve needs at least two points")
    if rated_flow_lpm <= 0 or rated_head_bar <= 0:
        raise ValueError("rated flow and head must be positive")
    points = sorted(curve, key=lambda item: item[0])
    report = CalculationReport("اختيار مضخة الحريق", "Fire pump selection check", "fire",
                               ("NFPA 20-2019",), scope_note="centrifugal fire pump performance envelope")

    def head_at(flow: float) -> float | None:
        if flow <= points[0][0]:
            return points[0][1] if flow == points[0][0] else None
        if flow >= points[-1][0]:
            return points[-1][1] if flow == points[-1][0] else None
        for (q1, h1), (q2, h2) in zip(points, points[1:]):
            if q1 <= flow <= q2:
                return h1 + (h2 - h1) * (flow - q1) / (q2 - q1)
        return None

    h150 = head_at(1.5 * rated_flow_lpm)
    h0 = head_at(0.0) if points[0][0] == 0.0 else None
    report.step("rated", "نقطة التصميم", "rated flow and head", f"{rated_flow_lpm:g} / {rated_head_bar:g}",
                "", "L/min, bar", "NFPA20.pump")
    if h150 is None:
        report.finding("PUMP_CURVE_SHORT", "error",
                       "the curve does not extend to 150 % of the rated flow, so the NFPA 20 envelope cannot be checked",
                       "NFPA20.pump")
        h150 = 0.0
    else:
        ratio = h150 / rated_head_bar
        report.step("h150", "الضغط عند 150% من التصرف", "H(1.5 Q_rated) >= 0.65 H_rated",
                    ratio, "-", "NFPA20.pump", substitution=f"{h150:.2f} / {rated_head_bar:.2f} bar")
        if ratio < 0.65 - 1e-9:
            report.finding("PUMP_ENVELOPE_150", "error",
                           f"head at 150 % flow is {ratio*100:.0f} % of rated, below the 65 % NFPA 20 limit",
                           "NFPA20.pump")
    if h0 is None:
        report.finding("PUMP_CHURN_UNKNOWN", "review",
                       "the curve has no zero-flow point: the churn pressure (<= 140 % of rated head) cannot be checked",
                       "NFPA20.pump")
        h0 = rated_head_bar
    else:
        churn = h0 / rated_head_bar
        report.step("churn", "ضغط الغلق", "H(0) <= 1.40 H_rated", churn, "-", "NFPA20.pump")
        if churn > 1.40 + 1e-9:
            report.finding("PUMP_CHURN_HIGH", "error",
                           f"shut-off pressure is {churn*100:.0f} % of rated, above the 140 % limit",
                           "NFPA20.pump")
    available = head_at(demand_flow_lpm)
    if available is None:
        report.finding("PUMP_DEMAND_OFF_CURVE", "error",
                       f"the system demand {demand_flow_lpm:.0f} L/min lies outside the pump curve",
                       "NFPA20.pump")
    else:
        margin = available - demand_pressure_bar
        report.step("demand_margin", "هامش الضغط عند نقطة الطلب", "H_pump(Q_demand) - P_demand",
                    margin, "bar", "NFPA20.pump",
                    substitution=f"{available:.2f} - {demand_pressure_bar:.2f}")
        if margin < 0:
            report.finding("PUMP_DEMAND_UNMET", "error",
                           f"the pump delivers {available:.2f} bar at {demand_flow_lpm:.0f} L/min but the system needs "
                           f"{demand_pressure_bar:.2f} bar", "NFPA20.pump")
        elif margin < 3.0:
            report.finding("PUMP_MARGIN_SMALL", "review",
                           f"only {margin:.1f} bar of margin at the demand point", "NFPA20.pump")
    status = "failed" if report.errors else ("review_required" if report.findings else "checks_passed")
    report.status = status
    return PumpCheckResult(report, h150, h0, status)


def pump_shaft_power_kw(flow_lpm: float, head_bar: float, efficiency: float = 0.65) -> float:
    """P = rho g Q H / eta with Q in m3/s and H in metres of water."""
    if flow_lpm < 0 or head_bar < 0:
        raise ValueError("flow and head must be non-negative")
    if not 0.0 < efficiency <= 1.0:
        raise ValueError("efficiency must lie in (0, 1]")
    q = flow_lpm / 60000.0
    head_m = head_bar / BAR_PER_M_WATER
    return 1000.0 * 9.81 * q * head_m / efficiency / 1000.0
