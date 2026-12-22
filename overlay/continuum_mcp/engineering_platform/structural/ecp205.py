"""Steel member design to ECP 205-LRFD (Egyptian Code for Steel Construction, 2008).

Units
-----
The engine works in SI (N, mm, MPa) because the rest of Continuum does. ECP 205's
dimensional constants are only valid in ton, centimetre, t/cm2, so every one of
them is converted explicitly at the point of use, with the conversion written
next to it:

    F[t/cm2] = F[MPa] x 0.0101972
    L[cm]    = L[mm] / 10

Verification status (see references.py for the full record)
-----------------------------------------------------------
Verified against a published ECP 205 reference implementation:
  * L_p = 80 r_y / sqrt(F_y)  [cm, t/cm2]
  * M_r = 0.75 F_y S_x
  * A_w = d t_w (overall depth)
  * phi_compression = 0.80, phi_flexure = 0.85
The test suite reproduces that reference's IPE 400 numbers (M_p, L_p, phi M_n)
from these formulas, which is what makes them trustworthy rather than recalled.

Still to confirm against the code text (listed in README_AR.md): the elastic
lateral-torsional limit L_r (implemented in the AISC-LRFD form ECP 205 is built
on), the shear buckling coefficient, and the web slenderness limits.

Not implemented, by name: connections (bolted/welded), torsional and
flexural-torsional buckling of tees and angles, plate girders with tension-field
action, composite members, fire engineering, seismic detailing (ECP 205's
ductility chapters).
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite, pi, sqrt
from typing import Sequence

from .report import CalculationReport

MPA_TO_TCM2 = 0.0101971621297793
E_STEEL_MPA = 210000.0

GRADES = {
    "St 37": (240.0, 370.0),
    "St 44": (280.0, 440.0),
    "St 52": (360.0, 520.0),
}

PHI = {
    "compression": 0.80,
    "flexure": 0.85,
    "tension_yield": 0.90,
    "tension_fracture": 0.75,
    "shear": 0.90,
    "web_local_yielding": 0.95,
}


@dataclass(frozen=True)
class SteelMaterial:
    grade: str
    fy_mpa: float
    fu_mpa: float

    def __post_init__(self) -> None:
        if self.fy_mpa <= 0 or self.fu_mpa <= 0:
            raise ValueError("steel strengths must be positive")
        if self.fu_mpa < self.fy_mpa:
            raise ValueError("ultimate strength cannot be below yield strength")

    @classmethod
    def from_grade(cls, grade: str) -> "SteelMaterial":
        if grade not in GRADES:
            raise ValueError(f"unknown ECP 205 grade {grade!r}; known: {sorted(GRADES)}")
        fy, fu = GRADES[grade]
        return cls(grade, fy, fu)

    @property
    def fy_tcm2(self) -> float:
        return self.fy_mpa * MPA_TO_TCM2


@dataclass(frozen=True)
class ISection:
    """Doubly symmetric I-section. All dimensions in mm, inertias in mm4."""

    name: str
    depth_mm: float
    flange_width_mm: float
    flange_thickness_mm: float
    web_thickness_mm: float
    area_mm2: float
    inertia_y_mm4: float
    inertia_z_mm4: float
    torsion_constant_mm4: float
    elastic_modulus_y_mm3: float
    plastic_modulus_y_mm3: float

    def __post_init__(self) -> None:
        for name in ("depth_mm", "flange_width_mm", "flange_thickness_mm", "web_thickness_mm",
                     "area_mm2", "inertia_y_mm4", "inertia_z_mm4", "torsion_constant_mm4",
                     "elastic_modulus_y_mm3", "plastic_modulus_y_mm3"):
            value = getattr(self, name)
            if not isfinite(value) or value <= 0.0:
                raise ValueError(f"section {self.name}: {name} must be finite and positive")

    @property
    def radius_y_mm(self) -> float:
        return sqrt(self.inertia_y_mm4 / self.area_mm2)

    @property
    def radius_z_mm(self) -> float:
        return sqrt(self.inertia_z_mm4 / self.area_mm2)

    @property
    def web_depth_mm(self) -> float:
        return self.depth_mm - 2.0 * self.flange_thickness_mm

    @property
    def distance_between_flanges_mm(self) -> float:
        return self.depth_mm - self.flange_thickness_mm



# A section whose published values are used as the verification case in the tests.
IPE400 = ISection("IPE 400", 400.0, 180.0, 13.5, 8.6, 8450.0, 23130e4, 1318e4, 51.1e4, 1156e3, 1307e3)


def classify_flange(section: ISection, fy_mpa: float) -> str:
    """Flange slenderness class for flexure (AISC/ECP compact limits)."""
    ratio = (section.flange_width_mm / 2.0) / section.flange_thickness_mm
    limit_compact = 0.38 * sqrt(E_STEEL_MPA / fy_mpa)
    limit_noncompact = 1.0 * sqrt(E_STEEL_MPA / fy_mpa)
    if ratio <= limit_compact:
        return "compact"
    if ratio <= limit_noncompact:
        return "non-compact"
    return "slender"


def classify_web(section: ISection, fy_mpa: float) -> str:
    ratio = section.web_depth_mm / section.web_thickness_mm
    limit_compact = 3.76 * sqrt(E_STEEL_MPA / fy_mpa)
    limit_noncompact = 5.70 * sqrt(E_STEEL_MPA / fy_mpa)
    if ratio <= limit_compact:
        return "compact"
    if ratio <= limit_noncompact:
        return "non-compact"
    return "slender"


def lateral_buckling_lengths(section: ISection, fy_mpa: float) -> tuple[float, float]:
    """(L_p, L_r) in mm. L_p uses the ECP 205 dimensional form, L_r the AISC-LRFD form."""
    ry_cm = section.radius_z_mm / 10.0
    lp_cm = 80.0 * ry_cm / sqrt(fy_mpa * MPA_TO_TCM2)
    lp_mm = lp_cm * 10.0
    j = section.torsion_constant_mm4
    s_x = section.elastic_modulus_y_mm3
    h_o = section.distance_between_flanges_mm
    cw = section.inertia_z_mm4 * h_o ** 2 / 4.0        # warping constant of a thin-flange I
    r_ts = sqrt(sqrt(section.inertia_z_mm4 * cw) / s_x)
    ratio = j / (s_x * h_o)
    term = ratio + sqrt(ratio ** 2 + 6.76 * (0.7 * fy_mpa / E_STEEL_MPA) ** 2)
    lr_mm = 1.95 * r_ts * (E_STEEL_MPA / (0.7 * fy_mpa)) * sqrt(term)
    return lp_mm, lr_mm


@dataclass
class SteelCheckResult:
    report: CalculationReport
    capacity_kN: float | None = None
    capacity_kNm: float | None = None
    utilization: float | None = None
    status: str = "review_required"


def tension_capacity(section: ISection, material: SteelMaterial, *,
                     net_area_mm2: float | None = None, connection_efficiency: float | None = None) -> SteelCheckResult:
    report = CalculationReport("مقاومة عضو مشدود", "Steel tension member", "structure",
                               ("ECP 205-LRFD 2008",), scope_note="gross yielding and net fracture")
    gross = PHI["tension_yield"] * material.fy_mpa * section.area_mm2
    report.step("yield", "مقاومة الخضوع في المقطع الكامل", "phi_t F_y A_g, phi_t = 0.90",
                gross / 1e3, "kN", "ECP205.phi", substitution=f"0.90 x {material.fy_mpa:g} x {section.area_mm2:g}")
    net = section.area_mm2 * (connection_efficiency if connection_efficiency is not None else 1.0)
    if net_area_mm2 is not None:
        if net_area_mm2 <= 0 or net_area_mm2 > section.area_mm2:
            raise ValueError("net area must be positive and not larger than the gross area")
        net = net_area_mm2
    fracture = PHI["tension_fracture"] * material.fu_mpa * net
    report.step("fracture", "مقاومة القطع في المقطع الصافي", "phi F_u A_e, phi = 0.75",
                fracture / 1e3, "kN", "ECP205.phi", substitution=f"0.75 x {material.fu_mpa:g} x {net:.0f}")
    capacity = min(gross, fracture)
    report.metrics.update({"gross_yielding_kN": gross / 1e3, "net_fracture_kN": fracture / 1e3,
                           "capacity_kN": capacity / 1e3})
    report.status = "checks_passed"
    return SteelCheckResult(report, capacity_kN=capacity / 1e3, status=report.status)


def compression_capacity(section: ISection, material: SteelMaterial, effective_length_mm: float,
                         *, phi: float | None = None) -> SteelCheckResult:
    """Flexural buckling of a doubly symmetric member (ECP 205 §4, AISC form)."""
    if effective_length_mm <= 0:
        raise ValueError("effective length must be positive")
    report = CalculationReport("مقاومة عضو مضغوط", "Steel compression member", "structure",
                               ("ECP 205-LRFD 2008",), scope_note="flexural buckling about the weak axis")
    phi_c = PHI["compression"] if phi is None else phi
    slenderness = effective_length_mm / section.radius_z_mm
    report.step("slenderness", "النحافة", "lambda = K L / r_z",
                slenderness, "-", "ECP205.phi",
                substitution=f"{effective_length_mm:g} / {section.radius_z_mm:.1f}")
    lambda_c = slenderness * sqrt(material.fy_mpa / E_STEEL_MPA) / pi
    report.step("lambda_c", "النحافة النسبية", "lambda_c = (KL/r) sqrt(F_y/E)/pi",
                lambda_c, "-", "ECP205.phi")
    if lambda_c <= 1.5:
        fcr = (0.658 ** (lambda_c ** 2)) * material.fy_mpa
        formula = "F_cr = 0.658^(lambda_c^2) F_y   (inelastic)"
    else:
        fcr = 0.877 * material.fy_mpa / (lambda_c ** 2)
        formula = "F_cr = 0.877 F_y / lambda_c^2   (elastic)"
    report.step("F_cr", "إجهاد الانبعاج الحرج", formula, fcr, "MPa", "ECP205.phi")
    capacity = phi_c * fcr * section.area_mm2
    report.step("P_n", "مقاومة الضغط", "phi_c F_cr A_g, phi_c = 0.80",
                capacity / 1e3, "kN", "ECP205.phi",
                substitution=f"0.80 x {fcr:.1f} x {section.area_mm2:g}")
    report.metrics.update({"slenderness": slenderness, "lambda_c": lambda_c,
                           "F_cr_MPa": fcr, "capacity_kN": capacity / 1e3})
    report.status = "failed" if report.errors else ("review_required" if report.findings else "checks_passed")
    return SteelCheckResult(report, capacity_kN=capacity / 1e3, status=report.status)


def flexure_capacity(section: ISection, material: SteelMaterial, unbraced_length_mm: float,
                     *, cb: float = 1.0) -> SteelCheckResult:
    """Lateral-torsional buckling of a compact I-section in strong-axis bending."""
    if unbraced_length_mm <= 0:
        raise ValueError("unbraced length must be positive")
    if not isfinite(cb) or cb <= 0:
        raise ValueError("C_b must be finite and positive")
    report = CalculationReport("مقاومة الانحناء", "Steel flexure (lateral-torsional buckling)", "structure",
                               ("ECP 205-LRFD 2008",), scope_note="compact doubly symmetric I-section, strong axis")
    flange_class = classify_flange(section, material.fy_mpa)
    web_class = classify_web(section, material.fy_mpa)
    report.step("class", "تصنيف المقطع", "flange and web slenderness limits",
                f"{flange_class} / {web_class}", "", "ECP205.phi")
    if flange_class == "slender" or web_class == "slender":
        report.finding("STEEL_SECTION_SLENDER", "review",
                       "a slender element needs the effective-width provisions; this routine covers compact and non-compact sections only")
    mp = section.plastic_modulus_y_mm3 * material.fy_mpa
    report.step("M_p", "عزم الخضوع الكامل", "M_p = Z_x F_y",
                mp / 1e6, "kN.m", "ECP205.Lp",
                substitution=f"{section.plastic_modulus_y_mm3:g} x {material.fy_mpa:g}/1e6")
    mr = 0.75 * material.fy_mpa * section.elastic_modulus_y_mm3
    report.step("M_r", "عزم حد الانبعاج اللدن", "M_r = 0.75 F_y S_x",
                mr / 1e6, "kN.m", "ECP205.Mr")
    lp, lr = lateral_buckling_lengths(section, material.fy_mpa)
    report.step("L_p", "الطول غير المرتكز للحد اللدن", "L_p = 80 r_y / sqrt(F_y)  [cm, t/cm2]",
                lp, "mm", "ECP205.Lp",
                substitution=f"80 x {section.radius_z_mm/10:.3f} / sqrt({material.fy_tcm2:.4f})")
    report.step("L_r", "الطول غير المرتكز للحد المرن", "L_r = 1.95 r_ts (E/0.7F_y) sqrt(Jc/(S_x h_o) + ...)",
                lr, "mm", "ECP205.Lr")
    if unbraced_length_mm > lp:
        report.finding("STEEL_LR_UNCONFIRMED", "review",
                       "lateral-torsional buckling governs; L_r uses the AISC-LRFD form because the ECP 205 L_r equation was not readable here - confirm before issuing",
                       "ECP205.Lr")
    if unbraced_length_mm <= lp:
        mn = mp
        regime = "plastic (L_b <= L_p)"
    elif unbraced_length_mm <= lr:
        mn = min(cb * (mp - (mp - mr) * (unbraced_length_mm - lp) / (lr - lp)), mp)
        regime = "inelastic LTB (L_p < L_b <= L_r)"
    else:
        # Elastic lateral-torsional buckling:
        # F_cr = C_b pi^2 E/(L_b/r_ts)^2 sqrt(1 + 0.078 (Jc/(S_x h_o)) (L_b/r_ts)^2)
        h_o = section.distance_between_flanges_mm
        cw = section.inertia_z_mm4 * h_o ** 2 / 4.0
        r_ts = sqrt(sqrt(section.inertia_z_mm4 * cw) / section.elastic_modulus_y_mm3)
        slenderness_ltb = unbraced_length_mm / r_ts
        fcr = cb * pi ** 2 * E_STEEL_MPA / slenderness_ltb ** 2 * sqrt(
            1.0 + 0.078 * (section.torsion_constant_mm4 / (section.elastic_modulus_y_mm3 * h_o))
            * slenderness_ltb ** 2)
        mn = min(fcr * section.elastic_modulus_y_mm3, mp)
        regime = "elastic LTB (L_b > L_r)"
    report.step("M_n", "عزم المقاومة الاسمي", regime,
                mn / 1e6, "kN.m", "ECP205.Lr",
                substitution=f"L_b = {unbraced_length_mm:g} mm, C_b = {cb:g}")
    capacity = PHI["flexure"] * mn
    report.step("phi_M_n", "عزم التصميم", "phi_b M_n, phi_b = 0.85",
                capacity / 1e6, "kN.m", "ECP205.phi")
    report.metrics.update({"Mp_kNm": mp / 1e6, "Mr_kNm": mr / 1e6, "Lp_mm": lp, "Lr_mm": lr,
                           "Mn_kNm": mn / 1e6, "phi_Mn_kNm": capacity / 1e6, "regime": regime})
    report.status = "failed" if report.errors else ("review_required" if report.findings else "checks_passed")
    return SteelCheckResult(report, capacity_kNm=capacity / 1e6, status=report.status)


def shear_capacity(section: ISection, material: SteelMaterial) -> SteelCheckResult:
    report = CalculationReport("مقاومة القص للجذع", "Steel web shear", "structure",
                               ("ECP 205-LRFD 2008",), scope_note="web shear yielding")
    aw = section.depth_mm * section.web_thickness_mm
    report.step("A_w", "مساحة القص", "A_w = d t_w (overall depth per ECP 205)",
                aw, "mm2", "ECP205.shear_area")
    vn = 0.6 * material.fy_mpa * aw
    capacity = PHI["shear"] * vn
    report.step("phi_V_n", "مقاومة القص", "phi_v 0.6 F_y A_w, phi_v = 0.90",
                capacity / 1e3, "kN", "ECP205.phi")
    ratio = section.web_depth_mm / section.web_thickness_mm
    # ECP 205 web shear limit in its own units: h/t_w <= 82/sqrt(F_y[t/cm2])
    limit_mm_ratio = 82.0 / sqrt(material.fy_tcm2)
    report.step("h/t_w", "نحافة الجذع", "h/t_w compared with 82/sqrt(F_y) [t/cm2 units]",
                ratio, "-", "ECP205.phi", substitution=f"limit = {limit_mm_ratio:.1f}")
    if ratio > limit_mm_ratio:
        report.finding("STEEL_WEB_SHEAR_BUCKLING", "review",
                       "h/t_w exceeds the shear-yielding limit: web shear buckling (stiffeners) governs and is not implemented")
    report.metrics.update({"A_w_mm2": aw, "capacity_kN": capacity / 1e3})
    report.status = "review_required" if report.findings else "checks_passed"
    return SteelCheckResult(report, capacity_kN=capacity / 1e3, status=report.status)


def beam_column_check(section: ISection, material: SteelMaterial, pu_kN: float,
                      mu_kNm: float, effective_length_mm: float, unbraced_length_mm: float,
                      *, cb: float = 1.0) -> SteelCheckResult:
    """Combined axial force and bending (AISC H1-1 interaction, as ECP 205 does)."""
    if pu_kN < 0:
        raise ValueError("use a positive compression demand; tension interaction is not implemented here")
    comp = compression_capacity(section, material, effective_length_mm)
    bend = flexure_capacity(section, material, unbraced_length_mm, cb=cb)
    pc = comp.capacity_kN or 0.0
    mc = bend.capacity_kNm or 0.0
    if pc <= 0 or mc <= 0:
        raise ValueError("zero capacity from the component checks")
    report = CalculationReport("تحقق عمود-كمرة", "Beam-column interaction", "structure",
                               ("ECP 205-LRFD 2008",), scope_note="AISC H1-1 interaction form")
    ratio_p = pu_kN / pc
    ratio_m = mu_kNm / mc
    report.step("Pu/phiPn", "نسبة الضغط", "P_u / phi_c P_n", ratio_p, "-", "ECP205.phi")
    report.step("Mu/phiMn", "نسبة الانحناء", "M_u / phi_b M_n", ratio_m, "-", "ECP205.phi")
    if ratio_p >= 0.2:
        value = ratio_p + 8.0 / 9.0 * ratio_m
        formula = "P_u/phiP_n + (8/9) M_u/phiM_n <= 1.0"
    else:
        value = ratio_p / 2.0 + ratio_m
        formula = "P_u/(2 phiP_n) + M_u/phiM_n <= 1.0"
    report.step("interaction", "معادلة التفاعل", formula, value, "-", "ECP205.phi")
    if value > 1.0:
        report.finding("STEEL_INTERACTION_EXCEEDED", "error",
                       f"interaction ratio {value:.3f} exceeds 1.0")
    report.metrics.update({"compression_capacity_kN": pc, "flexure_capacity_kNm": mc,
                           "interaction": value})
    report.status = "failed" if report.errors else "checks_passed"
    return SteelCheckResult(report, capacity_kN=pc, capacity_kNm=mc,
                            utilization=value, status=report.status)
