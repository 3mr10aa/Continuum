# CONTINUUM Engineering Roadmap — بعد dev.5

## ما أصبح متاحاً

- Foundation/Units/Spatial Frames/Geometry QA/Ground Model.
- BIM Semantic Core + unified project aggregate + durable event/hash history.
- Native OCCT BREP + STEP bundles.
- Parametric sketch/feature regeneration (محدود إلى constraints وfeatures الموثقة في المواصفة).
- Seven-stage SQLite DAG linking Site, Architecture, Structural, MEP, Exchange, Construction and Operations.
- Optional integration seams for IFC/IDS/COBie/BCF and Autodesk automation.

## Next gates (ترتيب التنفيذ)

1. **Parametric maturity:** arcs/splines/tangent constraints, robust solver scaling, persistent topology map, fillet/chamfer/loft/sweep.
2. **Native BIM authoring:** complete type/object templates, placement/representation mapping, IFC4 + IFC4.3 authoring profiles, stable GlobalId strategies and round-trip tests.
3. **OpenBIM quality:** IFC syntax/schema/where rules, IDS 1.0, COBie contracts, BCF 3.0 topics/viewpoints/component references, bSDD URI-version mapping.
4. **Structural breadth:** 6-DOF shells, beams/plates/shells unified FE assembly, nonlinear/contact/material plasticity, benchmarks and building-code result design.
5. **MEP design:** sizing/loads for HVAC, hydronic networks, drainage/fire, cable sizing, fault studies, harmonics and protection coordination.
6. **Construction:** quantity rule libraries, cost databases, resource leveling, 4D sequencing, procurement and progress measurement.
7. **Digital Twin:** protocol adapters, time-series storage, asset identity mapping, commissioning, alarm rules, CMMS/ERP integration, access/security review.
8. **Applications:** project/model viewer, sectioning, selection, issue navigation, attribute/property panels, revision comparison and controlled model editing.
9. **Interoperability:** Autodesk APS Design Automation/Revit add-ins plus direct file exchange tests across real applications.
10. **Release engineering:** Windows CI, Python 3.10+ environment matrix, dependency locking/SBOM, signed artifacts, migration/recovery tests and formal review.

## Release philosophy

كل مرحلة لها code contract واختبارات وevidence. وجود adapter أو API wrapper لا يثبت أن الاتصال الخارجي اشتغل؛ وجود mesh لا يثبت BREP؛ ووجود IFC export لا يثبت semantic round-trip. لا يتم تغيير الإصدار المعتمد قبل اجتياز بوابات القبول الفعلية.
