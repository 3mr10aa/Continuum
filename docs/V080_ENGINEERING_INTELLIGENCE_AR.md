# تقرير الجولة v0.8.0 — Engineering Intelligence & Project Execution

## ملخص التنفيذ

تمت إضافة خمس قدرات تتصل عبر هوية المشروع والأدلة والوحدات:

1. DXF semantic interpretation + wall-centreline BREP reconstruction.
2. IFC 4.3 authoring adapter (IfcOpenShell optional).
3. Tet4 3D solid static FEM + constrained modal analysis.
4. Looped hydraulic network, rectangular duct pressure drop, balanced AC power flow.
5. Cross-discipline impact graph with dependency digest pinning and rebuild gates.

## 1 — CAD Intelligence

`engines/cad_intelligence.py` يقبل `LayerSemanticRule` صريحًا يحدد الطبقة ونوع الكيان والصنف الدلالي وIfcClass والخصائص والأبعاد ووحدة القياس. لا يوجد تخمين من اسم Layer. يحول `LWPOLYLINE` المستقيم إلى semantic candidate، ويمكن إعادة بناء `wall_centerline` عبر Shapely buffer ثم extrusion إلى OCCT solid من خلال `OpenCascadeAdapter.make_prism_from_polygon_xy`.

**اختبار حي:** إنشاء DXF جديد بمقياس mm، قراءته عبر ezdxf، تعيين Layer rule، ثم إنشاء BREP صالح. جدار 4,000 × 200 × 3,000 mm أعطى حجمًا 2,400,000,000 mm³، Solid واحدًا، وBRepCheck صالحًا. تم رفض bulge غير المدعوم وتعارض وحدات DXF/Rule وعدم تطابق النوع.

**حدود:** ليس فهمًا عامًا لـDWG، ولا يتعرف تلقائيًا على الجدران والأبواب والنوافذ والسلالم والغرف والواجهات. لا يدعم LWPOLYLINE bulges أو extrusion/OCS مائل أو footprints ذات ثقوب في هذه الدفعة.

## 2 — IFC Native Authoring

`adapters/ifc_authoring.py` يجهز IfcOpenShell API لإنشاء ملف IFC4X3، IfcProject، SI units، Model/Body contexts، IfcSite/Building/BuildingStorey، منتجات محددة، spatial containment، property sets، وتمثيل wall extruded مع Object Placement. يحفظ IFC file ويعيد وصفًا `authored_not_certified`.

**حالة البيئة:** IfcOpenShell غير مثبت. حاول البناء تثبيت `ifcopenshell>=0.8` لكن فشل DNS أثناء الوصول إلى PyPI. لذلك اختُبرت استدعاءات API عبر Fake runner فقط؛ لم يتم إنشاء أو فحص ملف IFC حقيقي. لا تدعي هذه الجولة IDS/BCF/COBie conformance أو round-trip validation.

## 3 — Structural Expansion

`stages/solid_fem.py` يحتوي:

- Tet4 isotropic linear elasticity، small strain، 3 translational DOFs/node.
- تجميع مصفوفة الصلابة، شروط تثبيت الإزاحات، وحل static direct solve.
- strain/stress tensor وVon Mises لكل عنصر.
- فحص اتزان القوى وردود الأفعال.
- Modal generalized eigenproblem `K φ = ω² M φ` مع lumped translational mass.

الوحدات SI إلزامية: m, N, Pa, kg. الاختبار استخدم رباعي وجوه Tet4 واحدًا مع حمل معلوم، وتحقق من الإزاحة واتزان القوى وثلاثة ترددات طبيعية موجبة.

**حدود:** لا Shell bending، لا beam-to-solid coupling، لا contact، no plasticity، no geometric nonlinearity، no mesh convergence certification. لا يستخدم للتصميم الإنشائي أو كبديل عن محلل معتمد.

## 4 — MEP Networks

`stages/mep_networks.py` يضيف:

- Hydraulic loop solver لمعادلات الاستمرارية والطاقة على شبكة متصلة؛ branch loss = `R * Q * |Q|` مع مقاومة ومضخة fixed-head يدخلها المستخدم صراحة.
- rectangular duct pressure drop باستخدام hydraulic diameter وDarcy-Weisbach ومعاملات الخشونة والخسائر الموضعية.
- balanced positive-sequence AC load flow، Slack + PQ buses، per-unit Ybus، Newton solver، جهود bus، حقن القدرة وتدفقات/فواقد الخطوط.

