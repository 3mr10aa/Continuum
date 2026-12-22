"""Load cases, ECP 201 load combinations, wind pressure and seismic base shear.

The combination set is the one printed in ECP 201 chapter 2 (ultimate and
service), with the sign-variable combinations generated in both directions
because the governing case is often the one with the wind or seismic effect
reversed. Every template keeps the clause reference it came from, and a
combination is only produced when all the load kinds it needs exist, so a
dead+live building never silently gets a wind factor of zero.

Honest gap, stated up front: the *magnitude* inputs that ECP 201 takes from
maps and tables (basic wind speed for the site, the seismic zone's design
ground acceleration, external pressure coefficients) are not embedded here.
They are inputs with their clause named, because inventing a zone table would
be a fake number. See README_AR.md.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite, sqrt
from typing import Iterable, Mapping, Sequence

from .references import reference

LOAD_KINDS = ("dead", "live", "wind", "seismic", "soil", "temperature")
LIMIT_STATES = ("ultimate", "service")


@dataclass(frozen=True)
class LoadCase:
    id: str
    kind: str
    description: str = ""
    gamma_f: float = 1.0

    def __post_init__(self) -> None:
        if not self.id.strip():
            raise ValueError("a load case needs an id")
        if self.kind not in LOAD_KINDS:
            raise ValueError(f"load case {self.id}: unknown kind {self.kind!r}; expected one of {LOAD_KINDS}")
        if not isfinite(self.gamma_f) or self.gamma_f <= 0.0:
            raise ValueError(f"load case {self.id}: gamma_f must be finite and positive")


@dataclass(frozen=True)
class Combination:
    id: str
    limit_state: str
    factors: Mapping[str, float]
    source: str
    note: str = ""

    def __post_init__(self) -> None:
        if self.limit_state not in LIMIT_STATES:
            raise ValueError(f"combination {self.id}: unknown limit state {self.limit_state!r}")
        if not self.factors:
            raise ValueError(f"combination {self.id}: no load factors")
        if any(not isfinite(v) for v in self.factors.values()):
            raise ValueError(f"combination {self.id}: non-finite factor")
        reference(self.source)

    def describe(self) -> str:
        parts = [f"{value:g} x {case}" for case, value in self.factors.items()]
        return " + ".join(parts)


# kind, factor, sign-variable
_TEMPLATES: tuple[tuple[str, str, str, tuple[tuple[str, float, bool], ...]], ...] = (
    ("U1", "ultimate", "ECP201.combos.ultimate",
     (("dead", 1.4, False), ("live", 1.6, False))),
    ("U2", "ultimate", "ECP201.combos.ultimate",
     (("dead", 1.12, False), ("live", 1.28, False), ("temperature", 1.12, True))),
    ("U3", "ultimate", "ECP201.combos.ultimate",
     (("dead", 1.4, False), ("temperature", 1.4, True))),
    ("U4", "ultimate", "ECP201.combos.ultimate",
     (("dead", 1.4, False), ("live", 1.6, False), ("soil", 1.6, False))),
    ("U5", "ultimate", "ECP201.combos.ultimate",
     (("dead", 1.12, False), ("live", 1.28, False), ("wind", 1.28, True))),
    ("U6", "ultimate", "ECP201.combos.ultimate",
     (("dead", 1.12, False), ("live", "alpha", False), ("seismic", 1.0, True))),
    ("U7", "ultimate", "ECP201.combos.ultimate",
     (("dead", 0.9, False), ("soil", 1.6, False))),
    ("U8", "ultimate", "ECP201.combos.ultimate",
     (("dead", 0.9, False), ("wind", 1.3, True))),
    ("U9", "ultimate", "ECP201.combos.ultimate",
     (("dead", 0.9, False), ("seismic", 1.0, True))),
    ("S1", "service", "ECP201.combos.service",
     (("dead", 1.0, False), ("live", 1.0, False))),
    ("S2", "service", "ECP201.combos.service",
     (("dead", 1.0, False), ("live", 1.0, False), ("wind", 1.0, True))),
    ("S3", "service", "ECP201.combos.service",
     (("dead", 1.0, False), ("live", "0.833alpha", False), ("seismic", 0.714, True))),
    ("S4", "service", "ECP201.combos.service",
     (("dead", 0.9, False), ("wind", 1.0, True))),
    ("S5", "service", "ECP201.combos.service",
     (("dead", 0.9, False), ("seismic", 0.714, True))),
)


def ecp201_combinations(cases: Sequence[LoadCase], *, limit_state: str = "both",
                        alpha_live_for_seismic: float = 0.5) -> list[Combination]:
    """Generate the ECP 201 combination set for the load kinds actually present."""
    if limit_state not in ("both",) + LIMIT_STATES:
        raise ValueError("limit_state must be 'ultimate', 'service' or 'both'")
    if not 0.0 <= alpha_live_for_seismic <= 1.0:
        raise ValueError("alpha for the seismic combination must lie in [0, 1]")
    by_kind: dict[str, list[LoadCase]] = {}
    for case in cases:
        by_kind.setdefault(case.kind, []).append(case)
    if "dead" not in by_kind:
        raise ValueError("ECP 201 combinations require at least one dead load case")

    out: list[Combination] = []
    for template_id, state, source, entries in _TEMPLATES:
        if limit_state != "both" and state != limit_state:
            continue
        kinds = [kind for kind, _, _ in entries]
        if any(kind not in by_kind for kind in kinds):
            continue
        variants = [1.0]
        if any(variable for _, _, variable in entries):
            variants = [1.0, -1.0]
        for sign in variants:
            factors: dict[str, float] = {}
            for kind, factor, variable in entries:
                if factor == "alpha":
                    value = alpha_live_for_seismic
                elif factor == "0.833alpha":
                    value = 0.833 * alpha_live_for_seismic
                else:
                    value = float(factor)
                for case in by_kind[kind]:
                    factors[case.id] = (sign * value if variable else value) * case.gamma_f
            suffix = "" if len(variants) == 1 else ("+", "-")[0 if sign > 0 else 1]
            out.append(Combination(f"{template_id}{suffix}", state, factors, source,
                                   "sign of the lateral/temperature case reversed"
                                   if len(variants) == 2 else ""))
    if not out:
        raise ValueError("no ECP 201 combination could be formed from the supplied load cases")
    return out


def combine_results(combinations: Iterable[Combination],
                    case_results: Mapping[str, Mapping[str, float]]) -> dict[str, dict[str, float]]:
    """Superpose linear case results into each combination (same response keys)."""
    combined: dict[str, dict[str, float]] = {}
    for combo in combinations:
        missing = [case for case in combo.factors if case not in case_results]
        if missing:
            raise KeyError(f"combination {combo.id} needs results for load cases {missing}")
        total: dict[str, float] = {}
        for case_id, factor in combo.factors.items():
            for key, value in case_results[case_id].items():
                if not isfinite(value):
                    raise ValueError(f"load case {case_id} response {key} is not finite")
                total[key] = total.get(key, 0.0) + factor * value
        combined[combo.id] = total
    return combined


@dataclass(frozen=True)
class ResponseEnvelope:
    key: str
    maximum: float
    maximum_combination: str
    minimum: float
    minimum_combination: str

    def governing(self) -> tuple[float, str]:
        return (self.maximum, self.maximum_combination) if abs(self.maximum) >= abs(self.minimum) \
            else (self.minimum, self.minimum_combination)


def envelope(combined: Mapping[str, Mapping[str, float]]) -> dict[str, ResponseEnvelope]:
    """Max/min of every response over all combinations, with the governing combination id."""
    if not combined:
        raise ValueError("envelope needs at least one combination result")
    keys: set[str] = set()
    for values in combined.values():
        keys.update(values)
    out: dict[str, ResponseEnvelope] = {}
    for key in sorted(keys):
        best_max = best_min = None
        max_id = min_id = ""
        for combo_id, values in combined.items():
            if key not in values:
                raise KeyError(f"combination {combo_id} has no response {key!r}")
            value = values[key]
            if best_max is None or value > best_max:
                best_max, max_id = value, combo_id
            if best_min is None or value < best_min:
                best_min, min_id = value, combo_id
        out[key] = ResponseEnvelope(key, float(best_max), max_id, float(best_min), min_id)
    return out


# ------------------------------------------------------------------- wind ---

@dataclass(frozen=True)
class WindParameters:
    basic_wind_speed_ms: float
    terrain_factor: float = 1.0
    structure_factor: float = 1.0
    air_density: float = 1.25
    external_pressure_coefficient: float = 0.8
    internal_pressure_coefficient: float = 0.0

    def __post_init__(self) -> None:
        for name, value in (("basic_wind_speed_ms", self.basic_wind_speed_ms),
                            ("terrain_factor", self.terrain_factor),
                            ("structure_factor", self.structure_factor),
                            ("air_density", self.air_density)):
            if not isfinite(value) or value <= 0.0:
                raise ValueError(f"wind parameter {name} must be finite and positive")
        for name, value in (("external_pressure_coefficient", self.external_pressure_coefficient),
                            ("internal_pressure_coefficient", self.internal_pressure_coefficient)):
            if not isfinite(value):
                raise ValueError(f"wind parameter {name} must be finite")


@dataclass(frozen=True)
class WindPressure:
    basic_pressure_pa: float
    design_pressure_pa: float
    external_pressure_pa: float
    internal_pressure_pa: float
    net_pressure_pa: float


def terrain_factor(slope_percent: float | None = None, *, hill: bool = False,
                   cliff_mid_height: bool = False) -> float:
    """ECP 201 Table 7-2 terrain factor."""
    if cliff_mid_height:
        return 1.8
    if hill:
        return 1.0
    if slope_percent is None:
        return 1.0
    if not isfinite(slope_percent):
        raise ValueError("slope must be finite")
    if slope_percent < 5.0:
        return 1.0
    if slope_percent <= 10.0:
        return 1.2
    if slope_percent <= 15.0:
        return 1.4
    if slope_percent <= 20.0:
        return 1.6
    return 1.8


def wind_pressure(params: WindParameters) -> WindPressure:
    """q0 = 0.5 rho V^2 ; q = q0 k Cs ; p = q C (ECP 201 §7.4)."""
    q0 = 0.5 * params.air_density * params.basic_wind_speed_ms ** 2
    q = q0 * params.terrain_factor * params.structure_factor
    pe = q * params.external_pressure_coefficient
    pi = q * params.internal_pressure_coefficient
    return WindPressure(q0, q, pe, pi, pe - pi)


# ---------------------------------------------------------------- seismic ---

@dataclass(frozen=True)
class SeismicParameters:
    """ECP 201 §8 equivalent static input.

    ``design_ground_acceleration_g`` is read by the engineer from the ECP 201
    seismic zone map for the site; it is deliberately not embedded here.
    The spectrum shape constants default to the EC8 Type 1 values that ECP 201
    follows, and are exposed so a confirmed ECP table can replace them.
    """

    design_ground_acceleration_g: float
    soil_factor: float = 1.15
    behaviour_factor: float = 5.0
    importance_factor: float = 1.0
    damping_correction: float = 1.0
    tb: float = 0.20
    tc: float = 0.60
    td: float = 2.0
    ct: float = 0.075

    def __post_init__(self) -> None:
        if not isfinite(self.design_ground_acceleration_g) or self.design_ground_acceleration_g <= 0:
            raise ValueError("design ground acceleration must be finite and positive")
        if not isfinite(self.soil_factor) or self.soil_factor <= 0:
            raise ValueError("soil factor must be finite and positive")
        if not isfinite(self.behaviour_factor) or self.behaviour_factor <= 0:
            raise ValueError("behaviour factor must be finite and positive")
        if not isfinite(self.importance_factor) or self.importance_factor <= 0:
            raise ValueError("importance factor must be finite and positive")
        if not (0.0 < self.tb <= self.tc <= self.td):
            raise ValueError("spectrum corner periods must satisfy 0 < Tb <= Tc <= Td")


def spectral_acceleration(period_s: float, params: SeismicParameters) -> float:
    """Elastic spectral acceleration in g (ECP 201 §8, EC8 Type 1 shape)."""
    if not isfinite(period_s) or period_s < 0.0:
        raise ValueError("period must be finite and non-negative")
    ag, s, eta = params.design_ground_acceleration_g, params.soil_factor, params.damping_correction
    if period_s < params.tb:
        return ag * s * (1.0 + (period_s / params.tb) * (2.5 * eta - 1.0))
    if period_s <= params.tc:
        return ag * s * 2.5 * eta
    if period_s <= params.td:
        return ag * s * 2.5 * eta * (params.tc / period_s)
    return ag * s * 2.5 * eta * (params.tc * params.td / (period_s ** 2))


def design_spectral_acceleration(period_s: float, params: SeismicParameters) -> float:
    """Design ordinate in g: elastic spectrum reduced by the behaviour factor."""
    return spectral_acceleration(period_s, params) * params.importance_factor / params.behaviour_factor


def fundamental_period(height_m: float, ct: float = 0.075) -> float:
    """Approximate fundamental period T1 = Ct H^0.75 (ECP 201 §8, EC8 form)."""
    if not isfinite(height_m) or height_m <= 0.0:
        raise ValueError("building height must be finite and positive")
    return ct * height_m ** 0.75


@dataclass(frozen=True)
class BaseShearResult:
    period_s: float
    design_acceleration_g: float
    total_weight_kN: float
    base_shear_kN: float
    base_shear_coefficient: float
    storey_forces_kN: tuple[float, ...]
    reference: str = "ECP201.seismic.spectrum"


def base_shear(total_weight_kN: float, height_m: float, params: SeismicParameters,
               *, period_s: float | None = None,
               storey_weights_kN: Sequence[float] | None = None,
               storey_heights_m: Sequence[float] | None = None) -> BaseShearResult:
    """Equivalent static base shear and its distribution along the height."""
    if not isfinite(total_weight_kN) or total_weight_kN <= 0.0:
        raise ValueError("total seismic weight must be finite and positive")
    period = fundamental_period(height_m, params.ct) if period_s is None else period_s
    if not isfinite(period) or period <= 0.0:
        raise ValueError("period must be finite and positive")
    sd = design_spectral_acceleration(period, params)
    shear = sd * total_weight_kN
    if storey_weights_kN is None:
        weights = [total_weight_kN]
        heights = [height_m]
    else:
        weights = list(storey_weights_kN)
        heights = list(storey_heights_m or [])
        if len(weights) != len(heights):
            raise ValueError("storey weights and storey heights must have the same length")
        if any(w < 0 for w in weights) or any(h <= 0 for h in heights):
            raise ValueError("storey weights must be non-negative and heights positive")
    denominator = sum(w * h for w, h in zip(weights, heights))
    if denominator <= 0.0:
        raise ValueError("the storey weight-height sum must be positive")
    forces = tuple(shear * w * h / denominator for w, h in zip(weights, heights))
    return BaseShearResult(period, sd, total_weight_kN, shear, sd, forces)


def check_period_limit(period_from_analysis_s: float, height_m: float,
                       params: SeismicParameters, factor: float = 1.2) -> dict[str, float | bool]:
    """The code caps the period used for base shear at a multiple of the approximate value."""
    approximate = fundamental_period(height_m, params.ct)
    limit = factor * approximate
    return {"approximate_period_s": approximate, "limit_s": limit,
            "period_used_s": min(period_from_analysis_s, limit),
            "capped": period_from_analysis_s > limit}
