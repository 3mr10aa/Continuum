"""Deterministic, solver-neutral engineering domain kernels."""
from .architecture import Space, analyze_spaces
from .architecture_detail import (WallLayer, CompositeWall, HostedOpening, WallOpeningReport,
                                  StairFlight, validate_wall_openings, validate_stair_flight)
from .structural import Member, analyze_frame
from .fem import (FrameNode, FrameMember, NodalLoad, FrameResult, solve_linear_frame_2d, verify_frame_result)
from .mep import (NetworkEdge, AABB, Segment3D, ClearanceFinding, analyze_network,
                  segment_distance_3d, analyze_segment_clearances, calculate_pipe_headloss, solve_tree_network_flows)
from .survey import ControlPoint, validate_control_network, alignment_chainages
from .survey_adjustment import (DistanceObservation, CoordinateObservation, AdjustmentResult,
                                adjust_distance_network)
from .bim import Requirement, validate_requirements, exchange_gate
from .bim_roundtrip import (IfcElementSnapshot, RoundTripIssue, RoundTripReport,
                            audit_round_trip, probe_ifcopenshell_ifc43)
from .construction import Activity, cpm, measured_quantity
from .quantity_takeoff import QuantityRule, QuantityRecord, extract_bim_quantities
from .calendar_schedule import WorkCalendar, CalendarScheduleResult, cpm_on_calendar
from .digital_twin import TelemetryPoint, validate_telemetry, lifecycle_transition
from .digital_twin_stream import TelemetryEventStore, TelemetryConflictError, TelemetrySourceConnector

__all__ = [name for name in globals() if not name.startswith("_")]

from .leveling import LevelObservation, LevelAdjustment, adjust_level_network
from .geodesy import geodetic_to_ecef, ecef_to_enu, geodetic_to_enu
from .truss3d import TrussNode, TrussMember, TrussLoad, solve_truss_3d

from .cost_engine import UnitRate, price_quantity_records
from .digital_twin import summarize_telemetry_window
from .solid_fem import SolidNode, Tet4, solve_tet4_static, solve_tet4_modal
from .mep_networks import (HydraulicBranch, solve_hydraulic_loop_network, calculate_duct_pressure_drop,
                           PowerBus, PowerBranch, solve_balanced_ac_power_flow)

from .shell_fem import ShellNode, Q4Plate, solve_mindlin_reissner_q4
from .three_phase_power import (ThreePhaseBus, ThreePhaseBranch, PowerFlowConvergenceError,
                                solve_unbalanced_three_phase_power_flow)