**اختبارات:** مساران متوازيان متساويان في شبكة حلقية؛ تطابق التدفقات المتساوية وhead عند العقدة الطرفية. اختبار duct يثبت تضاعف فاقد الاحتكاك عند مضاعفة الطول. اختبار AC ثنائي العقد يتقارب ويعطي فواقد موجبة.

**حدود:** hydraulic solver لا يستخرج مقاومة Darcy من pipe data تلقائيًا في كل فرع؛ يجب تمرير R متسق. لا منحنيات مضخة أو تحكم أو transient. HVAC حساب فقد ضغط قناة فقط، لا psychrometric/coil/fan network. الكهرباء balanced positive-sequence فقط؛ لا unbalanced three-phase أو protection/short-circuit/transient.

## 5 — Universal Project Execution

`core/project_execution.py` يضيف artifact graph متعددة التخصصات. كل artifact يحمل SHA-256 لنفسه ولقطات SHA-256 للاعتماديات التي بُني منها. أي ChangeEvent موثق ببصمة جديدة ومصدر دليل وتوقيت ISO timezone:

- يحدث revision للمصدر.
- يحدد كل المستهلكين المتأثرين بشكل انتقالي.
- يضعهم stale ويرتبهم في execution waves مستقرة.
- يمنع rebuild إن لم تكن المدخلات الحالية fresh.
- يحدّث dependency digest snapshots فقط بعد نجاح rebuild موثق.
- يفصل readiness التقنية عن الاعتماد المهني؛ `requires_human_review=True` دائمًا بعد التغيير.

**سيناريو العرض:** تغيير هندسي معماري أبطل structure وMEP، ثم QTO، فالجدول، فسجل الأصول. موجات التنفيذ: `[[mep, structure], [quantities], [schedule], [assets]]`.

## Demo متكامل

الأمر:

```powershell
$env:PYTHONPATH = "."
python examples/v080_engineering_intelligence_demo.py --output-dir .\artifacts\v080
```

ينشئ `source_plan.dxf` و`v080_integrated_demo.json`، وينفذ CAD/BREP، Tet4 static/modal، MEP water/duct/electrical، وتغيير عبر Project Execution. إذا لم تتوفر IfcOpenShell يصرح بأن IFC authoring skipped؛ ولا يعتبر ذلك نجاحًا صوريًا.

## التحقق

- اختبارات Regression: 164 passed.
- Python runtime: 3.13.5.
- ملفات Python ستخضع لفحص Grammar Python 3.10 عند التغليف.
- OCP: 7.9.3.1؛ BREP prism تحقق حي.
- ezdxf 1.4.4 وShapely 2.1.2.
- NumPy 2.3.5 وSciPy 1.17.0.
- IfcOpenShell: غير مثبت؛ API contract mocks فقط.
- لا DWG/IFC مشروع حقيقي أو ملفات محللات خارجية مرفقة.

## بوابات v0.9.0

1. تثبيت IfcOpenShell/IfcTester على Windows target، وإنشاء IFC4.3 Golden File وفحصه Schema/EXPRESS/IDS ثم round-trip في برنامجين مستقلين.
2. DWG ingest حقيقي؛ arcs/splines/blocks/OCS؛ كشف عناصر وفتحات/واجهات وسلالم مع confidence + review workflow.
3. Shell bending FEM (Mindlin-Reissner) وmesh convergence studies وmodal correlation على benchmark مستقل.
4. HVAC psychrometrics/coils/fans، hydraulic pump curves/control valves/transients، unbalanced 3-phase load flow.
5. تشغيل execution waves فعليًا عبر pipeline runner مع snapshots، approvals، rollback، calendars، resources، cost updates وDigital Twin change feeds.

**النتيجة:** v0.8.0 يحقق محركات قابلة للتشغيل والاختبار في CAD/BREP وTet4 solids وMEP steady-state وتتبّع الأثر. IFC authoring مُجهز بعقد API ولم يُشغل حيًا بسبب الاعتمادية المفقودة. الاعتماد الهندسي `not_certified`.
