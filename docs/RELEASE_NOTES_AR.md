# Release Notes — Development Track

## v0.9.0-dev.3 — Unified BIM Project Core & Persistent Repository

### Added
- Discipline-neutral BIM semantic model with typed element types and property-set contracts.
- Spatial decomposition for Site/Building/Storey/Space/Zone.
- Material definitions and layered assignments with thickness, layer ordering and volume-fraction checks.
- System and port topology for MEP, electrical, data, control and structural domains.
- Typed element relationships with evidence-reference and cycle validation.
- Canonical BIM snapshots, custom unit-definition preservation and typed rehydration.
- SQLite-backed BIM repository using optimistic commits and append-only hash-chain verification.
- Canonical BIM JSON Schema and an architecture/MEP demonstration.
- UnifiedEngineeringProject joins FoundationProject and BIMModel under one aggregate with cross-layer checks for IDs, length-unit scale, per-site CRS/datum, provenance, frames, geometry IDs, element discipline and shared spatial hierarchy.
- Explicit BIM-to-engineering bindings allow multiple BIM representations to refine one engineering element.
- UnifiedProjectRepository persists the complete aggregate in one SQLite snapshot and checks optimistic concurrency, event hash-chain and digest continuity.
- Unified snapshot JSON Schema and end-to-end persistence demonstration.

### Verification
- 301 combined tests passed in Linux/Python 3.13.5.
- 95 Python files passed Python 3.10 grammar parsing; compileall passed.
- Foundation, BIM and Unified Project demonstrations passed; canonical snapshot digests matched after rehydration and the Unified SQLite repository verified.
- Foundation, BIM and Unified JSON Schemas passed Draft 2020-12 checks; a populated Unified snapshot passed validation.
- The Unified aggregate acceptance suite contains 29 tests covering cross-layer reference integrity and repository continuity.

### Known limitations
- No IFC certification, native IFC authoring/reopen, IDS execution, or Revit round-trip was executed in this build environment.
- No complete BREP/solid Boolean kernel was added in dev.3.
- Unified element bindings are explicit; no automatic BIM decomposition or authoring-application mapping is claimed.
- BIM semantic contracts do not yet drive discipline solvers end-to-end.
- No Windows or Python 3.10 runtime execution has been performed.
- No user-provided production CAD/BIM file was used for acceptance.
- Not certified for engineering design, construction or production deployment.

## v0.8.0 — Engineering Intelligence & Project Execution

### Added
- Explicit CAD layer semantics and DXF LWPOLYLINE-to-wall BREP reconstruction.
- OpenCascade polygon-prism creation method.
- Optional IfcOpenShell IFC4X3 authoring adapter for project/spatial/products/psets/simple wall extrusions.
- Tet4 3D linear-elastic solid FEM and constrained lumped-mass modal analysis.
- Looped hydraulic solver, rectangular duct Darcy-Weisbach pressure drop, balanced AC power flow.
- Cross-discipline project change-impact graph with dependency digest snapshots and rebuild guards.
- Integrated v0.8.0 demo and test suite expansion.

### Verification
- 164 tests passed in the original v0.8.0 handoff.
- IfcOpenShell unavailable in the prior build environment; native output verification remained open.

### Known limitations
- No automatic arbitrary DWG understanding, no complete HVAC simulation, no unbalanced 3-phase electrical analysis in v0.8.0.
- Not certified for engineering design or construction.


## v0.9.0-dev.3 — Unified Foundation + BIM Aggregate

- إضافة UnifiedEngineeringProject لربط الهوية والوحدات والمراجع المكانية والمصادر والهندسة والعناصر بين Foundation وBIM.
- دعم explicit element bindings مع السماح بتمثيلات BIM متعددة للعنصر الهندسي نفسه.
- إضافة UnifiedProjectRepository على SQLite مع optimistic concurrency وsnapshot digest continuity عبر سلسلة الأحداث.
- إضافة Schema ومثال end-to-end و29 اختبار قبول للتكامل.
- لا يزال البناء تطويرياً وغير معتمد؛ وv0.8.0 هو آخر خط أساس معتمد.
