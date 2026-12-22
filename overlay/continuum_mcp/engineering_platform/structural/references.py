"""Reference registry for every code value used by the structural engines.

Why this file exists
--------------------
Amr's rule for this work: no number may appear in the code without the
equation it comes from and the clause/table it belongs to, written in the
comment and the docstring. This module is that record, machine-readable, so a
calculation report can print the exact clause behind each step.

Verification tiers, stated honestly
-----------------------------------
``primary_text``
    The value was read from the code's own text (or a translation of it) in
    this environment.
``secondary``
    The value was read from a teaching text, a university lecture, a published
    paper, or a professional tool that cites the clause. The clause number is
    recorded; the value still needs one check against the official HBRC text
    before a stamped design. Every secondary entry is listed again in
    README_AR.md under "needs the official code text".
``derived``
    The value follows from mechanics plus a cited design strength; the
    derivation is written in the entry itself.

A tier is never upgraded by repetition: two secondary sources that agree are
still secondary, and this registry says so.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class Reference:
    id: str
    code: str
    edition: str
    clause: str
    statement: str
    value: str
    tier: str
    source: str

    def __post_init__(self) -> None:
        if self.tier not in {"primary_text", "secondary", "derived"}:
            raise ValueError(f"reference {self.id}: unknown verification tier {self.tier!r}")
        if not self.id or not self.code or not self.statement:
            raise ValueError("a reference needs an id, a code and a statement")


# --------------------------------------------------------------------------
# ECP 203 — Egyptian Code for Design and Construction of Concrete Structures
# --------------------------------------------------------------------------

_ECP203 = "ECP 203"
_SRC_ECP203_FLEX = "https://archi-civil.com/tools/ecp203-flexure-eg (cites §4.2.1.1, §4.2.1.2)"
_SRC_ECP203_COL = "https://studylib.net/doc/28513235/1--design-of-short-columns (Zagazig Univ. lecture, ECP203/2020)"
_SRC_ECP203_SHEAR = "https://www.handsaxyz.com/2026/03/blog-post_81.html (Eq. 4-29..4-40, Table 4-3, ECP 203/2025)"
_SRC_ECP203_BEAM = "https://www.handsaxyz.com/2026/03/blog-post_84.html (§6-3, §4-2-2)"
_SRC_ECP203_ELPLA = ("https://geotecsoftware.com/jdownloads/Reinforced%20Concrete%20Design/"
                     "Reinforced%20Concrete%20Design.pdf (ELPLA, §11 ECP limit-state method)")

REFERENCES: dict[str, Reference] = {}


def _register(*items: Reference) -> None:
    for item in items:
        if item.id in REFERENCES:
            raise ValueError(f"duplicate reference id {item.id}")
        REFERENCES[item.id] = item


_register(
    Reference(
        "ECP203.4.2.1.1", _ECP203, "2020", "§4.2.1.1",
        "Design compressive strength of concrete in the equivalent rectangular stress block.",
        "f_cd = 0.67 f_cu / gamma_c, gamma_c = 1.5", "secondary", _SRC_ECP203_FLEX),
    Reference(
        "ECP203.4.2.1.2", _ECP203, "2020", "§4.2.1.2",
        "Design yield strength of reinforcement.",
        "f_yd = f_y / gamma_s, gamma_s = 1.15, E_s = 200 000 MPa", "secondary", _SRC_ECP203_FLEX),
    Reference(
        "ECP203.stress_block", _ECP203, "2020", "§4.2.1 (stress block figure)",
        "Equivalent rectangular stress block: uniform 0.67 f_cu/gamma_c over a depth a = 0.8 c.",
        "a = 0.8 c; block stress = 0.67 f_cu / gamma_c", "secondary", _SRC_ECP203_ELPLA),
    Reference(
        "ECP203.ecu", _ECP203, "2020", "§4.2.1 (strain diagram)",
        "Ultimate concrete compressive strain used with the stress block.",
        "epsilon_cu = 0.003", "secondary", _SRC_ECP203_ELPLA),
    Reference(
        "ECP203.xid_max", _ECP203, "2020", "§4.2.1 (max neutral axis, beta_max = 2/3)",
        "Maximum neutral-axis depth ratio for a singly reinforced section, so the section stays ductile.",
        "xi_max = beta_max / (1 + f_y / (gamma_s E_s epsilon_cu)), beta_max = 2/3",
        "secondary", _SRC_ECP203_ELPLA),
    Reference(
        "ECP203.6.3.1.1", _ECP203, "2020", "§6-3-1-1",
        "Minimum longitudinal reinforcement of a beam to prevent sudden failure.",
        "rho_min = max(0.225 sqrt(f_cu)/f_y , 1.1/f_y) on b*d", "secondary", _SRC_ECP203_BEAM),
    Reference(
        "ECP203.rho_max", _ECP203, "2020", "§4-2-2",
        "Maximum tensile reinforcement ratio of a beam section.",
        "rho_max <= 0.75 rho_balanced", "secondary", _SRC_ECP203_BEAM),
    Reference(
        "ECP203.shear.qcu_uncracked", _ECP203, "2020", "§4-2-2-4 Eq.[4-29]",
        "Concrete shear strength of an uncracked section (design by concrete alone).",
        "q_cu = 0.16 sqrt(f_cu / gamma_c)  [MPa]", "secondary", _SRC_ECP203_SHEAR),
    Reference(
        "ECP203.shear.qcu_cracked", _ECP203, "2020", "§4-2-2-4 Eq.[4-30]",
        "Concrete shear strength of a cracked section (residual after diagonal cracking).",
        "q_cu = 0.12 sqrt(f_cu / gamma_c)  [MPa]", "secondary", _SRC_ECP203_SHEAR),
    Reference(
        "ECP203.shear.qumax", _ECP203, "2020", "§4-2-2-4 Table (4-3)",
        "Absolute maximum design shear stress; above it the section must be enlarged.",
        "f_cu 20/25/30/35/40/50/60 -> q_umax 2.56/2.86/3.13/3.38/3.60/4.04/4.40 MPa",
        "secondary", _SRC_ECP203_SHEAR),
    Reference(
        "ECP203.shear.axial", _ECP203, "2020", "§4-2-2-4 Eq.[4-31],[4-32]",
        "Modification of concrete shear strength by axial force.",
        "compression delta_c = 1 + 0.07 (P_u/A_c) <= 1.50 ; tension delta_c = 1 - 0.3 (P_u/A_c)",
        "secondary", _SRC_ECP203_SHEAR),
    Reference(
        "ECP203.shear.steel", _ECP203, "2020", "§4-2-2-4 Eq.[4-33],[4-34]",
        "Web reinforcement carries the shear stress above the cracked concrete strength.",
        "q_su = q_u - q_cu(cracked) ; mu_st = A_st/(b s) = q_su/(f_y/gamma_s)",
        "secondary", _SRC_ECP203_SHEAR),
    Reference(
        "ECP203.shear.min", _ECP203, "2020", "§4-2-2-4-6 Eq.[4-40]",
        "Minimum web reinforcement and spacing limits.",
        "mu_min = 0.4/f_y >= 0.15% (plain bars) / 0.10% (high-strength) ; s <= min(200 mm, d)",
        "secondary", _SRC_ECP203_SHEAR),
    Reference(
        "ECP203.shear.edition2007", _ECP203, "2007", "§4-2-2-4 (2007 edition)",
        "Older Egyptian shear model kept selectable for existing designs.",
        "q_cu = 0.24 sqrt(f_cu/gamma_c) ; q_s = q_u - 0.5 q_cu", "secondary",
        "Ghoneim & El-Mihilmy, Design of RC Structures Vol.1 (ECP 203 edition), worked example"),
    Reference(
        "ECP203.column.axial", _ECP203, "2020", "§6-2-1-4",
        "Maximum axial resistance of a tied rectangular column (10 % reduction for minimum eccentricity).",
        "P_u = 0.35 f_cu (A_c - A_sc) + 0.67 f_y A_sc", "secondary", _SRC_ECP203_COL),
    Reference(
        "ECP203.column.axial_derivation", _ECP203, "2020", "§6-2-1-4",
        "Derivation of the 0.35/0.67 coefficients used above.",
        "0.67 f_cu/gamma_c(1.75) + f_y/gamma_s(1.34) -> 0.383 f_cu A_c + 0.75 f_y A_s, then x 0.9",
        "secondary", _SRC_ECP203_COL),
    Reference(
        "ECP203.column.e_min", _ECP203, "2020", "§6-2-1 (minimum eccentricity)",
        "Minimum design eccentricity of an axially loaded column.",
        "e_min = max(0.05 t, 20 mm)", "secondary", _SRC_ECP203_COL),
    Reference(
        "ECP203.column.rho", _ECP203, "2020", "§6-4-2",
        "Longitudinal reinforcement limits of a column.",
        "A_s,min = 0.8 % of required concrete area ; A_s,max = 4 % (interior), 5 % (edge), 6 % (corner)",
        "secondary", "https://www.handsaxyz.com/2026/03/ecp-203-2025.html (§6-4-2)"),
    Reference(
        "ECP203.column.ties", _ECP203, "2020", "§6-4-4",
        "Tie diameter and spacing of a tied column.",
        "phi_tie >= max(8 mm, phi_long/4) ; s <= min(200 mm, 15 phi_long,min)", "secondary",
        "https://www.handsaxyz.com/2026/03/ecp-203-2025.html (§6-4-4)"),
    Reference(
        "ECP203.column.min_dim", _ECP203, "2020", "§6-4",
        "Column geometry limits: smallest dimension and the wall transition.",
        "b >= 200 mm ; t <= 5 b otherwise design as a wall ; clear bar spacing <= 250 mm",
        "secondary", _SRC_ECP203_COL),
    Reference(
        "ECP203.cover", _ECP203, "2020", "§9 (nominal cover, normal exposure)",
        "Nominal concrete cover for beams and columns in normal exposure.",
        "cover = 25 mm (beams/columns), 15-20 mm (slabs)", "secondary",
        "https://www.handsaxyz.com/2026/03/ecp-203-2025.html (field guide, §9)"),
    Reference(
        "ECP203.bond", _ECP203, "2020", "§4-2-5 / §9 (bond and anchorage)",
        "Anchorage length from bond equilibrium: A_s f_yd = perimeter x L_d x f_b.",
        "L_d = f_yd phi / (4 f_b) ; f_b default 0.6 sqrt(f_cu/gamma_c) [SECONDARY - verify]",
        "secondary", "equilibrium form; bond-stress coefficient not yet confirmed against the code text"),
    Reference(
        "ECP203.bar_spacing", _ECP203, "2020", "§4-2-2 (bar spacing)",
        "Clear distance between parallel bars in a layer.",
        "clear spacing >= max(phi, 25 mm, 4/3 aggregate size)", "secondary", _SRC_ECP203_BEAM),
)

# --------------------------------------------------------------------------
# ECP 201 — Egyptian Code for Loads and Forces
# --------------------------------------------------------------------------

_SRC_ECP201_COMBOS = ("https://feng.stafpu.bu.edu.eg/Civil%20Engineering/2478/crs-18926/Lecture%201.pdf "
                      "(Banha University, Structural Loads, ECP 201 combinations)")

_register(
    Reference(
        "ECP201.combos.ultimate", "ECP 201", "2012", "§2 (ultimate load combinations)",
        "Ultimate load combinations for buildings.",
        "1.4D+1.6L ; 1.12D+1.28L+-1.12T ; 1.4D+-1.4T ; 1.4D+1.6L+1.6E ; "
        "1.12D+1.28L+-1.28W ; 1.12D+aL+-1.0S ; 0.9D+1.6E ; 0.9D+-1.3W ; 0.9D+-1.0S",
        "secondary", _SRC_ECP201_COMBOS),
    Reference(
        "ECP201.combos.service", "ECP 201", "2012", "§2 (service load combinations)",
        "Service (working) load combinations, including the 25 % increase in allowable soil bearing.",
        "D+L ; D+L+-W ; D+0.833aL+-0.714S ; 0.9D+-1.0W ; 0.9D+-0.714S",
        "secondary", _SRC_ECP201_COMBOS),
    Reference(
        "ECP201.symbols", "ECP 201", "2012", "§2 (symbols)",
        "Load symbols used by the combination sets.",
        "D dead, L live, W wind, S earthquake, E soil/water lateral pressure, T temperature/shrinkage/creep/settlement",
        "secondary", _SRC_ECP201_COMBOS),
    Reference(
        "ECP201.wind.pressure", "ECP 201", "2012", "§7.4",
        "Basic wind pressure from the basic wind speed, terrain factor and structure factor.",
        "q = 0.5 rho V^2 k Cs, rho = 1.25 kg/m3, V = 3-s gust at 10 m, 50-year return",
        "secondary", "https://www.qikanchina.com/thesis/view/7017236 (ECP 201-2012 §7.1.3, §7.3.1, §7.4)"),
    Reference(
        "ECP201.wind.terrain", "ECP 201", "2012", "Table 7-2",
        "Terrain factor k for open flat ground and slopes.",
        "flat/<5% -> 1.0 ; 5-10% -> 1.2 ; 10-15% -> 1.4 ; 15-20% -> 1.6 ; >20% -> 1.8 ; hills 1.0 ; cliff mid-height 1.8",
        "secondary", "https://www.qikanchina.com/thesis/view/7017236 (ECP 201-2012 Table 7-2)"),
    Reference(
        "ECP201.seismic.spectrum", "ECP 201", "2012", "§8 (equivalent static, response spectrum)",
        "Base shear from the design spectrum at the fundamental period, EC8-shaped spectrum.",
        "F_b = S_d(T1) W / g ; T1 = C_t H^0.75, C_t = 0.075", "secondary",
        "https://www.mdpi.com/2075-5309/16/23/4719 (ECP 201 adopts the EC8 framework, C_t = 0.075, exponent 3/4)"),
    Reference(
        "ECP201.seismic.zones", "ECP 201", "2012", "§8-4-1 (seismic zoning map)",
        "Egypt is divided into five seismic zones; the design ground acceleration a_g comes from the map.",
        "a_g supplied per site from the ECP 201 zone map (not embedded here, see gap list)", "secondary",
        "https://link.springer.com/article/10.1186/2008-6695-5-20 (ECP 201 §8-4-1, five zones)"),
)

# --------------------------------------------------------------------------
# ECP 205 — Egyptian Code for Steel Construction (LRFD)
# --------------------------------------------------------------------------

_SRC_ECP205 = ("https://githubhelp.com/ahmedalisteel-star/ecp205-lrfd (pure-Python ECP 205-LRFD implementation; "
               "reproduces the code's dimensional constants and resistance factors)")

_register(
    Reference(
        "ECP205.materials", "ECP 205", "2008 (LRFD)", "Table 1.1",
        "Steel grades: yield and ultimate strength.",
        "St 37: F_y = 240, F_u = 370 MPa ; St 44: 280/440 ; St 52: 360/520", "secondary", _SRC_ECP205),
    Reference(
        "ECP205.phi", "ECP 205", "2008 (LRFD)", "§1.5 (resistance factors)",
        "Resistance factors by limit state.",
        "phi_compression = 0.80 ; phi_flexure = 0.85 ; phi_web_local_yielding = 0.95", "secondary", _SRC_ECP205),
    Reference(
        "ECP205.units", "ECP 205", "2008 (LRFD)", "§1 (notation)",
        "The code's dimensional constants are valid only in ton, centimetre, t/cm2.",
        "conversion: F[t/cm2] = F[MPa] x 0.0101972 ; L[cm] = L[mm]/10", "secondary", _SRC_ECP205),
    Reference(
        "ECP205.Lp", "ECP 205", "2008 (LRFD)", "§5 (lateral-torsional buckling, compact limit)",
        "Unbraced length below which the full plastic moment can be reached.",
        "L_p = 80 r_y / sqrt(F_y)  [cm, t/cm2]", "secondary", _SRC_ECP205),
    Reference(
        "ECP205.Mr", "ECP 205", "2008 (LRFD)", "§5",
        "Moment at the inelastic lateral-torsional buckling limit.",
        "M_r = 0.75 F_y S_x", "secondary", _SRC_ECP205),
    Reference(
        "ECP205.shear_area", "ECP 205", "2008 (LRFD)", "§5 (web shear)",
        "Shear area of a rolled I-section in ECP 205.",
        "A_w = d t_w (overall depth, not clear web depth)", "secondary", _SRC_ECP205),
    Reference(
        "ECP205.Lr", "ECP 205", "2008 (LRFD)", "§5",
        "Elastic lateral-torsional buckling limit (long unbraced length).",
        "L_r = 1.95 r_ts (E/0.7F_y) sqrt(Jc/(S_x h_o) + sqrt((Jc/(S_x h_o))^2 + 6.76 (0.7F_y/E)^2)) "
        "[AISC-LRFD form; ECP 205 follows AISC - value to confirm]", "secondary", _SRC_ECP205),
)

# NFPA 13 / NFPA 20, ASHRAE and IEC 60364 references live in the MEP package:
# continuum_mcp.engineering_platform.mep.references. Each discipline owns its own
# code list so neither package silently inherits the other's assumptions.


def reference(ref_id: str) -> Reference:
    try:
        return REFERENCES[ref_id]
    except KeyError as exc:
        raise KeyError(f"unknown reference id: {ref_id}") from exc


def by_tier(tier: str) -> tuple[Reference, ...]:
    return tuple(r for r in REFERENCES.values() if r.tier == tier)


def summary() -> Mapping[str, int]:
    counts: dict[str, int] = {}
    for ref in REFERENCES.values():
        counts[ref.tier] = counts.get(ref.tier, 0) + 1
    return counts
