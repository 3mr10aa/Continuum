"""Continuum Universal Engineering Platform — foundational domain engine contracts."""
from .core.contracts import *
from .core.registry import EngineRegistry
from .engines.architecture import ArchitecturalEngine
from .engines.structural import StructuralEngine
from .engines.mep import MEPEngine
from .engines.civil import CivilEngine
from .engines.construction import ConstructionEngine
from .engines.operations import OperationsEngine
from .engines.terrain import TerrainEngine
from .engines.geotechnical import GeotechnicalEngine
from .core import (ReferenceFrame, CoordinateTransform, DecisionJournal, ProjectModel, ProjectLevel, Site, Building,
                   SourceArtifact, DerivationRecord, ApprovalRecord, Fact, Quantity, ValidationPolicy, determine_acceptance, ProjectStore, RevisionConflict)
from .terrain import (SurveyVertex, SurfaceSample, TerrainSurface, delaunay_triangulate,
                      constrained_delaunay_triangulate)
from .ground import GeotechnicalBorehole, SoilStratum, GroundwaterObservation

def default_registry():
    registry=EngineRegistry()
    for engine in (ArchitecturalEngine(),StructuralEngine(),MEPEngine(),CivilEngine(),TerrainEngine(),GeotechnicalEngine(),ConstructionEngine(),OperationsEngine(),SurveyIntelligenceEngine(),BIMRequirementsEngine(),DigitalTwinIntelligenceEngine()): registry.register(engine)
    return registry

from .core.project_graph import ProjectGraph

from .orchestrator import EngineeringOrchestrator, PortfolioResult
from .stage_engines import SurveyIntelligenceEngine, BIMRequirementsEngine, DigitalTwinIntelligenceEngine

from .stages import (WallLayer, CompositeWall, HostedOpening, StairFlight, validate_wall_openings,
                     validate_stair_flight, FrameNode, FrameMember, NodalLoad, solve_linear_frame_2d,
                     verify_frame_result, DistanceObservation, CoordinateObservation, adjust_distance_network,
                     Segment3D, analyze_segment_clearances, calculate_pipe_headloss, IfcElementSnapshot,
                     audit_round_trip, QuantityRule, extract_bim_quantities, WorkCalendar, cpm_on_calendar,
                     TelemetryEventStore, TelemetryConflictError)

from .core.pipeline import (PipelineIntegrityError, PipelineArtifact, PipelineTaskContext, PipelineNode, PipelineRunResult, run_project_pipeline)

from .core.geometry_kernel import Vec3, AABB, Triangle, Transform3, polyline_length, mesh_topology
from .core.canonical_model import CanonicalProject, CanonicalObject, Relationship, Relation
from .core.solver_framework import SolverDescriptor, SolverResult, SolverRegistry, compare_benchmark
from .core.interoperability_lab import canonical_snapshot, compare_snapshots, interoperability_gate
from .core.evidence_ledger import EvidenceLedger, EvidenceEvent

# v0.7.0 native CAD, independent verification, round-trip and durable evidence.
from .core.benchmark_suite import BenchmarkCase, euler_bernoulli_cantilever_case, run_benchmark, ExternalJSONSolver
from .core.geometric_roundtrip import MeshSnapshot, mesh_fingerprint, symmetric_vertex_hausdorff, compare_mesh_roundtrip
from .core.persistent_evidence import PersistentEvidenceLedger, sha256_file
from .adapters.opencascade import OpenCascadeAdapter, ShapeReport, probe_opencascade
from .adapters.ifc_services import IfcNativeServices, validate_bcf_package, probe_ifc_services
from .core.benchmark_suite import solve_cantilever_beam_fem

# v0.8.0 engineering intelligence and cross-discipline execution.
from .engines.cad_intelligence import (LayerSemanticRule, SemanticCadFeature, WallSolidResult,
                                       interpret_drawing, reconstruct_wall_solid, record_wall_solid_in_document)
from .adapters.ifc_authoring import IfcNativeAuthoring, IfcAuthoringSession, probe_ifc_authoring
from .stages.solid_fem import SolidNode, Tet4, solve_tet4_static, solve_tet4_modal
from .stages.mep_networks import (HydraulicBranch, solve_hydraulic_loop_network,
                                  calculate_duct_pressure_drop, PowerBus, PowerBranch,
                                  solve_balanced_ac_power_flow)
from .core.project_execution import ProjectArtifact, ChangeEvent, UniversalProjectExecution


# v0.9.0 engineering extensions (development build; acceptance not certified).
from .stages.shell_fem import ShellNode, Q4Plate, solve_mindlin_reissner_q4
from .stages.three_phase_power import (ThreePhaseBus, ThreePhaseBranch, PowerFlowConvergenceError,
                                       solve_unbalanced_three_phase_power_flow)
from .adapters.ifc_interop_lab import IfcInteropLab, probe_ifc_interop_lab
from .core.execution_runtime import StageSpec, StageContext, SQLiteProjectRuntime
from .adapters.dxf import CurveSample, sample_curve_entity, expand_dxf_inserts

# v0.9.0-dev.2 integrated foundation layer
from .core.foundation import (Dimension, UnitDefinition, UnitRegistry, QuantityValue,
                              SpatialPoint, SpatialReferenceRegistry, GeometryRecord, FoundationProject)
from .ground_model import GroundModel

# v0.9.0-dev.3 — discipline-neutral BIM semantic domain core.
from .core.bim_domain import (BIMModel, BIMElement, ElementTypeDefinition, PropertyDefinition,
    PropertySetDefinition, SpatialContainer, SpatialKind, MaterialDefinition, MaterialAssignment,
    Port, PortDomain, PortDirection, PortConnection, SystemDefinition, BIMRelationship, BIMProjectRepository)

# v0.9.0-dev.3 — unified Foundation + BIM project aggregate and durable repository.
from .core.unified_project import UnifiedEngineeringProject, UnifiedProjectRepository

# v0.9.0-dev.4 — native BREP/solid kernel foundation.
from .core.solid_model import (SolidDocument, SolidBody, SolidFeature, SolidSource,
    SolidModelError, SolidIntegrityError, validate_simple_polygon_xy, probe_solid_kernel)

# v0.9.0-dev.5 — parametric geometry and seven-stage BIM lifecycle.
from .core.parametric_model import (SketchPoint, SketchSegment, SketchConstraint, ParametricSketch,
    SketchSolveReport, ParametricFeature, ParametricDocument, ParametricRebuildReport)
from .core.bim_lifecycle import SevenStageBIMLifecycle, STAGE_IDS, STAGE_DEPENDENCIES
from .adapters.proj_transform import ProjCoordinateTransformer, ProjTransformResult
