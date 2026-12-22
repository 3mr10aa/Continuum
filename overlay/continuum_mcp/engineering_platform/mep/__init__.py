"""Continuum MEP engineering: HVAC, fire protection and electrical.

Additive package: it imports the structural package's calculation-report type
and nothing else outside ``core``. No existing platform file is modified.

Quick start
-----------
>>> from continuum_mcp.engineering_platform.mep import *
>>> indoor = AirState.from_rh(24, 0.5)
>>> load = cooling_load(indoor, people=[PeopleGain(10, 75, 55)], lighting=[PowerGain("lights", 1200)])
>>> round(load.total_kw, 2)
1.33
"""
from __future__ import annotations

from .electrical import (AMPACITY_TABLE, CableResult, CableSelection, Circuit, MCB_RATINGS,
                         PanelResult, ThermalWithstandResult, ambient_factor, cable_ampacity,
                         grouping_factor, lighting_demand_factor, panel_schedule,
                         select_cable, short_circuit_current_a, thermal_withstand,
                         voltage_drop_volts)
from .engine import ElectricalEngine, FireEngine, HvacEngine
from .fire import (BAR_PER_M_WATER, HAZARDS, MIN_SPRINKLER_SPACING_M, HazardClass,
                   HydraulicResult, Pipe, PumpCheckResult, SprinklerHead, SprinklerLayout,
                   fire_pump_check, hazen_williams_bar_per_m, hazen_williams_head_loss_m,
                   pump_shaft_power_kw, solve_sprinkler_tree, sprinkler_layout)
from .hvac import (AIR_DENSITY_KG_M3, GALVANISED_ROUGHNESS_M, STANDARD_ROUND_MM, AirflowGain,
                   BalanceResult, ConductionGain, CoolingLoadResult, DuctSection, DuctSelection,
                   DuctSystemResult, PeopleGain, PowerGain, SolarGain, balance_paths,
                   cooling_load, duct_velocity, equivalent_diameter_m, friction_factor,
                   friction_pa_per_m, rectangular_from_diameter, size_duct_system,
                   size_round_duct)
from .psychrometrics import (AirState, STANDARD_PRESSURE_PA, airflow_for_sensible_load_lps,
                             coil_load, density, dew_point, enthalpy, humidity_ratio,
                             latent_heat_w, relative_humidity, saturation_pressure_pa,
                             sensible_heat_w, total_heat_w, wet_bulb)
from .references import REFERENCES, Reference, by_tier, reference, summary as reference_summary

__all__ = [
    # psychrometrics
    "AirState", "saturation_pressure_pa", "humidity_ratio", "relative_humidity", "enthalpy",
    "density", "dew_point", "wet_bulb", "sensible_heat_w", "latent_heat_w", "total_heat_w",
    "airflow_for_sensible_load_lps", "coil_load", "STANDARD_PRESSURE_PA",
    # hvac
    "ConductionGain", "SolarGain", "PeopleGain", "PowerGain", "AirflowGain", "cooling_load",
    "CoolingLoadResult", "DuctSection", "DuctSelection", "DuctSystemResult", "size_round_duct",
    "size_duct_system", "friction_pa_per_m", "friction_factor", "duct_velocity",
    "equivalent_diameter_m", "rectangular_from_diameter", "balance_paths", "BalanceResult",
    "STANDARD_ROUND_MM", "AIR_DENSITY_KG_M3", "GALVANISED_ROUGHNESS_M",
    # fire
    "HAZARDS", "HazardClass", "sprinkler_layout", "SprinklerLayout", "SprinklerHead", "Pipe",
    "solve_sprinkler_tree", "HydraulicResult", "hazen_williams_head_loss_m",
    "hazen_williams_bar_per_m", "fire_pump_check", "PumpCheckResult", "pump_shaft_power_kw",
    "BAR_PER_M_WATER", "MIN_SPRINKLER_SPACING_M",
    # electrical
    "Circuit", "panel_schedule", "PanelResult", "AMPACITY_TABLE", "MCB_RATINGS",
    "cable_ampacity", "ambient_factor", "grouping_factor", "voltage_drop_volts",
    "select_cable", "CableSelection", "CableResult", "lighting_demand_factor",
    "short_circuit_current_a", "thermal_withstand", "ThermalWithstandResult",
    # reports and engines
    "REFERENCES", "Reference", "reference", "by_tier", "reference_summary",
    "HvacEngine", "FireEngine", "ElectricalEngine",
]

__version__ = "1.0.0"
