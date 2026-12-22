"""Continuum structural engineering: analysis, ECP 201 loads, ECP 203 concrete, ECP 205 steel.

This package is additive. It imports from ``core`` (contracts, units) and from
``stages`` (nothing), and it changes no existing file, so the platform's
existing behaviour is untouched.

Quick start
-----------
>>> from continuum_mcp.engineering_platform.structural import *
>>> model = Frame2DModel(
...     nodes=(Node2D("1", 0, 0), Node2D("2", 6000, 0)),
...     members=(Member2D("b", "1", "2", 210000, 5000, 2.0e8),),
...     supports=(Support2D("1", ux=True, uy=True), Support2D("2", ux=True, uy=True)),
...     loads=(UniformLoad2D("b", wy_start=-20.0),))
>>> result = analyze_frame(model)
>>> round(result.displacements["2"][1], 4)     # rotation at the support, rad
"""
from __future__ import annotations

from .ecp203 import (AnchorageResult, BearingResult, ColumnResult, ColumnSection,
                     Concrete, FlexureResult, Reinforcement, ShearResult,
                     bar_area, design_column, design_rectangular_beam, design_shear,
                     development_length, interaction_diagram, select_bars,
                     support_bearing_check, xi_max)
from .ecp205 import (GRADES, IPE400, ISection, SteelCheckResult, SteelMaterial,
                     beam_column_check, classify_flange, classify_web,
                     compression_capacity, flexure_capacity, shear_capacity,
                     tension_capacity)
from .engine import ConcreteDesignEngine, FrameAnalysisEngine, SteelDesignEngine
from .frame2d import (Frame2DModel, Frame2DResult, Member2D, NodalLoad2D, Node2D,
                      PointLoad2D, Support2D, UniformLoad2D, analyze as analyze_frame,
                      analyze_cases as analyze_frame_cases, consistent_load_vector)
from .frame3d import (Frame3DModel, Frame3DResult, Member3D, NodalLoad3D, Node3D,
                      PointLoad3D, Support3D, UniformLoad3D, analyze as analyze_space_frame)
from .loads import (BaseShearResult, Combination, LoadCase, ResponseEnvelope,
                    SeismicParameters, WindParameters, WindPressure, base_shear,
                    check_period_limit, combine_results, design_spectral_acceleration,
                    ecp201_combinations, envelope, fundamental_period,
                    spectral_acceleration, terrain_factor, wind_pressure)
from .references import REFERENCES, Reference, by_tier, reference, summary as reference_summary
from .report import CalcStep, CalculationReport, merge_reports

__all__ = [
    # frames
    "Node2D", "Member2D", "Support2D", "NodalLoad2D", "UniformLoad2D", "PointLoad2D",
    "Frame2DModel", "Frame2DResult", "analyze_frame", "analyze_frame_cases",
    "consistent_load_vector",
    "Node3D", "Member3D", "Support3D", "NodalLoad3D", "UniformLoad3D", "PointLoad3D",
    "Frame3DModel", "Frame3DResult", "analyze_space_frame",
    # loads
    "LoadCase", "Combination", "ecp201_combinations", "combine_results", "envelope",
    "ResponseEnvelope", "WindParameters", "WindPressure", "wind_pressure", "terrain_factor",
    "SeismicParameters", "spectral_acceleration", "design_spectral_acceleration",
    "fundamental_period", "base_shear", "BaseShearResult", "check_period_limit",
    # concrete
    "Concrete", "Reinforcement", "design_rectangular_beam", "FlexureResult",
    "design_shear", "ShearResult", "design_column", "ColumnResult", "ColumnSection",
    "interaction_diagram", "development_length", "AnchorageResult",
    "support_bearing_check", "BearingResult", "select_bars", "bar_area", "xi_max",
    # steel
    "SteelMaterial", "ISection", "IPE400", "GRADES", "tension_capacity",
    "compression_capacity", "flexure_capacity", "shear_capacity", "beam_column_check",
    "classify_flange", "classify_web", "SteelCheckResult",
    # reports and references
    "CalculationReport", "CalcStep", "merge_reports", "REFERENCES", "Reference",
    "reference", "by_tier", "reference_summary",
    # engines
    "FrameAnalysisEngine", "ConcreteDesignEngine", "SteelDesignEngine",
]

__version__ = "1.0.0"
