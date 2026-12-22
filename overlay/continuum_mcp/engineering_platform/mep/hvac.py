"""HVAC: cooling load and duct design.

Cooling load
------------
The load is assembled from its physical components, each with the ASHRAE
relation it comes from: envelope conduction (U A dT), solar aperture gain
(SHGC x irradiance x area x shading), people (sensible + latent per person),
lighting and equipment (with a cooling-load factor), and outdoor-air /
infiltration (1.23 Q dT and 3010 Q dW). The room total, the sensible heat
ratio and the supply airflow follow from those, and every one of them is
printed as a calculation step.

Design values that belong to the project (U-values, SHGC, occupancy, irradiance
for the site and month, outdoor design condition) are inputs. None of them is
invented here: the engine will not quietly assume a wall U-value.

Duct design
-----------
Darcy-Weisbach with the Colebrook friction factor solved by iteration, the
Huebscher equivalent diameter for rectangular ducts, the equal-friction and
maximum-velocity sizing methods, fitting losses from K factors, and a
proportional balancing pass that reports the damper pressure each branch needs
to reach its design flow.

Not implemented, by name: duct heat gain and leakage class, acoustic analysis
(NC/RC), VAV box selection, fan curve selection (a fan total pressure is
computed, not a fan chosen), chilled-water piping and pump selection.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite, log10, pi, sqrt
from typing import Iterable, Mapping, Sequence

from ..structural.report import CalcStep, CalculationReport
from .psychrometrics import (AirState, airflow_for_sensible_load_lps,
                             latent_heat_w, sensible_heat_w)

AIR_DENSITY_KG_M3 = 1.2
AIR_VISCOSITY_PA_S = 1.81e-5
GALVANISED_ROUGHNESS_M = 9.0e-5
STANDARD_ROUND_MM = (100, 125, 150, 160, 180, 200, 224, 250, 280, 300, 315, 355,
                     400, 450, 500, 560, 630, 710, 800, 900, 1000, 1120, 1250, 1400, 1600)


# ------------------------------------------------------------ cooling load --

@dataclass(frozen=True)
class ConductionGain:
    id: str
    area_m2: float
    u_value_w_m2k: float
    delta_t_k: float

    def __post_init__(self) -> None:
        for name in ("area_m2", "u_value_w_m2k"):
            value = getattr(self, name)
            if not isfinite(value) or value < 0:
                raise ValueError(f"{self.id}: {name} must be finite and non-negative")

    @property
    def watts(self) -> float:
        return self.area_m2 * self.u_value_w_m2k * self.delta_t_k


@dataclass(frozen=True)
class SolarGain:
    id: str
    area_m2: float
    shgc: float
    irradiance_w_m2: float
    shading_factor: float = 1.0

    def __post_init__(self) -> None:
        if not 0.0 <= self.shgc <= 1.0:
            raise ValueError(f"{self.id}: SHGC must lie in [0, 1]")
        if not 0.0 <= self.shading_factor <= 1.0:
            raise ValueError(f"{self.id}: shading factor must lie in [0, 1]")
        if self.area_m2 < 0 or self.irradiance_w_m2 < 0:
            raise ValueError(f"{self.id}: area and irradiance must be non-negative")

    @property
    def watts(self) -> float:
        return self.area_m2 * self.shgc * self.irradiance_w_m2 * self.shading_factor


@dataclass(frozen=True)
class PeopleGain:
    count: int
    sensible_w_each: float
    latent_w_each: float
    id: str = "people"

    def __post_init__(self) -> None:
        if self.count < 0:
            raise ValueError("occupant count cannot be negative")
        if self.sensible_w_each < 0 or self.latent_w_each < 0:
            raise ValueError("per-person gains must be non-negative")

    @property
    def sensible_w(self) -> float:
        return self.count * self.sensible_w_each

    @property
    def latent_w(self) -> float:
        return self.count * self.latent_w_each


@dataclass(frozen=True)
class PowerGain:
    """Lighting or equipment: connected power and the fraction that becomes room load."""

    id: str
    power_w: float
    cooling_load_factor: float = 1.0
    radiant_fraction: float = 0.0

    def __post_init__(self) -> None:
        if self.power_w < 0:
            raise ValueError(f"{self.id}: power must be non-negative")
        if not 0.0 <= self.cooling_load_factor <= 1.0:
            raise ValueError(f"{self.id}: cooling load factor must lie in [0, 1]")
        if not 0.0 <= self.radiant_fraction <= 1.0:
            raise ValueError(f"{self.id}: radiant fraction must lie in [0, 1]")

    @property
    def watts(self) -> float:
        return self.power_w * self.cooling_load_factor


@dataclass(frozen=True)
class AirflowGain:
    """Outdoor air or infiltration, from the flow and the two air states."""

    id: str
    airflow_lps: float
    outdoor: AirState
    indoor: AirState

    def __post_init__(self) -> None:
        if self.airflow_lps < 0:
            raise ValueError(f"{self.id}: airflow must be non-negative")

    @property
    def sensible_w(self) -> float:
        return sensible_heat_w(self.airflow_lps, self.outdoor.dry_bulb_c - self.indoor.dry_bulb_c)

    @property
    def latent_w(self) -> float:
        return latent_heat_w(self.airflow_lps, self.outdoor.humidity_ratio - self.indoor.humidity_ratio)


@dataclass
class CoolingLoadResult:
    report: CalculationReport
    sensible_w: float
    latent_w: float
    total_w: float
    shr: float
    supply_airflow_lps: float
    components: dict[str, dict[str, float]]

    @property
    def total_kw(self) -> float:
        return self.total_w / 1000.0


def cooling_load(indoor: AirState, *, conduction: Sequence[ConductionGain] = (),
                 solar: Sequence[SolarGain] = (), people: Sequence[PeopleGain] = (),
                 lighting: Sequence[PowerGain] = (), equipment: Sequence[PowerGain] = (),
                 outdoor_air: Sequence[AirflowGain] = (), supply_delta_t_k: float = 8.0,
                 diversity: float = 1.0, title_ar: str = "حساب أحمال التبريد",
                 title_en: str = "Cooling load calculation") -> CoolingLoadResult:
    """Assemble the room cooling load and the supply airflow it needs."""
    if supply_delta_t_k <= 0:
        raise ValueError("the supply air temperature difference must be positive")
    if not 0.0 < diversity <= 1.0:
        raise ValueError("diversity must lie in (0, 1]")
    report = CalculationReport(title_ar, title_en, "mechanical", ("ASHRAE Fundamentals 2021",),
                               scope_note="room cooling load, steady design condition; not a duct or equipment selection")
    components: dict[str, dict[str, float]] = {}
    sensible = latent = 0.0

    for item in conduction:
        sensible += item.watts
        components[item.id] = {"sensible_w": item.watts, "latent_w": 0.0}
        report.step(f"conduction_{item.id}", f"توصيل حراري - {item.id}",
                    "q = U A dT", item.watts, "W", "ASHRAE.cooling_load",
                    substitution=f"{item.u_value_w_m2k:g} x {item.area_m2:g} x {item.delta_t_k:g}")
    for item in solar:
        sensible += item.watts
        components[item.id] = {"sensible_w": item.watts, "latent_w": 0.0}
        report.step(f"solar_{item.id}", f"كسب شمسي - {item.id}",
                    "q = A x SHGC x irradiance x shading", item.watts, "W", "ASHRAE.cooling_load",
                    substitution=f"{item.area_m2:g} x {item.shgc:g} x {item.irradiance_w_m2:g} x {item.shading_factor:g}")
    for item in people:
        sensible += item.sensible_w
        latent += item.latent_w
        components[item.id] = {"sensible_w": item.sensible_w, "latent_w": item.latent_w}
        report.step(f"people_{item.id}", f"كسب الأشخاص - {item.id}",
                    "q_s = n q_s,person ; q_l = n q_l,person", f"{item.sensible_w:g} / {item.latent_w:g}",
                    "W", "ASHRAE.cooling_load",
                    substitution=f"{item.count} x ({item.sensible_w_each:g} / {item.latent_w_each:g})")
    for item in lighting:
        sensible += item.watts
        components[item.id] = {"sensible_w": item.watts, "latent_w": 0.0}
        report.step(f"lighting_{item.id}", f"كسب الإضاءة - {item.id}",
                    "q = P x CLF", item.watts, "W", "ASHRAE.cooling_load",
                    substitution=f"{item.power_w:g} x {item.cooling_load_factor:g}")
    for item in equipment:
        sensible += item.watts
        components[item.id] = {"sensible_w": item.watts, "latent_w": 0.0}
        report.step(f"equipment_{item.id}", f"كسب الأجهزة - {item.id}",
                    "q = P x CLF", item.watts, "W", "ASHRAE.cooling_load",
                    substitution=f"{item.power_w:g} x {item.cooling_load_factor:g}")
    for item in outdoor_air:
        sensible += item.sensible_w
        latent += item.latent_w
        components[item.id] = {"sensible_w": item.sensible_w, "latent_w": item.latent_w}
        report.step(f"air_{item.id}", f"هواء خارجي/تسرب - {item.id}",
                    "q_s = 1.23 Q dT ; q_l = 3010 Q dW",
                    f"{item.sensible_w:g} / {item.latent_w:g}", "W", "ASHRAE.sensible_latent",
                    substitution=f"Q = {item.airflow_lps:g} L/s, dT = {item.outdoor.dry_bulb_c - item.indoor.dry_bulb_c:g} K, "
                                 f"dW = {item.outdoor.humidity_ratio - item.indoor.humidity_ratio:.5f} kg/kg")

    sensible *= diversity
    latent *= diversity
    total = sensible + latent
    if total <= 0:
        raise ValueError("the assembled cooling load is zero: check the inputs")
    shr = sensible / total
    report.step("room_sensible", "الحمل الحساس للغرفة", "sum of the sensible components x diversity",
                sensible, "W", "ASHRAE.cooling_load")
    report.step("room_latent", "الحمل الكامن للغرفة", "sum of the latent components x diversity",
                latent, "W", "ASHRAE.cooling_load")
    report.step("room_total", "الحمل الكلي", "q_total = q_sensible + q_latent", total, "W", "ASHRAE.cooling_load")
    report.step("shr", "نسبة الحمل الحساس", "SHR = q_sensible / q_total", shr, "-", "ASHRAE.cooling_load")
    airflow = airflow_for_sensible_load_lps(sensible, supply_delta_t_k)
    report.step("supply_airflow", "تصرف الهواء المطلوب", "Q = q_sensible / (1.23 dT)",
                airflow, "L/s", "ASHRAE.sensible_latent",
                substitution=f"{sensible:.0f} / (1.23 x {supply_delta_t_k:g})")
    if shr > 1.0:
        report.finding("SHR_INVALID", "error", "sensible load exceeds the total load: the air states are inconsistent")
    if airflow <= 0:
        report.finding("AIRFLOW_ZERO", "error", "the supply airflow came out non-positive")
    report.metrics.update({"sensible_w": sensible, "latent_w": latent, "total_w": total,
                           "total_kw": total / 1000.0, "shr": shr, "supply_airflow_lps": airflow})
    report.status = "failed" if report.errors else "checks_passed"
    return CoolingLoadResult(report, sensible, latent, total, shr, airflow, components)


# -------------------------------------------------------------- duct design --

def friction_factor(reynolds: float, relative_roughness: float,
                    *, tolerance: float = 1e-10, max_iterations: int = 60) -> float:
    """Colebrook friction factor by fixed-point iteration (Swamee-Jain start)."""
    if reynolds <= 0:
        raise ValueError("Reynolds number must be positive")
    if relative_roughness < 0:
        raise ValueError("relative roughness cannot be negative")
    if reynolds < 2300.0:
        return 64.0 / reynolds
    f = 0.25 / (log10(relative_roughness / 3.7 + 5.74 / reynolds ** 0.9)) ** 2
    for _ in range(max_iterations):
        rhs = -2.0 * log10(relative_roughness / 3.7 + 2.51 / (reynolds * sqrt(f)))
        new = 1.0 / rhs ** 2
        if abs(new - f) <= tolerance * max(f, 1e-12):
            return new
        f = new
    return f


def duct_velocity(flow_m3s: float, diameter_m: float) -> float:
    if diameter_m <= 0:
        raise ValueError("diameter must be positive")
    return flow_m3s / (pi * diameter_m ** 2 / 4.0)


def friction_pa_per_m(flow_m3s: float, diameter_m: float, *,
                      roughness_m: float = GALVANISED_ROUGHNESS_M,
                      density: float = AIR_DENSITY_KG_M3,
                      viscosity: float = AIR_VISCOSITY_PA_S) -> float:
    """Darcy-Weisbach: dp/L = f (1/D) (rho V^2/2)."""
    if flow_m3s < 0:
        raise ValueError("flow cannot be negative")
    if flow_m3s == 0.0:
        return 0.0
    velocity = duct_velocity(flow_m3s, diameter_m)
    reynolds = density * velocity * diameter_m / viscosity
    f = friction_factor(reynolds, roughness_m / diameter_m)
    return f / diameter_m * density * velocity ** 2 / 2.0


def equivalent_diameter_m(width_m: float, height_m: float) -> float:
    """Huebscher: D_eq = 1.30 (a b)^0.625/(a + b)^0.25."""
    if width_m <= 0 or height_m <= 0:
        raise ValueError("rectangular duct sides must be positive")
    return 1.30 * (width_m * height_m) ** 0.625 / (width_m + height_m) ** 0.25


def rectangular_from_diameter(diameter_m: float, aspect_ratio: float = 2.0) -> tuple[float, float]:
    """Sides of a rectangle with the given aspect ratio and equivalent diameter."""
    if diameter_m <= 0 or aspect_ratio < 1.0:
        raise ValueError("diameter must be positive and aspect ratio at least 1")
    # solve 1.30 (a b)^0.625/(a+b)^0.25 = D with b = a/aspect, by bisection on a
    low, high = diameter_m * 0.3, diameter_m * 4.0
    target = diameter_m
    for _ in range(200):
        a = 0.5 * (low + high)
        b = a / aspect_ratio
        if equivalent_diameter_m(a, b) < target:
            low = a
        else:
            high = a
    a = 0.5 * (low + high)
    return a, a / aspect_ratio


@dataclass(frozen=True)
class DuctSelection:
    flow_m3s: float
    diameter_mm: float
    velocity_ms: float
    friction_pa_per_m: float
    rectangular_mm: tuple[float, float]
    method: str


def size_round_duct(flow_m3s: float, *, max_velocity_ms: float = 6.0,
                    max_pa_per_m: float = 1.0,
                    sizes_mm: Sequence[int] = STANDARD_ROUND_MM,
                    aspect_ratio: float = 2.0) -> DuctSelection:
    """Smallest standard round size that satisfies both the velocity and friction limits."""
    if flow_m3s <= 0:
        raise ValueError("flow must be positive")
    if max_velocity_ms <= 0 or max_pa_per_m <= 0:
        raise ValueError("velocity and friction limits must be positive")
    for size in sizes_mm:
        d = size / 1000.0
        if duct_velocity(flow_m3s, d) <= max_velocity_ms and friction_pa_per_m(flow_m3s, d) <= max_pa_per_m:
            rect = rectangular_from_diameter(d, aspect_ratio)
            return DuctSelection(flow_m3s, float(size), duct_velocity(flow_m3s, d),
                                 friction_pa_per_m(flow_m3s, d),
                                 (round(rect[0] * 1000.0), round(rect[1] * 1000.0)),
                                 "equal friction + velocity limit")
    raise ValueError("no standard size satisfies the limits: raise the limit or split the run")


@dataclass(frozen=True)
class DuctSection:
    id: str
    flow_lps: float
    length_m: float
    fitting_k: float = 0.0
    diameter_mm: float | None = None
    max_velocity_ms: float = 6.0
    max_pa_per_m: float = 1.0

    def __post_init__(self) -> None:
        if self.flow_lps < 0 or self.length_m < 0:
            raise ValueError(f"section {self.id}: flow and length must be non-negative")
        if self.fitting_k < 0:
            raise ValueError(f"section {self.id}: fitting K cannot be negative")


@dataclass
class DuctSystemResult:
    report: CalculationReport
    sections: list[dict[str, float]]
    total_pressure_pa: float
    fan_power_kw: float


def size_duct_system(sections: Sequence[DuctSection], *, fan_efficiency: float = 0.65,
                     title_ar: str = "تصميم مجاري الهواء",
                     title_en: str = "Duct system sizing") -> DuctSystemResult:
    """Size each section and sum the total pressure; fan shaft power from Q x dp / efficiency."""
    if not sections:
        raise ValueError("at least one duct section is required")
    if not 0.0 < fan_efficiency <= 1.0:
        raise ValueError("fan efficiency must lie in (0, 1]")
    report = CalculationReport(title_ar, title_en, "mechanical", ("ASHRAE Fundamentals 2021",),
                               scope_note="low-velocity duct sizing; no acoustic or leakage analysis")
    rows: list[dict[str, float]] = []
    total = 0.0
    for section in sections:
        flow = section.flow_lps / 1000.0
        if section.diameter_mm is not None:
            d = section.diameter_mm / 1000.0
            velocity = duct_velocity(flow, d)
            f_pa_m = friction_pa_per_m(flow, d)
            selection = DuctSelection(flow, section.diameter_mm, velocity, f_pa_m,
                                      (0.0, 0.0), "user supplied size")
        else:
            selection = size_round_duct(flow, max_velocity_ms=section.max_velocity_ms,
                                        max_pa_per_m=section.max_pa_per_m)
            velocity, f_pa_m = selection.velocity_ms, selection.friction_pa_per_m
        friction = f_pa_m * section.length_m
        dynamic = 0.5 * AIR_DENSITY_KG_M3 * velocity ** 2
        fittings = section.fitting_k * dynamic
        subtotal = friction + fittings
        total += subtotal
        rows.append({"id": section.id, "flow_lps": section.flow_lps, "diameter_mm": selection.diameter_mm,
                     "velocity_ms": velocity, "pa_per_m": f_pa_m, "friction_pa": friction,
                     "fittings_pa": fittings, "subtotal_pa": subtotal})
        report.step(f"duct_{section.id}", f"قطاع {section.id}",
                    "size by equal friction + velocity ; dp = f(L/D)(rho V^2/2) + K(rho V^2/2)",
                    subtotal, "Pa", "ASHRAE.duct_friction",
                    substitution=f"Q={section.flow_lps:g} L/s -> D={selection.diameter_mm:g} mm, "
                                 f"V={velocity:.2f} m/s, {f_pa_m:.2f} Pa/m x {section.length_m:g} m, K={section.fitting_k:g}")
        if velocity > section.max_velocity_ms + 1e-9:
            report.finding("DUCT_VELOCITY_HIGH", "review",
                           f"{section.id}: velocity {velocity:.2f} m/s exceeds the {section.max_velocity_ms:g} m/s limit",
                           "ASHRAE.duct_sizing")
    report.step("total_pressure", "الضغط الكلي المطلوب", "dp_total = sum of section losses", total, "Pa",
                "ASHRAE.duct_friction")
    power = total * (sum(s.flow_lps for s in sections) / 1000.0) / fan_efficiency / 1000.0
    report.step("fan_power", "قدرة المروحة على العمود", "P = Q dp / eta",
                power, "kW", "ASHRAE.duct_friction",
                substitution=f"Q = {sum(s.flow_lps for s in sections):g} L/s, eta = {fan_efficiency:g}")
    report.metrics.update({"total_pressure_pa": total, "fan_power_kw": power})
    report.status = "review_required" if report.findings else "checks_passed"
    return DuctSystemResult(report, rows, total, power)


@dataclass
class BalanceResult:
    report: CalculationReport
    path_pressures_pa: dict[str, float]
    damper_pa: dict[str, float]


def balance_paths(paths: Mapping[str, Sequence[DuctSection]], *,
                  tolerance_pa: float = 5.0,
                  title_ar: str = "توازن الشبكة", title_en: str = "Duct network balancing") -> BalanceResult:
    """Pressure required by each path; the difference is the damper pressure it needs."""
    if len(paths) < 2:
        raise ValueError("balancing needs at least two paths")
    report = CalculationReport(title_ar, title_en, "mechanical", ("ASHRAE Fundamentals 2021",),
                               scope_note="proportional balancing of parallel paths by damper pressure")
    pressures: dict[str, float] = {}
    for name, sections in paths.items():
        total = 0.0
        for section in sections:
            flow = section.flow_lps / 1000.0
            if section.diameter_mm is None:
                selection = size_round_duct(flow, max_velocity_ms=section.max_velocity_ms,
                                            max_pa_per_m=section.max_pa_per_m)
                d = selection.diameter_mm / 1000.0
            else:
                d = section.diameter_mm / 1000.0
            velocity = duct_velocity(flow, d)
            total += friction_pa_per_m(flow, d) * section.length_m
            total += section.fitting_k * 0.5 * AIR_DENSITY_KG_M3 * velocity ** 2
        pressures[name] = total
        report.step(f"path_{name}", f"مسار {name}", "dp = sum of friction and fitting losses", total, "Pa",
                    "ASHRAE.duct_friction")
    index = max(pressures, key=pressures.get)
    reference = pressures[index]
    damper = {name: max(0.0, reference - value) for name, value in pressures.items()}
    report.step("index_path", "المسار الحاكم", "the path with the highest pressure drop sets the fan pressure",
                reference, "Pa", "ASHRAE.duct_sizing", substitution=f"index run: {index}")
    for name, value in damper.items():
        report.step(f"damper_{name}", f"خانق {name}", "dp_damper = dp_index - dp_path", value, "Pa",
                    "ASHRAE.duct_sizing")
        if value > 200.0:
            report.finding("BALANCE_DAMPER_LARGE", "review",
                           f"{name} needs {value:.0f} Pa of damper loss: resize the branch instead of throttling it")
    for name, value in pressures.items():
        if abs(value - reference) <= tolerance_pa and damper[name] > 0:
            report.finding("BALANCE_WITHIN_TOLERANCE", "info",
                           f"{name} is within {tolerance_pa:g} Pa of the index run")
    report.metrics.update({"path_pressures_pa": pressures, "damper_pa": damper})
    report.status = "review_required" if report.findings else "checks_passed"
    return BalanceResult(report, pressures, damper)
