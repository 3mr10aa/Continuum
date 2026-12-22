"""Reference registry for the MEP engines.

Same contract as the structural registry: every constant the code uses is
recorded with its clause, its value, the source it was read from, and a
verification tier. ``secondary`` means a published source that cites the clause
was read here, and the official standard text still needs one check before a
stamped design. Those are listed again in README_AR.md.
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


REFERENCES: dict[str, Reference] = {}


def _register(*items: Reference) -> None:
    for item in items:
        if item.id in REFERENCES:
            raise ValueError(f"duplicate reference id {item.id}")
        REFERENCES[item.id] = item


# ---------------------------------------------------------------- NFPA 13 ---
_register(
    Reference(
        "NFPA13.density_area", "NFPA 13", "2025", "Table 19.2.3.1.1 / 19.2.3.1.2",
        "Design density, design area, hose allowance and water supply duration by hazard class.",
        "LH 4.1 mm/min over 140 m2, hose 380 L/min, 30 min ; OH1 6.1/140, hose 946 L/min, 60-90 min ; "
        "OH2 8.1/140, hose 946 L/min ; EH1 12.2/232, hose 1893 L/min",
        "secondary", "https://selvi.org/en/blog/data/nfpa-13-light-hazard ; "
                     "https://tools.mepbase.com/sprinkler-density-calculator"),
    Reference(
        "NFPA13.spacing", "NFPA 13", "2019", "§8.5.1, Tables 8.5.2.1 / 10.2.4.2.1",
        "Maximum protection area per sprinkler and maximum spacing of standard spray sprinklers.",
        "LH 20.9 m2 (225 ft2) and 4.6 m (15 ft) ; OH 12.1 m2 (130 ft2) and 4.6 m ; "
        "minimum spacing between sprinklers 1.8 m (6 ft)",
        "secondary", "https://www.callout.app/codes/nfpa-13-2019-8-5-1"),
    Reference(
        "NFPA13.hazen_williams_si", "NFPA 13 / Hazen-Williams", "2019", "§28.2.2.1 (SI form)",
        "Friction loss in sprinkler piping.",
        "h_f = 10.67 Q^1.852 / (C^1.852 D^4.871) per metre of pipe, Q in m3/s, D in m "
        "(imperial form: p = 4.52 Q^1.85/(C^1.85 d^4.87) psi/ft, gpm, in)",
        "secondary", "https://risersheet.com/guides/hydraulic-calc-worked-example"),
    Reference(
        "NFPA13.c_factor", "NFPA 13", "2019", "Table 28.2.4.8.1",
        "Hazen-Williams C factor by pipe material and system type.",
        "black steel wet 120, black steel dry 100, galvanised wet 120, copper 150, CPVC 150",
        "secondary", "https://risersheet.com/tools/nfpa-13-cheat-sheet"),
    Reference(
        "NFPA13.k_factor", "NFPA 13", "2019", "§28.1 (sprinkler discharge)",
        "Sprinkler discharge from its K factor and the pressure at the head.",
        "Q = K sqrt(P) ; velocity V = 0.4085 Q/d^2 [ft/s, gpm, in]",
        "secondary", "https://risersheet.com/tools/nfpa-13-cheat-sheet"),
    Reference(
        "NFPA13.elevation", "NFPA 13", "2019", "§28.2.2.2",
        "Elevation pressure in a sprinkler calculation.",
        "p_e = 0.433 psi/ft = 9.81 kPa/m", "secondary",
        "https://risersheet.com/guides/hydraulic-calc-worked-example"),
    Reference(
        "NFPA13.balance", "NFPA 13", "2019", "§28 (hydraulic calculation procedure)",
        "Every sprinkler in the design area discharges its required flow; the calculation iterates "
        "because upstream pressure raises the discharge of each head.",
        "iterate q = K sqrt(P) until the flows and the pressures are consistent", "secondary",
        "NFPA 13 handbook, step-by-step hydraulic calculation supplement"),
)

# ---------------------------------------------------------------- NFPA 20 ---
_register(
    Reference(
        "NFPA20.pump", "NFPA 20", "2019", "§4.6 (centrifugal fire pump performance)",
        "Acceptable fire pump performance envelope.",
        ">= 150 % of rated flow at >= 65 % of rated head ; shut-off (churn) <= 140 % of rated head",
        "secondary", "https://www.pumpsandsystems.com/article/understanding-basics-fire-pumps/"),
    Reference(
        "NFPA20.supply", "NFPA 20", "2019", "§4.6.5.1",
        "The water supply is evaluated at 150 % of the pump rated capacity.",
        "supply must deliver 150 % of rated flow", "secondary",
        "https://www.edufire.ir/storage/Library/ETFA-ABI/NFPA/NFPA%2020-2025.pdf"),
)

# --------------------------------------------------------------- ASHRAE -----
_register(
    Reference(
        "ASHRAE.psychro", "ASHRAE Handbook", "Fundamentals 2021", "Ch. 1 Eq. 5-6",
        "Saturation pressure of water vapour over ice (-100..0 C) and over liquid water (0..200 C).",
        "ln(p_ws) = C1/T + C2 + C3 T + C4 T^2 + C5 T^3 + C6 T^4 + C7 ln T, T in K",
        "secondary", "ASHRAE Fundamentals Ch.1 psychrometrics (Hyland-Wexler coefficients)"),
    Reference(
        "ASHRAE.sensible_latent", "ASHRAE Handbook", "Fundamentals 2021", "Ch. 1 (airflow equations)",
        "Sensible and latent heat carried by an air flow at standard air.",
        "q_s = 1.23 Q(L/s) dT [W] ; q_l = 3010 Q(L/s) dW [W] ; q_t = 1.2 Q(L/s) dh [W]",
        "secondary", "https://ibse.hk/SBS5225/SBS5225_1718_05-load.pdf ; "
                     "https://handbook.ashrae.org/Handbooks/F25/SI/F25_Ch18/"),
    Reference(
        "ASHRAE.cooling_load", "ASHRAE Handbook", "Fundamentals 2021", "Ch. 18",
        "Cooling load components: conduction, solar, people, lighting, equipment, infiltration and ventilation.",
        "U A dT ; solar aperture gain = SHGC x irradiance x area ; people/lighting/equipment with "
        "radiant fraction and cooling load factor", "secondary",
        "https://handbook.ashrae.org/Handbooks/F25/SI/F25_Ch18/f25_ch18_si.aspx"),
    Reference(
        "ASHRAE.duct_friction", "ASHRAE Handbook", "Fundamentals 2021", "Ch. 21",
        "Duct friction loss with the Darcy equation and the Colebrook friction factor.",
        "dp = f (L/D_h)(rho V^2/2) ; 1/sqrt(f) = -2 log10(e/(3.7 D_h) + 2.51/(Re sqrt(f)))",
        "secondary", "ASHRAE Fundamentals Ch.21 (Duct Design)"),
    Reference(
        "ASHRAE.duct_sizing", "ASHRAE / SMACNA", "Fundamentals 2021", "Ch. 21 (equal friction)",
        "Equal-friction design rate and velocity limits for low-velocity comfort systems.",
        "0.8-1.0 Pa/m ; supply main 6-9 m/s, branch 4-6 m/s, near diffusers 2.5-4 m/s",
        "secondary", "https://www.engineeringtoolbox.com/equal-friction-method-d_1028.html"),
    Reference(
        "ASHRAE.equivalent_diameter", "ASHRAE Handbook", "Fundamentals 2021", "Ch. 21 (Huebscher)",
        "Equivalent circular diameter of a rectangular duct.",
        "D_eq = 1.30 (a b)^0.625/(a + b)^0.25", "secondary", "ASHRAE Fundamentals Ch.21"),
)

# ------------------------------------------------------------- IEC 60364 ----
_register(
    Reference(
        "IEC60364.ampacity", "IEC 60364-5-52", "2009",
        "Table B.52.4 (method C, PVC, 3 loaded conductors, 30 C ambient)",
        "Tabulated current-carrying capacity, copper conductor, clipped direct.",
        "1.5/2.5/4/6/10/16/25/35/50/70/95/120/150/185/240/300 mm2 -> "
        "17.5/24/32/41/57/76/96/119/144/184/223/259/299/341/403/464 A",
        "secondary", "https://lu.ca/calc/wire/ (reproduces IEC 60364-5-52 Table B.52.4)"),
    Reference(
        "IEC60364.ambient", "IEC 60364-5-52", "2009", "Table B.52.14 (PVC in air, 30 C base)",
        "Ambient temperature correction factor.",
        "10 C 1.22 ; 15 1.17 ; 20 1.12 ; 25 1.06 ; 30 1.00 ; 35 0.94 ; 40 0.87 ; 45 0.79 ; "
        "50 0.71 ; 55 0.61 ; 60 0.50", "secondary", "IEC 60364-5-52 Annex B, Table B.52.14"),
    Reference(
        "IEC60364.grouping", "IEC 60364-5-52", "2009", "Table B.52.17 (bunched in air, item 1)",
        "Grouping correction factor for circuits bunched together.",
        "1:1.00 ; 2:0.80 ; 3:0.70 ; 4:0.65 ; 5:0.60 ; 6:0.57 ; 7:0.54 ; 8:0.52 ; 9:0.50 ; "
        "12:0.45 ; 16:0.41 ; 20:0.38", "secondary", "IEC 60364-5-52 Annex B, Table B.52.17"),
    Reference(
        "IEC60364.design_current", "IEC 60364-5-52", "2009", "§523",
        "Corrected cable capacity must not be less than the design current.",
        "I_z = I_t Ca Cg Cs >= I_B", "secondary", "https://ieccalc.com/standards/iec-60364-5-52/"),
    Reference(
        "IEC60364.voltage_drop", "IEC 60364-5-52", "2009", "§525 and Annex G",
        "Voltage drop of a circuit.",
        "u = b (rho1 L/S cos(phi) + lambda L sin(phi)) I_B ; b = 1 three-phase, 2 single-phase ; "
        "rho1 = 0.0225 ohm.mm2/m (Cu), lambda = 0.08 mOhm/m",
        "secondary", "https://ieccalc.com/standards/iec-60364-5-52/"),
    Reference(
        "IEC60364.vd_limit", "IEC 60364-5-52", "2009", "Table G.52.1",
        "Maximum voltage drop between the origin of the installation and any load point.",
        "public LV supply: 3 % lighting, 5 % other ; private LV supply: 6 % / 8 %",
        "secondary", "https://www.electrical-installation.org/enwiki/Maximum_voltage_drop_limit"),
    Reference(
        "IEC60364.protection", "IEC 60364-4-43", "2008", "§433.1",
        "Coordination of a protective device with the conductor it protects.",
        "I_B <= I_n <= I_z ; I_2 <= 1.45 I_z", "secondary",
        "IEC 60364-4-43 §433.1 (overcurrent protection of conductors)"),
    Reference(
        "IEC60364.thermal", "IEC 60364-4-43", "2008", "§434.5.2",
        "Short-circuit thermal withstand of a conductor.",
        "k^2 S^2 >= I^2 t ; k = 115 for PVC copper, 143 for XLPE copper",
        "secondary", "IEC 60364-4-43 §434.5.2 and Table 43.1"),
    Reference(
        "NEC.lighting_demand", "NEC", "2020", "Table 220.42",
        "Lighting load demand factors for dwellings and similar occupancies.",
        "first 3 kVA 100 % ; 3-120 kVA 35 % ; remainder 25 %", "secondary",
        "NFPA 70 (NEC) Table 220.42"),
)


def reference(ref_id: str) -> Reference:
    try:
        return REFERENCES[ref_id]
    except KeyError as exc:
        raise KeyError(f"unknown reference id: {ref_id}") from exc


# The calculation report validates clause ids; register this discipline's list.
from ..structural.report import register_reference_resolver as _register_resolver  # noqa: E402
_register_resolver(reference)


def by_tier(tier: str) -> tuple[Reference, ...]:
    return tuple(r for r in REFERENCES.values() if r.tier == tier)


def summary() -> Mapping[str, int]:
    counts: dict[str, int] = {}
    for ref in REFERENCES.values():
        counts[ref.tier] = counts.get(ref.tier, 0) + 1
    return counts
