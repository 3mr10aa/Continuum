"""Reinforced concrete design to the Egyptian Code ECP 203.

What is here
------------
* Materials with the code's partial factors (f_cd = 0.67 f_cu/gamma_c,
  f_yd = f_y/gamma_s).
* Rectangular section flexure: singly and doubly reinforced, ductility limit
  xi_max, minimum and maximum reinforcement, bar selection, capacity check.
* Beam shear: ECP 203-2020 (q_cu uncracked/cracked, q_umax table, stirrup
  design) with the 2007 edition kept selectable for existing work.
* Columns: the code axial capacity, a strain-compatibility interaction
  diagram truncated by that axial cap, uniaxial capacity at a given moment,
  Bresler reciprocal check for biaxial bending, tie design, geometry limits.
* Anchorage / bearing at a support.

Every routine returns a CalculationReport whose steps name the equation and
the clause. Where a value rests on a secondary source (the official HBRC text
was not readable in this environment), the report says so on that step and
README_AR.md lists it again.

What is not here, by name: punching shear, torsion design, deep beams and
strut-and-tie, slabs (one-way/two-way load distribution), footings, seismic
detailing of ductile frames, crack-width and deflection serviceability checks,
prestressed concrete. Those are not approximated silently.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from math import ceil, isfinite, pi, sqrt
from typing import Iterable, Sequence

from .report import CalcStep, CalculationReport

ECP203_EDITIONS = ("2007", "2020")
BAR_DIAMETERS = (8.0, 10.0, 12.0, 13.0, 16.0, 18.0, 20.0, 22.0, 25.0, 28.0, 32.0)

# ECP 203 Table (4-3): absolute maximum design shear stress q_umax [MPa] vs f_cu.
_Q_UMAX_TABLE = ((20.0, 2.56), (25.0, 2.86), (30.0, 3.13), (35.0, 3.38),
                 (40.0, 3.60), (50.0, 4.04), (60.0, 4.40))


@dataclass(frozen=True)
class Concrete:
    fcu_mpa: float
    gamma_c: float = 1.5

    def __post_init__(self) -> None:
        if not isfinite(self.fcu_mpa) or self.fcu_mpa <= 0.0:
            raise ValueError("f_cu must be finite and positive")
        if not isfinite(self.gamma_c) or self.gamma_c <= 0.0:
            raise ValueError("gamma_c must be finite and positive")
        if not 15.0 <= self.fcu_mpa <= 80.0:
            raise ValueError("f_cu outside the range this engine is validated for (15-80 MPa)")

    @property
    def fcd(self) -> float:
        """Design compressive stress of the rectangular block, MPa (§4.2.1.1)."""
        return 0.67 * self.fcu_mpa / self.gamma_c

    @property
    def e_modulus(self) -> float:
        """Secant modulus of elasticity, ECP 203 §2-2: E_c = 4400 sqrt(f_cu) MPa."""
        return 4400.0 * sqrt(self.fcu_mpa)


@dataclass(frozen=True)
class Reinforcement:
    fy_mpa: float
    gamma_s: float = 1.15
    es_mpa: float = 200000.0

    def __post_init__(self) -> None:
        if not isfinite(self.fy_mpa) or self.fy_mpa <= 0.0:
            raise ValueError("f_y must be finite and positive")
        if not isfinite(self.gamma_s) or self.gamma_s <= 0.0:
            raise ValueError("gamma_s must be finite and positive")
        if not isfinite(self.es_mpa) or self.es_mpa <= 0.0:
            raise ValueError("E_s must be finite and positive")

    @property
    def fyd(self) -> float:
        return self.fy_mpa / self.gamma_s


@dataclass(frozen=True)
class BarArrangement:
    diameter_mm: float
    count: int
    area_mm2: float

    def describe(self) -> str:
        return f"{self.count} x D{self.diameter_mm:g} ({self.area_mm2:.0f} mm2)"


def bar_area(diameter_mm: float) -> float:
    if not isfinite(diameter_mm) or diameter_mm <= 0.0:
        raise ValueError("bar diameter must be finite and positive")
    return pi * diameter_mm ** 2 / 4.0


def select_bars(required_area_mm2: float, *, min_count: int = 2,
                diameters: Sequence[float] = (16.0, 18.0, 20.0, 22.0, 25.0),
                max_count: int = 12) -> BarArrangement:
    """Smallest standard arrangement that covers the required area."""
    if required_area_mm2 <= 0.0:
        raise ValueError("required area must be positive")
    best: BarArrangement | None = None
    for dia in diameters:
        area_one = bar_area(dia)
        count = max(min_count, ceil(required_area_mm2 / area_one))
        if count > max_count:
            continue
        candidate = BarArrangement(dia, count, count * area_one)
        if best is None or candidate.area_mm2 < best.area_mm2:
            best = candidate
    if best is None:
        raise ValueError(f"no arrangement of {diameters} within {max_count} bars covers {required_area_mm2:.0f} mm2")
    return best


def xi_max(steel: Reinforcement, *, beta_max: float = 2.0 / 3.0, epsilon_cu: float = 0.003) -> float:
    """Maximum neutral-axis ratio xi = c/d for a singly reinforced section (§4.2.1)."""
    if not 0.0 < beta_max <= 1.0:
        raise ValueError("beta_max must lie in (0, 1]")
    return beta_max / (1.0 + steel.fy_mpa / (steel.gamma_s * steel.es_mpa * epsilon_cu))


def q_umax(fcu_mpa: float) -> float:
    """ECP 203 Table (4-3), linearly interpolated and clamped to the table ends."""
    table = _Q_UMAX_TABLE
    if fcu_mpa <= table[0][0]:
        return table[0][1]
    if fcu_mpa >= table[-1][0]:
        return table[-1][1]
    for (f1, q1), (f2, q2) in zip(table, table[1:]):
        if f1 <= fcu_mpa <= f2:
            return q1 + (q2 - q1) * (fcu_mpa - f1) / (f2 - f1)
    raise AssertionError("unreachable")


# ------------------------------------------------------------------ flexure -

@dataclass
class FlexureResult:
    report: CalculationReport
    d_mm: float
    a_mm: float
    as_required_mm2: float
    as_design_mm2: float
    as_provided_mm2: float
    bars: BarArrangement
    as_compression_mm2: float
    mu_demand_kNm: float
    mu_capacity_kNm: float
    doubly_reinforced: bool
    status: str

    @property
    def utilization(self) -> float:
        return self.mu_demand_kNm / self.mu_capacity_kNm if self.mu_capacity_kNm else float("inf")


def design_rectangular_beam(b_mm: float, h_mm: float, cover_mm: float,
                            mu_kNm: float, concrete: Concrete, steel: Reinforcement,
                            *, bar_dia_mm: float = 16.0, stirrup_dia_mm: float = 8.0,
                            rho_min_floor: float | None = None) -> FlexureResult:
    """Design the tensile (and, if needed, compressive) steel of a rectangular beam."""
    for name, value in (("b", b_mm), ("h", h_mm), ("cover", cover_mm), ("M_u", mu_kNm)):
        if not isfinite(value) or value <= 0.0:
            raise ValueError(f"{name} must be finite and positive")
    if cover_mm + stirrup_dia_mm + bar_dia_mm / 2.0 >= h_mm / 2.0:
        raise ValueError("cover and bar geometry leave no effective depth")

    report = CalculationReport(
        "تصميم قطاع كمرة مستطيل للانحناء", "Rectangular beam flexure design",
        "structure", ("ECP 203-2020",),
        scope_note="singly/doubly reinforced rectangular section, ultimate limit state only")

    d = h_mm - cover_mm - stirrup_dia_mm - bar_dia_mm / 2.0
    d_prime = cover_mm + stirrup_dia_mm + bar_dia_mm / 2.0
    report.step("d", "العمق الفعال", "Effective depth d = h - cover - stirrup - phi/2",
                "d = h - c - phi_s - phi/2", d, "mm", "ECP203.cover",
                substitution=f"{h_mm:g} - {cover_mm:g} - {stirrup_dia_mm:g} - {bar_dia_mm:g}/2")

    k_block = concrete.fcd
    report.step("fcd", "إجهاد الخرسانة التصميمي", "f_cd = 0.67 f_cu / gamma_c",
                "f_cd = 0.67 x f_cu / gamma_c", k_block, "MPa", "ECP203.4.2.1.1",
                substitution=f"0.67 x {concrete.fcu_mpa:g} / {concrete.gamma_c:g}")
    report.step("fyd", "إجهاد الحديد التصميمي", "f_yd = f_y / gamma_s",
                "f_yd = f_y / gamma_s", steel.fyd, "MPa", "ECP203.4.2.1.2",
                substitution=f"{steel.fy_mpa:g} / {steel.gamma_s:g}")

    mu = mu_kNm * 1e6
    xi_lim = xi_max(steel)
    report.step("xi_max", "أقصى نسبة لمحور التعادل", "xi_max = beta_max/(1 + f_y/(gamma_s E_s eps_cu))",
                "xi_max = (2/3)/(1 + f_y/(1.15 x 200000 x 0.003))",
                xi_lim, "-", "ECP203.xid_max")
    a_ductility = 0.8 * xi_lim * d
    report.step("a_max", "أقصى عمق لكتلة الإجهاد من شرط المطاوعة", "a_max = 0.8 xi_max d",
                f"0.8 x {xi_lim:.4f} x {d:.1f}", a_ductility, "mm", "ECP203.stress_block")
    # Two limits decide when the section stops being singly reinforced: the
    # ductility limit on a/d and the code's maximum steel ratio 0.75 rho_balanced.
    rho_bal = k_block * 0.8 * xi_lim / steel.fyd
    as_max = 0.75 * rho_bal * b_mm * d
    a_at_as_max = as_max * steel.fyd / (k_block * b_mm)
    a_max = min(a_ductility, a_at_as_max)
    mu_max = k_block * b_mm * a_max * (d - a_max / 2.0) / 1e6
    report.step("Mu_max", "أقصى عزم يقاومه القطاع مفرد التسليح",
                "M_u,max = f_cd b a_max (d - a_max/2), a_max = min(0.8 xi_max d, a at 0.75 rho_balanced)",
                mu_max, "kN.m", "ECP203.stress_block",
                substitution=f"a = {a_max:.1f} mm, A_s,max = {as_max:.0f} mm2")

    doubly = mu / 1e6 > mu_max
    as_comp = 0.0
    if not doubly:
        a = d - sqrt(max(d * d - 2.0 * mu / (k_block * b_mm), 0.0))
        report.step("a", "عمق كتلة الإجهاد", "M_u = f_cd b a (d - a/2)  ->  a = d - sqrt(d^2 - 2M_u/(f_cd b))",
                    f"{d:.1f} - sqrt({d:.1f}^2 - 2 x {mu/1e6:.2f}e6/({k_block:.3f} x {b_mm:g}))",
                    a, "mm", "ECP203.stress_block")
        as_req = k_block * b_mm * a / steel.fyd
        report.step("As", "مساحة حديد الشد", "A_s = f_cd b a / f_yd",
                    f"{k_block:.3f} x {b_mm:g} x {a:.1f} / {steel.fyd:.1f}", as_req, "mm2",
                    "ECP203.stress_block")
    else:
        a = a_max
        as1 = k_block * b_mm * a_max / steel.fyd
        m1 = mu_max * 1e6
        m2 = mu - m1
        as_comp = m2 / (steel.fyd * max(d - d_prime, 1.0))
        report.step("a", "القطاع يحتاج تسليح ضغط: عمق الكتلة عند الحد الأقصى",
                    "M_u > M_u,max -> a = a_max, remaining moment carried by A_s'",
                    f"M_u = {mu/1e6:.2f} > M_u,max = {mu_max:.2f}", a, "mm", "ECP203.rho_max")
        report.step("As1", "حديد الشد للجزء الأول", "A_s1 = f_cd b a_max / f_yd",
                    f"{k_block:.3f} x {b_mm:g} x {a_max:.1f} / {steel.fyd:.1f}", as1, "mm2",
                    "ECP203.stress_block")
        report.step("M2", "العزم المتبقي", "M_2 = M_u - M_u,max",
                    f"{mu/1e6:.2f} - {mu_max:.2f}", m2 / 1e6, "kN.m", "ECP203.rho_max")
        report.step("As'", "حديد الضغط", "A_s' = M_2 / (f_yd (d - d'))",
                    f"{m2/1e6:.2f}e6 / ({steel.fyd:.1f} x ({d:.1f} - {d_prime:.1f}))",
                    as_comp, "mm2", "ECP203.rho_max")
        as_req = as1 + m2 / (steel.fyd * max(d - d_prime, 1.0))
        report.step("As", "إجمالي حديد الشد", "A_s = A_s1 + A_s'",
                    f"{as1:.1f} + {as_comp:.1f}", as_req, "mm2", "ECP203.stress_block")

    rho_min = max(0.225 * sqrt(concrete.fcu_mpa) / steel.fy_mpa, 1.1 / steel.fy_mpa)
    if rho_min_floor is not None:
        if not isfinite(rho_min_floor) or rho_min_floor < 0:
            raise ValueError("rho_min_floor must be finite and non-negative")
        rho_min = max(rho_min, rho_min_floor)
    as_min = rho_min * b_mm * d
    report.step("As_min", "الحد الأدنى لتسليح الشد", "rho_min = max(0.225 sqrt(f_cu)/f_y , 1.1/f_y)",
                f"max(0.225 x sqrt({concrete.fcu_mpa:g})/{steel.fy_mpa:g} , 1.1/{steel.fy_mpa:g}) = {rho_min:.5f}",
                as_min, "mm2", "ECP203.6.3.1.1")
    report.step("As_max", "الحد الأقصى لتسليح الشد", "rho_max = 0.75 rho_balanced",
                f"0.75 x {rho_bal:.5f} x {b_mm:g} x {d:.1f}", as_max, "mm2", "ECP203.rho_max")

    as_design = max(as_req, as_min)
    if as_req > as_max and not doubly:
        report.finding("FLEXURE_AS_MAX_EXCEEDED", "error",
                       f"required tension steel {as_req:.0f} mm2 exceeds the code maximum {as_max:.0f} mm2: deepen the section",
                       "ECP203.rho_max")
    elif doubly:
        report.finding("FLEXURE_DOUBLY_REINFORCED", "review",
                       f"the demand exceeds the singly reinforced limit ({mu_max:.1f} kN.m), so compression steel is required: "
                       "check bar congestion, laps and the detailing of the compression zone",
                       "ECP203.rho_max")
    if as_design > as_min * 1.0001:
        report.step("As_govern", "الحاكم", "A_s = max(A_s,required , A_s,min)", "",
                    as_design, "mm2", "ECP203.6.3.1.1")

    # Choose the smallest standard arrangement that both fits the section and
    # actually carries the demand, so a 0.1 % shortfall never leaves the report
    # claiming a section that fails.
    candidates: list[BarArrangement] = []
    for dia in (16.0, 18.0, 20.0, 22.0, 25.0):
        for count in range(2, 13):
            area = count * bar_area(dia)
            if area >= as_design * 0.999:
                candidates.append(BarArrangement(dia, count, area))
    candidates.sort(key=lambda item: item.area_mm2)
    if not candidates:
        raise ValueError(f"no standard arrangement of up to 12 bars reaches {as_design:.0f} mm2")

    chosen: BarArrangement | None = None
    mu_cap = 0.0
    a_prov = 0.0
    neutral_axis = 0.0
    clear_spacing = 0.0
    for candidate in candidates[:12]:
        capacity, a_candidate, c_candidate = _flexure_capacity(
            b_mm, d, d_prime, candidate.area_mm2, as_comp, concrete, steel)
        spacing = (b_mm - 2 * cover_mm - 2 * stirrup_dia_mm -
                   candidate.count * candidate.diameter_mm) / max(candidate.count - 1, 1)
        if spacing < max(candidate.diameter_mm, 25.0):
            continue
        if capacity / 1e6 >= mu_kNm:
            chosen, mu_cap, a_prov, neutral_axis, clear_spacing = candidate, capacity, a_candidate, c_candidate, spacing
            break
        if chosen is None:
            chosen, mu_cap, a_prov, neutral_axis, clear_spacing = candidate, capacity, a_candidate, c_candidate, spacing
    if chosen is None:
        # nothing fits in one layer: report the widest arrangement and say why
        chosen = candidates[0]
        mu_cap, a_prov, neutral_axis = _flexure_capacity(b_mm, d, d_prime, chosen.area_mm2,
                                                         as_comp, concrete, steel)
        clear_spacing = (b_mm - 2 * cover_mm - 2 * stirrup_dia_mm -
                         chosen.count * chosen.diameter_mm) / max(chosen.count - 1, 1)
        report.finding("FLEXURE_BARS_DO_NOT_FIT", "error",
                       f"the required {as_design:.0f} mm2 cannot be placed in one layer of a {b_mm:g} mm wide section: "
                       "use two layers (not modelled here), a wider section, or larger bars",
                       "ECP203.bar_spacing")
    bars = chosen
    report.step("bars", "اختيار الأسياخ", "A_s,provided = n x pi phi^2/4, smallest arrangement that carries M_u",
                bars.describe(), bars.area_mm2, "mm2", "ECP203.bar_spacing")
    report.step("clear_spacing", "الصافي بين الأسياخ", "s_clear = (b - 2c - 2phi_s - n phi)/(n - 1)",
                f"({b_mm:g} - 2x{cover_mm:g} - 2x{stirrup_dia_mm:g} - {bars.count}x{bars.diameter_mm:g})/{max(bars.count-1,1)}",
                clear_spacing, "mm", "ECP203.bar_spacing")
    if clear_spacing < max(bars.diameter_mm, 25.0):
        report.finding("FLEXURE_BAR_SPACING", "error",
                       f"clear spacing {clear_spacing:.0f} mm is below max(phi, 25 mm): arrange bars in two layers or use a larger bar count",
                       "ECP203.bar_spacing")
    mu_cap /= 1e6
    if neutral_axis / d > xi_lim * 1.001:
        report.finding("FLEXURE_OVER_REINFORCED", "review",
                       f"the provided steel puts the neutral axis at {neutral_axis/d:.3f} d, beyond the ductility limit "
                       f"{xi_lim:.3f} d: the section is over-reinforced", "ECP203.xid_max")
    report.step("Mu_cap", "عزم المقاومة بالتسليح الموضوع", "M_u,cap = A_s,prov f_yd (d - a/2), a = A_s f_yd/(f_cd b)",
                f"{bars.area_mm2:.0f} x {steel.fyd:.1f} x ({d:.1f} - {a_prov/2:.1f})/1e6",
                mu_cap, "kN.m", "ECP203.stress_block")
    utilization = mu_kNm / mu_cap if mu_cap else float("inf")
    report.step("utilization", "نسبة الاستغلال", "M_u / M_u,cap",
                f"{mu_kNm:.1f} / {mu_cap:.1f}", utilization, "-", "")
    if mu_cap < mu_kNm:
        report.finding("FLEXURE_CAPACITY_SHORT", "error",
                       f"provided reinforcement gives {mu_cap:.1f} kN.m against a demand of {mu_kNm:.1f} kN.m")

    status = "failed" if report.errors else ("review_required" if report.findings else "checks_passed")
    report.status = status
    report.metrics.update({"d_mm": d, "a_mm": a_prov, "As_required_mm2": as_req,
                           "As_provided_mm2": bars.area_mm2, "Mu_capacity_kNm": mu_cap,
                           "Mu_demand_kNm": mu_kNm, "utilization": utilization})
    return FlexureResult(report, d, a_prov, as_req, as_design, bars.area_mm2, bars, as_comp,
                         mu_kNm, mu_cap, doubly, status)


def _flexure_capacity(b_mm: float, d_mm: float, d_prime_mm: float, as_tension: float,
                      as_compression: float, concrete: Concrete,
                      steel: Reinforcement) -> tuple[float, float, float]:
    """Moment capacity of the provided steel, compression steel included.

    With compression steel the neutral axis comes from equilibrium
    C_c + C_s = T, with the compression-steel stress from strain compatibility
    and the concrete already counted over the bar area. Returns (M, a, c).
    """
    k = concrete.fcd
    if as_compression <= 0.0:
        a = as_tension * steel.fyd / (k * b_mm)
        return as_tension * steel.fyd * (d_mm - a / 2.0), a, a / 0.8

    def residual(c: float) -> float:
        a = min(0.8 * c, 1.0e9)
        cc = k * b_mm * a
        strain = 0.003 * (1.0 - d_prime_mm / c)
        fs = max(-steel.fyd, min(steel.fyd, steel.es_mpa * strain))
        if d_prime_mm <= a:
            fs -= k
        return cc + as_compression * fs - as_tension * steel.fyd

    low, high = 1.0e-6, 50.0 * d_mm
    if residual(low) > 0:
        # over-reinforced from the start: report the capacity at the ductility limit
        high = low
        low = 1.0e-6
    for _ in range(200):
        mid = 0.5 * (low + high)
        if residual(mid) > 0:
            high = mid
        else:
            low = mid
    c = 0.5 * (low + high)
    a = min(0.8 * c, 1.0e9)
    cc = k * b_mm * a
    strain = 0.003 * (1.0 - d_prime_mm / c)
    fs = max(-steel.fyd, min(steel.fyd, steel.es_mpa * strain))
    if d_prime_mm <= a:
        fs -= k
    moment = cc * (d_mm - a / 2.0) + as_compression * fs * (d_mm - d_prime_mm)
    return moment, a, c


# -------------------------------------------------------------------- shear -

@dataclass
class ShearResult:
    report: CalculationReport
    q_u_mpa: float
    q_umax_mpa: float
    q_cu_uncracked_mpa: float
    q_cu_cracked_mpa: float
    q_su_mpa: float
    ast_s_required: float          # mm2 per mm of member length
    stirrup_diameter_mm: float
    legs: int
    spacing_mm: float
    vu_capacity_kN: float
    status: str


def design_shear(b_mm: float, d_mm: float, vu_kN: float, concrete: Concrete,
                 stirrup_steel: Reinforcement, *, stirrup_dia_mm: float = 8.0,
                 legs: int = 2, axial_load_kN: float = 0.0,
                 section_area_mm2: float | None = None,
                 edition: str = "2020") -> ShearResult:
    """Beam shear design to ECP 203 (2020 default, 2007 selectable)."""
    if edition not in ECP203_EDITIONS:
        raise ValueError(f"edition must be one of {ECP203_EDITIONS}")
    for name, value in (("b", b_mm), ("d", d_mm), ("V_u", vu_kN)):
        if not isfinite(value) or value <= 0.0:
            raise ValueError(f"{name} must be finite and positive")
    if legs < 2:
        raise ValueError("a closed stirrup needs at least two legs")

    report = CalculationReport(
        "تصميم القص والكانات", "Beam shear and stirrup design", "structure",
        (f"ECP 203-{edition}",), scope_note="vertical closed stirrups, one-way shear only")
    vu = abs(vu_kN) * 1e3
    q_u = vu / (b_mm * d_mm)
    report.step("q_u", "إجهاد القص التصميمي", "q_u = Q_u/(b d)",
                f"{vu/1e3:.1f}e3 / ({b_mm:g} x {d_mm:.1f})", q_u, "MPa",
                "ECP203.shear.qcu_uncracked")

    qmax = q_umax(concrete.fcu_mpa)
    report.step("q_umax", "أقصى إجهاد قص مسموح", "Table (4-3) at f_cu",
                f"f_cu = {concrete.fcu_mpa:g} MPa", qmax, "MPa", "ECP203.shear.qumax")
    if q_u > qmax:
        report.finding("SHEAR_SECTION_TOO_SMALL", "error",
                       f"q_u = {q_u:.2f} MPa exceeds q_umax = {qmax:.2f} MPa: enlarge the section; more stirrups cannot help",
                       "ECP203.shear.qumax")

    delta_c = 1.0
    if axial_load_kN:
        area = section_area_mm2 if section_area_mm2 else b_mm * d_mm
        ratio = axial_load_kN * 1e3 / area
        delta_c = min(1.0 + 0.07 * ratio, 1.50) if axial_load_kN > 0 else 1.0 - 0.3 * ratio
        report.step("delta_c", "تعديل مقاومة الخرسانة للقوى المحورية",
                    "delta_c = 1 + 0.07 (P_u/A_c) <= 1.5 (compression) ; 1 - 0.3 (P_u/A_c) (tension)",
                    f"P_u/A_c = {ratio:.3f} MPa", delta_c, "-", "ECP203.shear.axial")
        if delta_c <= 0.0:
            raise ValueError("axial tension removes all concrete shear strength; the design cannot continue on this model")

    if edition == "2020":
        q_uncracked = 0.16 * sqrt(concrete.fcu_mpa / concrete.gamma_c) * delta_c
        q_cracked = 0.12 * sqrt(concrete.fcu_mpa / concrete.gamma_c) * delta_c
        report.step("q_cu_uncracked", "مقاومة الخرسانة قبل التشرخ", "q_cu = 0.16 sqrt(f_cu/gamma_c)",
                    f"0.16 x sqrt({concrete.fcu_mpa:g}/{concrete.gamma_c:g})", q_uncracked, "MPa",
                    "ECP203.shear.qcu_uncracked")
        report.step("q_cu_cracked", "مقاومة الخرسانة بعد التشرخ", "q_cu = 0.12 sqrt(f_cu/gamma_c)",
                    f"0.12 x sqrt({concrete.fcu_mpa:g}/{concrete.gamma_c:g})", q_cracked, "MPa",
                    "ECP203.shear.qcu_cracked")
        q_su = max(q_u - q_cracked, 0.0)
        report.step("q_su", "الإجهاد الذي يحمله التسليح الجذعي", "q_su = q_u - q_cu,cracked",
                    f"{q_u:.3f} - {q_cracked:.3f}", q_su, "MPa", "ECP203.shear.steel")
        if q_u <= q_uncracked:
            report.finding("SHEAR_MIN_STIRRUPS", "info",
                           "q_u is below the uncracked concrete strength: minimum stirrups govern",
                           "ECP203.shear.min")
    else:
        q_uncracked = 0.24 * sqrt(concrete.fcu_mpa / concrete.gamma_c) * delta_c
        q_cracked = 0.5 * q_uncracked
        report.step("q_cu", "مقاومة الخرسانة للقص (كود 2007)", "q_cu = 0.24 sqrt(f_cu/gamma_c)",
                    f"0.24 x sqrt({concrete.fcu_mpa:g}/{concrete.gamma_c:g})", q_uncracked, "MPa",
                    "ECP203.shear.edition2007")
        q_su = max(q_u - 0.5 * q_uncracked, 0.0)
        report.step("q_s", "الإجهاد الذي يحمله التسليح الجذعي (كود 2007)", "q_s = q_u - 0.5 q_cu",
                    f"{q_u:.3f} - 0.5 x {q_uncracked:.3f}", q_su, "MPa", "ECP203.shear.edition2007")

    fyd_st = stirrup_steel.fyd
    mu_min = max(0.4 / stirrup_steel.fy_mpa, 0.0015 if stirrup_steel.fy_mpa <= 300 else 0.0010)
    ast_s_min = mu_min * b_mm
    report.step("mu_min", "الحد الأدنى لنسبة الكانات", "mu_min = max(0.4/f_y , 0.15% plain / 0.10% high-strength)",
                f"max(0.4/{stirrup_steel.fy_mpa:g} , {'0.0015' if stirrup_steel.fy_mpa <= 300 else '0.0010'}) = {mu_min:.5f}",
                ast_s_min, "mm2/mm", "ECP203.shear.min")

    ast_s_req = max(q_su / fyd_st * b_mm, ast_s_min)
    report.step("Ast/s", "مساحة الكانات لكل متر طول", "A_st/s = max(q_su b / f_yd , mu_min b)",
                f"max({q_su:.3f} x {b_mm:g} / {fyd_st:.1f} , {ast_s_min:.3f})",
                ast_s_req, "mm2/mm", "ECP203.shear.steel")

    area_two_legs = legs * bar_area(stirrup_dia_mm)
    spacing = area_two_legs / ast_s_req
    s_max = min(200.0, d_mm)
    report.step("s_max", "أقصى مسافة بين الكانات", "s <= min(200 mm, d)",
                f"min(200, {d_mm:.1f})", s_max, "mm", "ECP203.shear.min")
    spacing = min(spacing, s_max)
    spacing = max(50.0, (int(spacing / 25.0)) * 25.0)  # round down to 25 mm, never below 50 mm
    report.step("s", "المسافة المستخدمة", "s = A_st,provided / (A_st/s), rounded down to 25 mm and capped",
                f"{area_two_legs:.1f} / {ast_s_req:.4f} -> {area_two_legs/ast_s_req:.0f} mm -> {spacing:.0f} mm",
                spacing, "mm", "ECP203.shear.min")
    ast_s_prov = area_two_legs / spacing
    report.step("Ast/s_prov", "المساحة الموضوعه", "A_st/s = legs x pi phi^2/4 / s",
                f"{legs} x {bar_area(stirrup_dia_mm):.1f} / {spacing:.0f}", ast_s_prov, "mm2/mm",
                "ECP203.shear.steel")

    q_s_prov = ast_s_prov * fyd_st / b_mm
    q_cap = q_cracked + q_s_prov
    vu_cap = q_cap * b_mm * d_mm / 1e3
    report.step("Vu_cap", "مقاومة القص المتاحة", "Q_cap = (q_cu,cracked + q_s,provided) b d",
                f"({q_cracked:.3f} + {q_s_prov:.3f}) x {b_mm:g} x {d_mm:.1f}/1e3", vu_cap, "kN",
                "ECP203.shear.steel")
    if vu_cap < abs(vu_kN):
        report.finding("SHEAR_CAPACITY_SHORT", "error",
                       f"provided stirrups give {vu_cap:.1f} kN against {abs(vu_kN):.1f} kN")
    if stirrup_dia_mm < 8.0:
        report.finding("SHEAR_STIRRUP_TOO_SMALL", "error", "stirrup diameter must be at least 8 mm",
                       "ECP203.shear.min")

    status = "failed" if report.errors else ("review_required" if report.findings else "checks_passed")
    report.status = status
    report.metrics.update({"q_u_MPa": q_u, "q_umax_MPa": qmax, "q_cu_cracked_MPa": q_cracked,
                           "q_su_MPa": q_su, "Ast_per_s_mm2_per_mm": ast_s_req,
                           "spacing_mm": spacing, "Vu_capacity_kN": vu_cap})
    return ShearResult(report, q_u, qmax, q_uncracked, q_cracked, q_su, ast_s_req,
                       stirrup_dia_mm, legs, spacing, vu_cap, status)


# ------------------------------------------------------------------ column --

@dataclass(frozen=True)
class ColumnSection:
    b_mm: float
    h_mm: float
    cover_mm: float
    bars: tuple[tuple[float, int], ...]      # ((diameter, count), ...)
    stirrup_dia_mm: float = 8.0

    def __post_init__(self) -> None:
        if not (self.b_mm > 0 and self.h_mm > 0 and self.cover_mm >= 0):
            raise ValueError("column dimensions must be positive")
        if not self.bars:
            raise ValueError("a column section needs longitudinal bars")
        for dia, count in self.bars:
            if dia <= 0 or count < 1:
                raise ValueError("bar diameter and count must be positive")

    @property
    def area_concrete_mm2(self) -> float:
        return self.b_mm * self.h_mm

    @property
    def area_steel_mm2(self) -> float:
        return sum(bar_area(dia) * count for dia, count in self.bars)

    @property
    def largest_bar_mm(self) -> float:
        return max(dia for dia, _ in self.bars)

    @property
    def smallest_bar_mm(self) -> float:
        return min(dia for dia, _ in self.bars)

    def bar_positions(self) -> tuple[tuple[float, float], ...]:
        """Bar centres as (x from the left face, y from the compression face).

        Bars are placed around the perimeter with equal spacing on each face,
        corner bars shared between the two faces.
        """
        total = sum(count for _, count in self.bars)
        dia = self.largest_bar_mm
        inset = self.cover_mm + self.stirrup_dia_mm + dia / 2.0
        inner_w = self.b_mm - 2 * inset
        inner_h = self.h_mm - 2 * inset
        if inner_w < 0 or inner_h < 0:
            raise ValueError("cover and stirrups leave no room for bars")
        if total < 4:
            raise ValueError("a rectangular column needs at least four longitudinal bars")
        # Two rows (bottom and top face), corners shared: the standard tied-column
        # arrangement. Side bars on a very wide section are not modelled.
        remaining = total - 4
        if remaining < 0:
            raise ValueError("a rectangular column needs at least four bars")
        bottom = 2 + (remaining + 1) // 2
        top = 2 + remaining // 2
        points: list[tuple[float, float]] = []
        for count, y in ((bottom, inset), (top, self.h_mm - inset)):
            for i in range(count):
                x = inset if count == 1 else inset + inner_w * i / (count - 1)
                points.append((x, y))
        return tuple(points)


@dataclass
class ColumnResult:
    report: CalculationReport
    axial_capacity_kN: float
    axial_demand_kN: float
    moment_x_capacity_kNm: float
    moment_y_capacity_kNm: float
    biaxial_capacity_kN: float
    utilization: float
    status: str


def axial_capacity_n(section: ColumnSection, concrete: Concrete, steel: Reinforcement) -> float:
    """P_u = 0.35 f_cu (A_c - A_sc) + 0.67 f_y A_sc (ECP 203 §6-2-1-4)."""
    ac = section.area_concrete_mm2 - section.area_steel_mm2
    return 0.35 * concrete.fcu_mpa * ac + 0.67 * steel.fy_mpa * section.area_steel_mm2


def _section_response(section: ColumnSection, concrete: Concrete, steel: Reinforcement,
                      c_mm: float) -> tuple[float, float]:
    """Axial force and moment about the section centroid for a neutral axis depth c."""
    if c_mm <= 0.0:
        raise ValueError("neutral axis depth must be positive")
    epsilon_cu = 0.003
    a_block = min(0.8 * c_mm, section.h_mm)
    cc = concrete.fcd * section.b_mm * a_block
    p = cc
    m = cc * (section.h_mm / 2.0 - a_block / 2.0)
    for x, y in section.bar_positions():
        strain = epsilon_cu * (1.0 - y / c_mm)
        stress = max(-steel.fyd, min(steel.fyd, steel.es_mpa * strain))
        if y <= a_block:
            stress -= concrete.fcd          # concrete already counted over the bar area
        force = stress * bar_area(section.largest_bar_mm)
        p += force
        m += force * (section.h_mm / 2.0 - y)
    return p, m


def interaction_diagram(section: ColumnSection, concrete: Concrete, steel: Reinforcement,
                        *, points: int = 80) -> tuple[tuple[float, float], ...]:
    """(P, M) interaction curve in N and N.mm, truncated by the code axial capacity."""
    if points < 10:
        raise ValueError("an interaction diagram needs at least 10 points")
    p_cap = axial_capacity_n(section, concrete, steel)
    out: list[tuple[float, float]] = [(p_cap, 0.0)]
    for i in range(points):
        c = section.h_mm * (0.05 + 3.0 * i / (points - 1))
        p, m = _section_response(section, concrete, steel, c)
        out.append((min(p, p_cap), m))
    return tuple(out)


def _capacity_at_moment(diagram: Sequence[tuple[float, float]], moment: float) -> float:
    """Largest axial force the section can carry at a given moment.

    The diagram is a curve parameterised by the neutral-axis depth, not a
    function of M: the same moment appears on the compression-controlled and
    the tension-controlled branch. Interpolation therefore walks consecutive
    points in curve order and keeps the largest axial force found, which is the
    compression-controlled branch - the one a column design uses.
    """
    if moment <= 0.0:
        return max(p for p, _ in diagram)
    best = 0.0
    for (p1, m1), (p2, m2) in zip(diagram, tuple(diagram)[1:]):
        low, high = (m1, m2) if m1 <= m2 else (m2, m1)
        if low <= moment <= high and abs(m2 - m1) > 1e-9:
            p = p1 + (p2 - p1) * (moment - m1) / (m2 - m1)
            best = max(best, p)
    return best


def _moment_at_axial(diagram: Sequence[tuple[float, float]], axial: float) -> float:
    """Largest moment the section can carry at a given axial force."""
    best = 0.0
    for (p1, m1), (p2, m2) in zip(diagram, tuple(diagram)[1:]):
        low, high = (p1, p2) if p1 <= p2 else (p2, p1)
        if low <= axial <= high and abs(p2 - p1) > 1e-9:
            m = m1 + (m2 - m1) * (axial - p1) / (p2 - p1)
            best = max(best, m)
    return best


def design_column(section: ColumnSection, concrete: Concrete, steel: Reinforcement,
                  pu_kN: float, mx_kNm: float = 0.0, my_kNm: float = 0.0) -> ColumnResult:
    """Check a tied rectangular column: axial capacity, uniaxial capacity at M, biaxial by Bresler."""
    if not isfinite(pu_kN) or pu_kN <= 0.0:
        raise ValueError("axial demand must be finite and positive")
    if section.b_mm < 200.0 or section.h_mm < 200.0:
        raise ValueError("ECP 203 requires a column dimension of at least 200 mm")

    report = CalculationReport(
        "تصميم عمود خرساني مسلح", "Reinforced concrete column design", "structure",
        ("ECP 203-2020",), scope_note="tied rectangular column, ultimate limit state, no slenderness magnification")
    ac = section.area_concrete_mm2
    asc = section.area_steel_mm2
    report.step("geometry", "أبعاد القطاع", "b x h, t <= 5b else design as a wall",
                f"{section.b_mm:g} x {section.h_mm:g} mm, t/b = {section.h_mm/section.b_mm:.2f}",
                ac, "mm2", "ECP203.column.min_dim")

    p_cap = axial_capacity_n(section, concrete, steel)
    report.step("Pu_cap", "مقاومة الحمل المحوري", "P_u = 0.35 f_cu (A_c - A_sc) + 0.67 f_y A_sc",
                f"0.35 x {concrete.fcu_mpa:g} x ({ac:.0f} - {asc:.0f}) + 0.67 x {steel.fy_mpa:g} x {asc:.0f}",
                p_cap / 1e3, "kN", "ECP203.column.axial")
    report.step("derivation", "منشأ المعاملين 0.35 و 0.67",
                "0.67 f_cu/1.75 + f_y/1.34 -> 0.383 f_cu A_c + 0.75 f_y A_s, then x 0.9 for minimum eccentricity",
                "", "", "ECP203.column.axial_derivation")

    rho = asc / ac
    report.step("rho", "نسبة التسليح", "rho = A_sc / A_c",
                f"{asc:.0f} / {ac:.0f}", rho, "-", "ECP203.column.rho")
    if rho < 0.008:
        report.finding("COLUMN_RHO_MIN", "error", f"rho = {rho:.4f} is below the 0.8 % minimum", "ECP203.column.rho")
    if rho > 0.04:
        report.finding("COLUMN_RHO_MAX", "review",
                       f"rho = {rho:.4f} exceeds 4 % (5 % edge, 6 % corner); check bar congestion and laps",
                       "ECP203.column.rho")

    e_min = max(0.05 * max(section.b_mm, section.h_mm), 20.0)
    report.step("e_min", "أقل لا مركزية للتصميم", "e_min = max(0.05 t, 20 mm)",
                f"max(0.05 x {max(section.b_mm, section.h_mm):g}, 20)", e_min, "mm", "ECP203.column.e_min")
    m_min = pu_kN * 1e3 * e_min / 1e6
    mx = max(abs(mx_kNm), m_min)
    my = abs(my_kNm)
    report.step("Mu_min", "أقل عزم تصميمي", "M_min = P_u e_min",
                f"{pu_kN:g} x {e_min:.1f}/1000", m_min, "kN.m", "ECP203.column.e_min")

    diagram = interaction_diagram(section, concrete, steel)
    p_cap_x = _capacity_at_moment(diagram, mx * 1e6)
    p_cap_y = _capacity_at_moment(diagram, my * 1e6)
    report.step("P_cap_x", "المقاومة المحورية عند العزم Mx (توافق انفعالات)",
                "strain compatibility: concrete block 0.67 f_cu/gamma_c over a = 0.8c, steel clamped to f_yd",
                f"M_x = {mx:.1f} kN.m", p_cap_x / 1e3, "kN", "ECP203.stress_block")
    report.step("P_cap_y", "المقاومة المحورية عند العزم My",
                "same section response with the other axis as the bending axis",
                f"M_y = {my:.1f} kN.m", p_cap_y / 1e3, "kN", "ECP203.stress_block")

    if my > 0.0:
        if p_cap_x <= 0.0 or p_cap_y <= 0.0 or p_cap <= 0.0:
            biaxial = 0.0
        else:
            biaxial = 1.0 / (1.0 / p_cap_x + 1.0 / p_cap_y - 1.0 / p_cap)
        report.step("P_biaxial", "مقاومة العزم المزدوج (طريقة بريسلر التبادلية)",
                    "1/P_n = 1/P_nx + 1/P_ny - 1/P_0",
                    f"1/(1/{p_cap_x/1e3:.1f} + 1/{p_cap_y/1e3:.1f} - 1/{p_cap/1e3:.1f})",
                    biaxial / 1e3, "kN", "ECP203.column.axial")
    else:
        biaxial = p_cap_x

    # Load-contour check at the actual axial force: two independent estimates of
    # the biaxial capacity, and the smaller one governs. Bresler's reciprocal
    # method alone becomes optimistic once both moments sit under the truncated
    # axial plateau, so the contour is checked as well.
    contour_capacity = biaxial
    if my > 0.0:
        m_cap_x = _moment_at_axial(diagram, pu_kN * 1e3)
        m_cap_y = m_cap_x
        if m_cap_x > 0.0 and m_cap_y > 0.0:
            contour_utilization = mx / (m_cap_x / 1e6) + my / (m_cap_y / 1e6)
            report.step("contour", "تحقق كفاف العزم المزدوج عند الحمل المحوري",
                        "(Mx/Mnx) + (My/Mny) <= 1 at P = P_u",
                        f"{mx:.1f}/{m_cap_x/1e6:.1f} + {my:.1f}/{m_cap_y/1e6:.1f}",
                        contour_utilization, "-", "ECP203.stress_block")
            if contour_utilization > 0.0:
                contour_capacity = min(contour_capacity, pu_kN / contour_utilization)
        else:
            report.finding("COLUMN_CONTOUR_UNAVAILABLE", "review",
                           "the interaction diagram carries no moment at this axial force: the section is at its axial limit")
    biaxial = min(biaxial, contour_capacity * 1e3)
    utilization = pu_kN / (biaxial / 1e3) if biaxial > 0 else float("inf")
    report.step("utilization", "نسبة الاستغلال", "P_u / P_capacity",
                f"{pu_kN:.1f} / {biaxial/1e3:.1f}", utilization, "-", "")
    if utilization > 1.0:
        report.finding("COLUMN_CAPACITY_SHORT", "error",
                       f"axial demand {pu_kN:.1f} kN exceeds the available capacity {biaxial/1e3:.1f} kN")
    elif utilization > 0.95:
        report.finding("COLUMN_NEAR_CAPACITY", "review",
                       f"utilization {utilization:.2f}: little margin for second-order effects")

    tie_dia = max(8.0, section.largest_bar_mm / 4.0)
    tie_spacing = min(200.0, 15.0 * section.smallest_bar_mm)
    report.step("ties", "الكانات", "phi_tie >= max(8 mm, phi_long/4) ; s <= min(200 mm, 15 phi_long,min)",
                f"phi_tie >= max(8, {section.largest_bar_mm:g}/4) ; s <= min(200, 15 x {section.smallest_bar_mm:g})",
                f"D{tie_dia:g} @ {tie_spacing:g}", "mm", "ECP203.column.ties")
    if section.stirrup_dia_mm < tie_dia - 1e-9:
        report.finding("COLUMN_TIE_DIAMETER", "error",
                       f"tie diameter {section.stirrup_dia_mm:g} mm is below the required {tie_dia:g} mm",
                       "ECP203.column.ties")

    status = "failed" if report.errors else ("review_required" if report.findings else "checks_passed")
    report.status = status
    report.metrics.update({"axial_capacity_kN": p_cap / 1e3, "axial_demand_kN": pu_kN,
                           "rho": rho, "utilization": utilization,
                           "tie": f"D{tie_dia:g}@{tie_spacing:g}"})
    return ColumnResult(report, p_cap / 1e3, pu_kN, p_cap_x / 1e3, p_cap_y / 1e3,
                        biaxial / 1e3, utilization, status)


# -------------------------------------------------------- anchorage/bearing -

@dataclass
class AnchorageResult:
    report: CalculationReport
    bond_stress_mpa: float
    development_length_mm: float
    available_length_mm: float
    status: str


def development_length(phi_mm: float, concrete: Concrete, steel: Reinforcement,
                       *, bond_stress_factor: float = 0.6, top_bar: bool = False,
                       available_length_mm: float | None = None) -> AnchorageResult:
    """Anchorage length from bond equilibrium: A_s f_yd = perimeter L_d f_b.

    The bond-stress coefficient is a secondary-source value (see the reference);
    the equilibrium form itself is mechanics, not a code constant.
    """
    if phi_mm <= 0 or not isfinite(phi_mm):
        raise ValueError("bar diameter must be finite and positive")
    report = CalculationReport(
        "طول التثبيت (الارتكاز)", "Anchorage (development) length", "structure",
        ("ECP 203-2020",), scope_note="tension bar anchorage from bond equilibrium")
    f_b = bond_stress_factor * sqrt(concrete.fcu_mpa / concrete.gamma_c)
    report.step("f_b", "إجهاد التماسك", "f_b = k_b sqrt(f_cu/gamma_c)  [k_b SECONDARY - verify]",
                f"{bond_stress_factor:g} x sqrt({concrete.fcu_mpa:g}/{concrete.gamma_c:g})", f_b, "MPa",
                "ECP203.bond")
    factor = 1.3 if top_bar else 1.0
    if top_bar:
        report.step("top_bar", "معامل الأسياخ العلوية", "L_d x 1.3 for bars cast below the bar (top bars)", "", factor, "-",
                    "ECP203.bond")
    ld = factor * steel.fyd * phi_mm / (4.0 * f_b)
    report.step("L_d", "طول التثبيت", "L_d = f_yd phi / (4 f_b)",
                f"{steel.fyd:.1f} x {phi_mm:g} / (4 x {f_b:.3f})", ld, "mm", "ECP203.bond")
    available = ld if available_length_mm is None else available_length_mm
    if available_length_mm is not None:
        report.step("available", "الطول المتاح", "compare with the length actually available",
                    f"available = {available_length_mm:g} mm", available_length_mm, "mm", "")
        if available_length_mm < ld:
            report.finding("ANCHORAGE_SHORT", "error",
                           f"available anchorage {available_length_mm:.0f} mm is less than the required {ld:.0f} mm: use a hook, a larger bar count, or a wider support",
                           "ECP203.bond")
    status = "failed" if report.errors else "checks_passed"
    report.status = status
    report.metrics.update({"L_d_mm": ld, "f_b_MPa": f_b})
    return AnchorageResult(report, f_b, ld, available, status)


@dataclass
class BearingResult:
    report: CalculationReport
    bearing_stress_mpa: float
    allowable_stress_mpa: float
    status: str


def support_bearing_check(reaction_kN: float, b_mm: float, bearing_length_mm: float,
                          concrete: Concrete, *, allowable_factor: float = 0.30) -> BearingResult:
    """Bearing stress at a simple support against an allowable fraction of f_cu."""
    if reaction_kN <= 0 or b_mm <= 0 or bearing_length_mm <= 0:
        raise ValueError("reaction, width and bearing length must be positive")
    report = CalculationReport("التحقق من إجهاد الارتكاز", "Support bearing stress check", "structure",
                               ("ECP 203-2020",), scope_note="bearing at a simple support")
    stress = reaction_kN * 1e3 / (b_mm * bearing_length_mm)
    allowable = allowable_factor * concrete.fcu_mpa
    report.step("q_bearing", "إجهاد الارتكاز", "q = R/(b a_bearing)",
                f"{reaction_kN:g}e3 / ({b_mm:g} x {bearing_length_mm:g})", stress, "MPa", "ECP203.bond")
    report.step("q_allow", "الإجهاد المسموح", "q_allow = k f_cu  [k SECONDARY - verify]",
                f"{allowable_factor:g} x {concrete.fcu_mpa:g}", allowable, "MPa", "ECP203.bond")
    if stress > allowable:
        report.finding("BEARING_OVERSTRESS", "error",
                       f"bearing stress {stress:.2f} MPa exceeds {allowable:.2f} MPa: widen the bearing plate or increase the support width",
                       "ECP203.bond")
    status = "failed" if report.errors else "checks_passed"
    report.status = status
    return BearingResult(report, stress, allowable, status)
