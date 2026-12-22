from .contracts import *
from .coordinates import ReferenceFrame, CoordinateTransform, require_transform
from .journal import DecisionJournal, JournalEvent
from .project import ProjectModel, ProjectLevel, Site, Building
from .provenance import SourceArtifact, DerivationRecord, ApprovalRecord, Fact
from .units import Quantity, convert_length, convert_area, convert_volume, length_factor_to_mm
from .validation import ValidationPolicy, determine_acceptance, validate_result

from .store import ProjectStore, RevisionConflict

from .pipeline import PipelineIntegrityError, PipelineArtifact, PipelineTaskContext, PipelineNode, PipelineRunResult, run_project_pipeline

from .geometry_kernel import Vec3, AABB, Triangle, Transform3, polyline_length, mesh_topology
from .canonical_model import CanonicalProject, CanonicalObject, Relationship, Relation
from .solver_framework import SolverDescriptor, SolverResult, SolverRegistry, compare_benchmark
from .interoperability_lab import canonical_snapshot, compare_snapshots, interoperability_gate
from .evidence_ledger import EvidenceLedger, EvidenceEvent
from .benchmark_suite import BenchmarkCase, euler_bernoulli_cantilever_case, run_benchmark, ExternalJSONSolver
from .geometric_roundtrip import MeshSnapshot, mesh_fingerprint, symmetric_vertex_hausdorff, compare_mesh_roundtrip
from .persistent_evidence import PersistentEvidenceLedger, sha256_file
from .benchmark_suite import solve_cantilever_beam_fem
from .project_execution import ProjectArtifact, ChangeEvent, UniversalProjectExecution

from .execution_runtime import StageSpec, StageContext, SQLiteProjectRuntime

from .foundation import (Dimension, UnitDefinition, UnitRegistry, QuantityValue,
                         SpatialPoint, SpatialReferenceRegistry, GeometryRecord, FoundationProject)
from .unified_project import UnifiedEngineeringProject, UnifiedProjectRepository

# v0.9.0-dev.4 — native BREP solid document and hash-verified STEP bundles.
from .solid_model import (SolidDocument, SolidBody, SolidFeature, SolidSource, SolidModelError,
                          SolidIntegrityError, validate_simple_polygon_xy, probe_solid_kernel)

# v0.9.0-dev.5 — constrained parametric sketches and feature regeneration.
from .parametric_model import (SketchPoint, SketchSegment, SketchConstraint, ParametricSketch,
    SketchSolveReport, ParametricFeature, ParametricDocument, ParametricRebuildReport)

# v0.9.0-dev.5 — integrated seven-stage BIM lifecycle orchestration.
from .bim_lifecycle import SevenStageBIMLifecycle, STAGE_IDS, STAGE_DEPENDENCIES
