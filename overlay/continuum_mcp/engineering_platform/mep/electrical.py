"""Electrical: panel schedule, demand, cable sizing, voltage drop and breakers.

What is calculated, and from what
---------------------------------
* Load schedule and demand: connected load per circuit, a demand factor (given,
  or the NEC Table 220.42 lighting schedule), and the resulting demand current
  for a single-phase or three-phase circuit.
* Cable selection: IEC 60364-5-52 tabulated capacity for copper/PVC/method C,
  corrected for ambient temperature (Table B.52.14) and grouping (Table B.52.17),
  against the design current, then checked for voltage drop with the Annex G
  formula and for the device/conductor coordination of IEC 60364-4-43.
* Voltage drop: u = b (rho1 L/S cos(phi) + lambda L sin(phi)) I_B with
  b = 1 for three-phase and 2 for single-phase, rho1 = 0.0225 ohm.mm2/m for
  copper, lambda = 0.08 mOhm/m.
* Short circuit: transformer secondary current from its kVA and uk%, and the
  thermal withstand of the chosen cable (k^2 S^2 >= I^2 t).

Not implemented, by name: protective-device discrimination (time-current
coordination between cascaded devices), earth-fault loop impedance and
disconnection-time checks, motor starting, harmonic analysis, UPS and generator
sizing, lighting design (lux levels), and earthing system design.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite, sqrt
from typing import Iterable, Mapping, Sequence

from ..structural.report import CalculationReport
from . import references as _references  # noqa: F401  registers this discipline's clause list

# IEC 60364-5-52 Table B.52.4: copper, PVC 70 C, 3 loaded conductors, method C, 30 C.
AMPACITY_TABLE: dict[float, float] = {
    1.5: 17.5, 2.5: 24.0, 4.0: 32.0, 6.0: 41.0, 10.0: 57.0, 16.0: 76.0,
    25.0: 96.0, 35.0: 119.0, 50.0: 144.0, 70.0: 184.0, 95.0: 223.0,
    120.0: 259.0, 150.0: 299.0, 185.0: 341.0, 240.0: 403.0, 300.0: 464.0,
}

# IEC 60364-5-52 Table B.52.14 (PVC in air, 30 C reference).
AMBIENT_FACTORS: tuple[tuple[float, float], ...] = (
    (10.0, 1.22), (15.0, 1.17), (20.0, 1.12), (25.0, 1.06), (30.0, 1.00),
    (35.0, 0.94), (40.0, 0.87), (45.0, 0.79), (50.0, 0.71), (55.0, 0.61), (60.0, 0.50),
)

# IEC 60364-5-52 Table B.52.17 (bunched in air, item 1).
GROUPING_FACTORS: tuple[tuple[int, float], ...] = (
    (1, 1.00), (2, 0.80), (3, 0.70), (4, 0.65), (5, 0.60), (6, 0.57), (7, 0.54),
    (8, 0.52), (9, 0.50), (12, 0.45), (16, 0.41), (20, 0.38),
)

MCB_RATINGS = (6.0, 10.0, 16.0, 20.0, 25.0, 32.0, 40.0, 50.0, 63.0, 80.0, 100.0,
               125.0, 160.0, 200.0, 250.0, 320.0, 400.0, 500.0, 630.0)

CU_RESISTIVITY_OHM_MM2_M = 0.0225      # IEC 60364-5-52 Annex G, at operating temperature
REACTANCE_OHM_PER_M = 0.00008          # Annex G default 0.08 mOhm/m


def _interpolate(table: Sequence[tuple[float, float]], x: float) -> float:
    if x <= table[0][0]:
        return table[0][1]
    if x >= table[-1][0]:
        return table[-1][1]
    for (x1, y1), (x2, y2) in zip(table, table[1:]):
        if x1 <= x <= x2:
            return y1 + (y2 - y1) * (x - x1) / (x2 - x1)
    raise AssertionError("unreachable")


def ambient_factor(ambient_c: float) -> float:
    if not isfinite(ambient_c):
        raise ValueError("ambient temperature must be finite")
    return _interpolate(AMBIENT_FACTORS, ambient_c)


def grouping_factor(circuits: int) -> float:
    if circuits < 1:
        raise ValueError("the number of circuits must be at least one")
    return _interpolate([(float(a), b) for a, b in GROUPING_FACTORS], float(circuits))


def cable_ampacity(size_mm2: float, *, ambient_c: float = 30.0, circuits: int = 1) -> float:
    """Corrected capacity Iz = It Ca Cg (IEC 60364-5-52 §523)."""
    if size_mm2 not in AMPACITY_TABLE:
        raise ValueError(f"size {size_mm2} is not in the IEC table this engine carries: {sorted(AMPACITY_TABLE)}")
    return AMPACITY_TABLE[size_mm2] * ambient_factor(ambient_c) * grouping_factor(circuits)


def voltage_drop_volts(current_a: float, length_m: float, size_mm2: float, *,
                       three_phase: bool, cos_phi: float = 0.8,
                       voltage_v: float | None = None) -> float:
    """IEC 60364-5-52 Annex G: u = b (rho1 L/S cos(phi) + lambda L sin(phi)) I_B."""
    if current_a < 0 or length_m < 0 or size_mm2 <= 0:
        raise ValueError("current and length must be non-negative with a positive conductor size")
    if not 0.0 <= cos_phi <= 1.0:
        raise ValueError("cos(phi) must lie in [0, 1]")
    sin_phi = sqrt(max(0.0, 1.0 - cos_phi ** 2))
    b = 1.0 if three_phase else 2.0
    return b * (CU_RESISTIVITY_OHM_MM2_M * length_m / size_mm2 * cos_phi +
                REACTANCE_OHM_PER_M * length_m * sin_phi) * current_a


def lighting_demand_factor(connected_va: float) -> float:
    """NEC Table 220.42: first 3 kVA 100 %, next 3-120 kVA 35 %, remainder 25 %."""
    if connected_va < 0:
        raise ValueError("connected load cannot be negative")
    if connected_va <= 3000.0:
        return 1.0
    if connected_va <= 120000.0:
        demand = 3000.0 + 0.35 * (connected_va - 3000.0)
    else:
        demand = 3000.0 + 0.35 * 117000.0 + 0.25 * (connected_va - 120000.0)
    return demand / connected_va


@dataclass(frozen=True)
class Circuit:
    id: str
    description: str
    connected_va: float
    phase: str = "1"                  # "1" single-phase, "3" three-phase
    demand_factor: float | None = None
    power_factor: float = 0.9
    voltage_v: float | None = None

    def __post_init__(self) -> None:
        if self.connected_va < 0:
            raise ValueError(f"circuit {self.id}: connected load cannot be negative")
        if self.phase not in {"1", "3"}:
            raise ValueError(f"circuit {self.id}: phase must be '1' or '3'")
        if not 0.0 < self.power_factor <= 1.0:
            raise ValueError(f"circuit {self.id}: power factor must lie in (0, 1]")
        if self.demand_factor is not None and not 0.0 <= self.demand_factor <= 1.0:
            raise ValueError(f"circuit {self.id}: demand factor must lie in [0, 1]")


@dataclass
class PanelResult:
    report: CalculationReport
    demand_va: dict[str, float]
    current_a: dict[str, float]
    total_connected_va: float
    total_demand_va: float
    total_current_a: float
    phase_balance_a: dict[str, float]
    status: str


def panel_schedule(circuits: Sequence[Circuit], *, voltage_3ph: float = 400.0,
                   voltage_1ph: float = 230.0, panel_name: str = "main") -> PanelResult:
    """Load schedule: demand load and design current per circuit, plus phase balance."""
    if not circuits:
        raise ValueError("a panel needs at least one circuit")
    if voltage_3ph <= 0 or voltage_1ph <= 0:
        raise ValueError("voltages must be positive")
    report = CalculationReport("جدول أحمال اللوحة", f"Panel schedule: {panel_name}", "electrical",
                               ("IEC 60364-5-52:2009", "NEC 2020 Table 220.42"),
                               scope_note="demand load and design current; not a protective-device coordination study")
    demand: dict[str, float] = {}
    current: dict[str, float] = {}
    phases = {"L1": 0.0, "L2": 0.0, "L3": 0.0}
    for index, circuit in enumerate(circuits):
        factor = circuit.demand_factor
        if factor is None:
            factor = lighting_demand_factor(circuit.connected_va) if "light" in circuit.description.lower() else 1.0
        va = circuit.connected_va * factor
        demand[circuit.id] = va
        voltage = circuit.voltage_v or (voltage_3ph if circuit.phase == "3" else voltage_1ph)
        if circuit.phase == "3":
            amps = va / (sqrt(3.0) * voltage * circuit.power_factor)
            per_phase = amps
            for key in phases:
                phases[key] += per_phase
        else:
            amps = va / (voltage * circuit.power_factor)
            phases[list(phases)[index % 3]] += amps
        current[circuit.id] = amps
        report.step(f"circuit_{circuit.id}", f"دائرة {circuit.id}: {circuit.description}",
                    "I = VA/(sqrt3 V pf) three-phase ; I = VA/(V pf) single-phase",
                    amps, "A", "IEC60364.design_current",
                    substitution=f"{circuit.connected_va:g} VA x {factor:.2f} = {va:.0f} VA at {voltage:g} V")
        if amps <= 0:
            report.finding("CIRCUIT_ZERO_LOAD", "info", f"{circuit.id} carries no load")
    total_connected = sum(c.connected_va for c in circuits)
    total_demand = sum(demand.values())
    total_current = sum(current.values())
    report.step("total_connected", "الحمل الكلي الموصّل", "sum of connected VA", total_connected, "VA",
                "IEC60364.design_current")
    report.step("total_demand", "الحمل الكلي بعد معامل الطلب", "sum of demand VA", total_demand, "VA",
                "IEC60364.design_current")
    report.step("total_current", "التيار الكلي", "sum of the circuit currents", total_current, "A",
                "IEC60364.design_current")
    for key, value in phases.items():
        report.step(f"phase_{key}", f"تحميل الطور {key}", "sum of the single-phase currents on this phase",
                    value, "A", "IEC60364.design_current")
    values = [v for v in phases.values() if v > 0]
    if values:
        imbalance = (max(values) - min(values)) / max(values) * 100.0
        report.step("imbalance", "عدم اتزان الأطوار", "(max - min)/max x 100",
                    imbalance, "%", "IEC60364.design_current")
        if imbalance > 15.0:
            report.finding("PHASE_IMBALANCE", "review",
                           f"phase imbalance {imbalance:.0f} % exceeds 15 %: redistribute the single-phase circuits")
    report.metrics.update({"total_connected_va": total_connected, "total_demand_va": total_demand,
                           "total_current_a": total_current, "phase_balance_a": phases})
    status = "failed" if report.errors else ("review_required" if report.findings else "checks_passed")
    report.status = status
    return PanelResult(report, demand, current, total_connected, total_demand, total_current, phases, status)


@dataclass(frozen=True)
class CableSelection:
    size_mm2: float
    ampacity_a: float
    voltage_drop_v: float
    voltage_drop_percent: float
    breaker_a: float


@dataclass
class CableResult:
    report: CalculationReport
    selection: CableSelection
    status: str


def select_cable(design_current_a: float, length_m: float, *, three_phase: bool = True,
                 voltage_v: float = 400.0, ambient_c: float = 30.0, circuits: int = 1,
                 max_voltage_drop_percent: float = 5.0, cos_phi: float = 0.8,
                 sizes: Sequence[float] | None = None) -> CableResult:
    """Smallest standard copper cable that passes ampacity, voltage drop and device coordination."""
    if design_current_a <= 0:
        raise ValueError("the design current must be positive")
    if length_m <= 0:
        raise ValueError("the cable length must be positive")
    if not 0.0 < max_voltage_drop_percent <= 15.0:
        raise ValueError("the voltage drop limit must lie in (0, 15] %")
    candidates = sorted(sizes or AMPACITY_TABLE)
    report = CalculationReport("اختيار الكابل", "Cable selection", "electrical", ("IEC 60364-5-52:2009",),
                               scope_note="copper PVC, method C; ampacity, voltage drop and Ib <= In <= Iz")
    report.step("design_current", "تيار التصميم", "I_B", design_current_a, "A", "IEC60364.design_current")
    ca = ambient_factor(ambient_c)
    cg = grouping_factor(circuits)
    report.step("corrections", "معاملات التصحيح", "I_z = I_t Ca Cg",
                f"Ca = {ca:.3f}, Cg = {cg:.3f}", "", "IEC60364.ambient")
    chosen: CableSelection | None = None
    for size in candidates:
        iz = cable_ampacity(size, ambient_c=ambient_c, circuits=circuits)
        drop = voltage_drop_volts(design_current_a, length_m, size, three_phase=three_phase, cos_phi=cos_phi)
        percent = drop / voltage_v * 100.0
        if iz < design_current_a or percent > max_voltage_drop_percent:
            continue
        breaker = next((r for r in MCB_RATINGS if r >= design_current_a and r <= iz), None)
        if breaker is None:
            continue
        chosen = CableSelection(size, iz, drop, percent, breaker)
        report.step("ampacity", "سعة الكابل بعد التصحيح", "I_z >= I_B",
                    iz, "A", "IEC60364.ampacity", substitution=f"{size:g} mm2 -> {AMPACITY_TABLE[size]:g} A x {ca:.3f} x {cg:.3f}")
        report.step("voltage_drop", "الهبوط في الجهد", "u = b(rho1 L/S cos + lambda L sin) I_B",
                    percent, "%", "IEC60364.voltage_drop",
                    substitution=f"u = {drop:.2f} V of {voltage_v:g} V, limit {max_voltage_drop_percent:g} %")
        report.step("breaker", "القاطع", "I_B <= I_n <= I_z, I_2 <= 1.45 I_z",
                    breaker, "A", "IEC60364.protection")
        if breaker > 1.45 * iz:
            report.finding("BREAKER_ABOVE_CABLE", "error",
                           f"the device rating {breaker:g} A does not protect the cable (1.45 Iz = {1.45*iz:.0f} A)",
                           "IEC60364.protection")
        break
    if chosen is None:
        report.finding("NO_CABLE_SIZE", "error",
                       f"no standard size up to {max(candidates):g} mm2 satisfies {design_current_a:.0f} A with "
                       f"{max_voltage_drop_percent:g} % drop over {length_m:g} m: split the circuit or raise the limit")
        # report the largest size's numbers so the user can see how far off it is
        size = max(candidates)
        iz = cable_ampacity(size, ambient_c=ambient_c, circuits=circuits)
        drop = voltage_drop_volts(design_current_a, length_m, size, three_phase=three_phase, cos_phi=cos_phi)
        chosen = CableSelection(size, iz, drop, drop / voltage_v * 100.0, float("nan"))
        report.status = "failed"
        return CableResult(report, chosen, "failed")
    report.metrics.update({"size_mm2": chosen.size_mm2, "ampacity_a": chosen.ampacity_a,
                           "voltage_drop_percent": chosen.voltage_drop_percent,
                           "breaker_a": chosen.breaker_a})
    status = "failed" if report.errors else ("review_required" if report.findings else "checks_passed")
    report.status = status
    return CableResult(report, chosen, status)


def short_circuit_current_a(transformer_kva: float, uk_percent: float, voltage_v: float) -> float:
    """Secondary short-circuit current of a transformer, ignoring the supply impedance."""
    if transformer_kva <= 0 or not 0.0 < uk_percent < 100.0 or voltage_v <= 0:
        raise ValueError("transformer kVA and voltage must be positive and uk% must lie in (0, 100)")
    return transformer_kva * 1000.0 / (sqrt(3.0) * voltage_v * uk_percent / 100.0)


@dataclass
class ThermalWithstandResult:
    report: CalculationReport
    k_factor: float
    permitted_i2t_a2s: float
    fault_i2t_a2s: float
    status: str


def thermal_withstand(size_mm2: float, fault_current_a: float, clearing_time_s: float,
                      *, insulation: str = "pvc") -> ThermalWithstandResult:
    """k^2 S^2 >= I^2 t (IEC 60364-4-43 §434.5.2)."""
    if size_mm2 <= 0 or fault_current_a <= 0 or clearing_time_s <= 0:
        raise ValueError("size, fault current and clearing time must be positive")
    k = {"pvc": 115.0, "xlpe": 143.0}.get(insulation.lower())
    if k is None:
        raise ValueError("insulation must be 'pvc' or 'xlpe'")
    report = CalculationReport("تحمل الكابل للقصر", "Cable short-circuit withstand", "electrical",
                               ("IEC 60364-4-43:2008",), scope_note="adiabatic thermal check")
    permitted = (k * size_mm2) ** 2
    actual = fault_current_a ** 2 * clearing_time_s
    report.step("k", "معامل المادة والعزل", "k = 115 (PVC copper) / 143 (XLPE copper)", k, "-",
                "IEC60364.thermal")
    report.step("permitted", "الطاقة المسموحة", "k^2 S^2", permitted / 1e6, "MA2.s", "IEC60364.thermal")
    report.step("actual", "الطاقة الفعلية", "I^2 t", actual / 1e6, "MA2.s", "IEC60364.thermal")
    if actual > permitted:
        report.finding("THERMAL_WITHSTAND", "error",
                       f"I^2 t = {actual/1e6:.1f} MA2.s exceeds the cable's {permitted/1e6:.1f} MA2.s: "
                       "increase the size or reduce the clearing time", "IEC60364.thermal")
    status = "failed" if report.errors else "checks_passed"
    report.status = status
    return ThermalWithstandResult(report, k, permitted, actual, status)
