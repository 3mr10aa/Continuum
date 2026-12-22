# خارطة الطريق من النواة إلى محرك BIM Reconstruction

## Gate 0 — النواة الحالية (v0.1)
- [x] نموذج أدلة وكيانات ومصادر.
- [x] DXF reader أساسي مع تحويل وحدات.
- [x] Raster line candidates مع معايرة صريحة.
- [x] مولد parametric basic 3D.
- [x] GLB export وDXF outline export محدود.
- [x] فحوصات preflight وmesh QA.
- [ ] اعتماد اختبارات تكامل مع ملفات مشروع حقيقية.

## Gate 1 — دقة 2D
- دعم PDF متعدد الصفحات واستخراج vector paths قبل rasterization.
- فك INSERT والـblocks والـXREFs، دعم SPLINE/ELLIPSE/HATCH/DIMENSION، مع الحفاظ على transforms.
- دعم DWG عبر ODA/Autodesk SDK مرخص، دون ادعاء دعم native غير موجود.
- معايرة 2D affine وhomography مع نقاط تحكم وقياس residuals.
- مقارنة raster/vector overlay وChamfer/Hausdorff distances.
- اكتشاف duplicate/coincident/near-miss entities.

## Gate 2 — فهم معماري موثوق
- OCR للأبعاد والـroom tags والـlevels مع النص الأصلي وموقعه ودرجة الثقة.
- classifiers متعددة الإشارات: layer names، line weights، hatches، symbols، adjacency، text dimensions.
- نماذج تدريبية على مخططات مرخصة وموسومة؛ فصل train/validation/test حسب المشروع لا حسب الصورة.
- active learning: واجهة تصحيح المستخدم تغذي dataset بعد موافقة وحوكمة.
- human-in-the-loop review للمرشحات الغامضة.

## Gate 3 — Constraint Solver
- wall graph من محاور/وجوه/تقاطع/نهايات.
- closed-loop/room boundary recovery.
- orthogonality/parallelism/collinearity inference مع residuals معلنة.
- dimension reconciliation مع القياسات النصية والأبعاد الإجمالية.
- لا تعديل دون change log وتفسير.

## Gate 4 — Solid/BRep Kernel
- إدخال OpenCascade عبر pythonOCC أو CadQuery حسب قرار هندسي واختبار deployment.
- boolean cuts للفتحات، joins، wall unions، slabs with openings، stairs/ramps.
- فحوصات manifold، self-intersection، face orientation، volume، tolerances.
- عدم الاعتماد على mesh watertight وحده في نماذج BIM قابلة للتصنيع.

## Gate 5 — BIM/IFC
- IFC4/IFC4.3 schema mapping.
- IfcProject/Site/Building/BuildingStorey/Space.
- IfcWall, IfcSlab, IfcDoor, IfcWindow, IfcStair, IfcRailing, IfcFurnishingElement, sports equipment proxies عند الحاجة.
- Object placements، representation contexts، materials، property sets، quantities، classifications.
- IDS validation وIFC schema validation، round-trip through IfcConvert/Bonsai.

## Gate 6 — المجال الإنشائي وMEP (مسارات مستقلة)
- لا يستنتج العنصر الإنشائي من معماري وحده؛ يحتاج مخططات إنشائية وقطاعات وجداول وتسليح وتقرير تربة حيث يلزم.
- لا يُنشئ MEP من فراغ؛ يحتاج مخططات خدمات ومناسيب ومواصفات.
- clash detection، clearances، accessibility، egress كفحوص منفصلة مع كود بلد/إصدار واضح.

## Gate 7 — المقارنة والاعتماد
- مصدر ↔ 2D rebuilt ↔ 3D projected overlays.
- Hausdorff/Chamfer، dimension deviation، element precision/recall، topology correctness.
- uncertainty budget لكل فئة.
- QA report قابل لإعادة الإنتاج مع engine commit وruleset version وinput hash.
- signed approval gate لا يمكن تجاوزه برقم دقة إجمالي.

## Gate 8 — منصة إنتاج
- background jobs، resumability، caching، deterministic builds.
- project database، immutable source files، versioned models، audit log.
- plugin system، job queue، telemetry opt-in، memory/performance budgets.
- API/SDK وواجهة مراجعة مرئية وتصحيح يدوي.

---

## تحديث v0.2.0 — قارئ DXF وFidelity

تم تنفيذ طبقة قراءة DXF متعددة المسارات (ezdxf / recovery / ASCII salvage)، وفك INSERT/MINSERT، ودعم DIMENSION، وحفظ provenance، وإضافة acceptance states وcertainty policy وFidelity metrics، وإخراج GLB/OBJ.

الأولوية التالية قبل وصف القارئ بأنه أقوى من أي قارئ منافس:
1. تشغيل corpus حقيقي متنوع يتضمن الملفين `26-3` و`plan-level1` وملفات بلوكات متداخلة من برنامج CAD المصدر.
2. مقارنة entity recall والدقة الهندسية مع القارئ الحالي وقارئ الباني على نفس الملفات.
3. اختبار DWG→DXF المعتمد، XREF، OCS/3D normals، MLEADER، HATCH arcs/splines، وdynamic blocks.
4. اختبار Python 3.10 على Windows وإصدار lockfile مبني على wheels متوافقة.
