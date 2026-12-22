"""Moist-air properties (ASHRAE Fundamentals Ch. 1).

Every function works in SI: temperature in degrees Celsius, pressure in Pa,
humidity ratio in kg water per kg dry air, enthalpy in kJ per kg dry air.

The saturation pressure uses the Hyland-Wexler formulation as printed in
ASHRAE Fundamentals Ch. 1 (Eq. 5 for ice, Eq. 6 for liquid water). The
coefficients below are that equation's, in the ASHRAE arrangement with T in
kelvin. They are the reason a cooling load can be computed from first
principles instead of from a chart lookup.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import exp, isfinite, log

STANDARD_PRESSURE_PA = 101325.0
LATENT_HEAT_KJ_KG = 2501.0
CP_DRY_AIR_KJ_KG_K = 1.006
CP_VAPOUR_KJ_KG_K = 1.86

# ASHRAE Fundamentals Ch.1, Eq. 5 (over ice, -100..0 C)
_ICE = (-5.6745359e3, 6.3925247, -9.677843e-3, 6.2215701e-7,
        2.0747825e-9, -9.484024e-13, 4.1635019)
# ASHRAE Fundamentals Ch.1, Eq. 6 (over liquid water, 0..200 C)
_WATER = (-5.8002206e3, 1.3914993, -4.8640239e-2, 4.1764768e-5,
          -1.4452093e-8, 0.0, 6.5459673)


def saturation_pressure_pa(temperature_c: float) -> float:
    """Saturation vapour pressure of water, Pa, over ice below 0 C and water above."""
    if not isfinite(temperature_c):
        raise ValueError("temperature must be finite")
    if temperature_c < -100.0 or temperature_c > 200.0:
        raise ValueError("the ASHRAE formulation covers -100 C to 200 C")
    kelvin = temperature_c + 273.15
    c1, c2, c3, c4, c5, c6, c7 = _ICE if temperature_c < 0.0 else _WATER
    exponent = (c1 / kelvin + c2 + c3 * kelvin + c4 * kelvin ** 2 +
                c5 * kelvin ** 3 + c6 * kelvin ** 4 + c7 * log(kelvin))
    return exp(exponent)


def humidity_ratio(temperature_c: float, relative_humidity: float,
                   pressure_pa: float = STANDARD_PRESSURE_PA) -> float:
    """W from dry-bulb and relative humidity (0..1)."""
    if not 0.0 <= relative_humidity <= 1.0:
        raise ValueError("relative humidity must lie in [0, 1]")
    if pressure_pa <= 0:
        raise ValueError("pressure must be positive")
    p_ws = saturation_pressure_pa(temperature_c)
    p_w = relative_humidity * p_ws
    if p_w >= pressure_pa:
        raise ValueError("water vapour pressure cannot reach the total pressure")
    return 0.621945 * p_w / (pressure_pa - p_w)


def relative_humidity(temperature_c: float, humidity_ratio_kg_kg: float,
                      pressure_pa: float = STANDARD_PRESSURE_PA) -> float:
    if humidity_ratio_kg_kg < 0:
        raise ValueError("humidity ratio cannot be negative")
    p_ws = saturation_pressure_pa(temperature_c)
    p_w = pressure_pa * humidity_ratio_kg_kg / (0.621945 + humidity_ratio_kg_kg)
    return max(0.0, min(1.0, p_w / p_ws))


def enthalpy(temperature_c: float, humidity_ratio_kg_kg: float) -> float:
    """Moist-air enthalpy, kJ per kg dry air: h = 1.006 t + W (2501 + 1.86 t)."""
    if humidity_ratio_kg_kg < 0:
        raise ValueError("humidity ratio cannot be negative")
    return CP_DRY_AIR_KJ_KG_K * temperature_c + humidity_ratio_kg_kg * (
        LATENT_HEAT_KJ_KG + CP_VAPOUR_KJ_KG_K * temperature_c)


def density(temperature_c: float, humidity_ratio_kg_kg: float,
            pressure_pa: float = STANDARD_PRESSURE_PA) -> float:
    """Moist-air density, kg per m3 of dry air volume basis."""
    if humidity_ratio_kg_kg < 0:
        raise ValueError("humidity ratio cannot be negative")
    kelvin = temperature_c + 273.15
    return pressure_pa * (1.0 + humidity_ratio_kg_kg) / (287.042 * kelvin * (1.0 + 1.607858 * humidity_ratio_kg_kg))


def dew_point(temperature_c: float, humidity_ratio_kg_kg: float,
              pressure_pa: float = STANDARD_PRESSURE_PA) -> float:
    """Dew-point temperature by bisection on the saturation curve."""
    if humidity_ratio_kg_kg < 0:
        raise ValueError("humidity ratio cannot be negative")
    p_w = pressure_pa * humidity_ratio_kg_kg / (0.621945 + humidity_ratio_kg_kg)
    if p_w <= 0:
        return -100.0
    low, high = -100.0, temperature_c
    for _ in range(80):
        mid = 0.5 * (low + high)
        if saturation_pressure_pa(mid) < p_w:
            low = mid
        else:
            high = mid
    return 0.5 * (low + high)


def wet_bulb(temperature_c: float, humidity_ratio_kg_kg: float,
             pressure_pa: float = STANDARD_PRESSURE_PA) -> float:
    """Thermodynamic wet-bulb temperature by solving the ASHRAE saturation relation.

    W = ((2501 - 2.326 T_wb) W_s(T_wb) - 1.006 (T_db - T_wb)) / (2501 + 1.86 T_db - 4.186 T_wb)
    """
    if humidity_ratio_kg_kg < 0:
        raise ValueError("humidity ratio cannot be negative")

    def residual(t_wb: float) -> float:
        w_s = humidity_ratio(t_wb, 1.0, pressure_pa)
        return ((2501.0 - 2.326 * t_wb) * w_s - 1.006 * (temperature_c - t_wb)) / (
            2501.0 + 1.86 * temperature_c - 4.186 * t_wb) - humidity_ratio_kg_kg

    low, high = -50.0, temperature_c
    if residual(low) > 0:
        raise ValueError("no wet-bulb solution: the humidity ratio is above saturation at the dry bulb")
    for _ in range(100):
        mid = 0.5 * (low + high)
        if residual(mid) > 0:
            high = mid
        else:
            low = mid
    return 0.5 * (low + high)


@dataclass(frozen=True)
class AirState:
    dry_bulb_c: float
    humidity_ratio: float
    pressure_pa: float = STANDARD_PRESSURE_PA

    def __post_init__(self) -> None:
        if not isfinite(self.dry_bulb_c):
            raise ValueError("dry-bulb temperature must be finite")
        if not isfinite(self.humidity_ratio) or self.humidity_ratio < 0:
            raise ValueError("humidity ratio must be finite and non-negative")
        if not isfinite(self.pressure_pa) or self.pressure_pa <= 0:
            raise ValueError("pressure must be finite and positive")

    @classmethod
    def from_rh(cls, dry_bulb_c: float, relative_humidity_value: float,
                pressure_pa: float = STANDARD_PRESSURE_PA) -> "AirState":
        return cls(dry_bulb_c, humidity_ratio(dry_bulb_c, relative_humidity_value, pressure_pa), pressure_pa)

    @property
    def relative_humidity(self) -> float:
        return relative_humidity(self.dry_bulb_c, self.humidity_ratio, self.pressure_pa)

    @property
    def enthalpy(self) -> float:
        return enthalpy(self.dry_bulb_c, self.humidity_ratio)

    @property
    def dew_point_c(self) -> float:
        return dew_point(self.dry_bulb_c, self.humidity_ratio, self.pressure_pa)

    @property
    def wet_bulb_c(self) -> float:
        return wet_bulb(self.dry_bulb_c, self.humidity_ratio, self.pressure_pa)

    @property
    def density(self) -> float:
        return density(self.dry_bulb_c, self.humidity_ratio, self.pressure_pa)

    def with_temperature(self, dry_bulb_c: float) -> "AirState":
        return AirState(dry_bulb_c, self.humidity_ratio, self.pressure_pa)


def sensible_heat_w(airflow_lps: float, delta_t_k: float) -> float:
    """q_s = 1.23 Q(L/s) dT, ASHRAE Fundamentals Ch.1 (standard air 1.2 kg/m3, cp 1.006)."""
    return 1.23 * airflow_lps * delta_t_k


def latent_heat_w(airflow_lps: float, delta_w_kg_kg: float) -> float:
    """q_l = 3010 Q(L/s) dW, ASHRAE Fundamentals Ch.1."""
    return 3010.0 * airflow_lps * delta_w_kg_kg


def total_heat_w(airflow_lps: float, delta_h_kj_kg: float) -> float:
    """q_t = 1.2 Q(L/s) dh."""
    return 1.2 * airflow_lps * delta_h_kj_kg


def airflow_for_sensible_load_lps(sensible_w: float, delta_t_k: float) -> float:
    if delta_t_k <= 0:
        raise ValueError("the temperature difference must be positive")
    return sensible_w / (1.23 * delta_t_k)


def coil_load(airflow_lps: float, entering: AirState, leaving: AirState) -> dict[str, float]:
    """Sensible, latent and total coil load between two air states, plus the SHR.

    The total is the sum of the sensible and latent parts, because that is what
    the coil has to remove. The enthalpy route (1.2 Q dh) is returned beside it
    as a cross-check: it differs by under 1 % because the 1.23 and 3010
    coefficients are the ASHRAE airflow approximations of the same physics.
    """
    q_s = sensible_heat_w(airflow_lps, entering.dry_bulb_c - leaving.dry_bulb_c)
    q_l = latent_heat_w(airflow_lps, entering.humidity_ratio - leaving.humidity_ratio)
    q_t = q_s + q_l
    q_enthalpy = total_heat_w(airflow_lps, entering.enthalpy - leaving.enthalpy)
    shr = q_s / q_t if q_t else 1.0
    return {"sensible_w": q_s, "latent_w": q_l, "total_w": q_t,
            "enthalpy_total_w": q_enthalpy, "shr": shr,
            "mass_flow_kg_s": airflow_lps * 1.2 / 1000.0}
