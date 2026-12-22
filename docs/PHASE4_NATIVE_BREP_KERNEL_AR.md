# المرحلة الرابعة — محرك BREP والمجسمات الهندسية الأصلية

**الحزمة:** CONTINUUM v0.9.0-dev.4  
**خط الأساس:** v0.8.0  
**التطوير التراكمي:** dev.1 + dev.2 + dev.3 + dev.4  
**الحالة:** Development / Not certified  
**المحرك:** OpenCascade Technology (OCCT) عبر OCP bindings

## 1. لماذا هذه المرحلة؟

Mesh هو تمثيل مثلثي مفيد للعرض والفحص التقريبي، لكنه ليس بديلاً عن BREP. يحتاج Continuum إلى تمثيل يحتفظ بالوجوه والأسطح والحواف والرؤوس والـShells والـSolids، وينفذ عمليات Boolean على حدود هندسية أصلية. لذلك تعتمد هذه المرحلة OCCT مباشرةً ولا تحول المجسم إلى Mesh لتنفيذ العمليات.

## 2. الملفات الأساسية

- `overlay/continuum_mcp/engineering_platform/core/solid_model.py` — نموذج SolidDocument، الجسم، الـFeature History، الدليل المصدري، التحقق، حزم الحفظ وربط المشروع.
- `engines/cad_intelligence.py` — تسجيل ناتج إعادة بناء حائط DXF كـNative BREP Feature باستخدام `record_wall_solid_in_document`.
- `overlay/continuum_mcp/engineering_platform/adapters/opencascade.py` — محول OCCT، primitives، Boolean، التحويلات الصلبة، الفحص، healing وSTEP I/O.
- `overlay/tests/engineering_platform/test_v094_solid_kernel.py` — اختبارات قبول المرحلة الرابعة.
- `overlay/examples/v094_native_solid_demo.py` — مثال إنشاء حائط وفتحة وركيزة وحزمة قابلة لإعادة الفتح؛ ناتجه التجريبي محفوظ في `phase4-demo-solid-document.zip`.
- `schemas/continuum-solid-document-v1.schema.json` — عقد Manifest لحزمة المجسمات.

## 3. ما ينفذه الكود

### 3.1 إنشاء BREP

- Box وCylinder وSphere.
- Extrusion لقطاع XY بسيط وغير متقاطع، بما في ذلك القطاعات المقعرة.
- تحويلات Rigid ثلاثية الأبعاد: دوران متعامد وانتقال.
- التحويلات تقبل مصفوفة دوران determinant +1 فقط؛ لا Scale ولا Shear ولا Reflection ضمن هذه العملية.

### 3.2 العمليات الطوبولوجية

- Fuse وCut وCommon باستخدام OCCT Boolean builders.
- Fuzzy tolerance اختيارية بوحدة mm ومعلنة.
- توقع حجم اختياري للتحقق المستقل من نتيجة Boolean.
- عدم استبدال أو تعديل الأجسام الداخلة؛ كل Feature ينتج Body جديداً.
- نتيجة متعددة الـSolids مرفوضة افتراضياً، ولا تقبل إلا عبر `allow_multi_solid=True`.

### 3.3 فحص الجودة

- `BRepCheck_Analyzer` للتحقق من صلاحية BREP.
- التحقق من وجود Solid واحد على الأقل.
- التحقق من إغلاق Shells.
- رفض الحجم الصفري أو غير المحدود والمساحة غير الصالحة والحدود غير المنتهية.
- تسجيل عدد Solids/Shells/Faces/Edges/Vertices والحجم والمساحة والـBounds ومركز الكتلة.
- Healing عملية صريحة تنتج Body جديداً، ولا يتم إصلاح الهندسة بصمت.

### 3.4 التبادل والحفظ

- STEP import/export عبر OCCT.
- التحقق من وحدة STEP المصدرة (mm) كما يصرح بها المحول.
- حزمة ZIP تحمل STEP مستقلاً لكل Body وManifest دلالياً.
- SHA-256 لكل payload، وبصمة للـManifest، وفحص CRC، ورفض مسارات الأرشيف غير الآمنة، وتحديد إجمالي الحجم غير المضغوط.
- إعادة الفتح تتحقق من BREP وصلاحية Solid وعدد Solids/Shells/Faces/Edges/Vertices والحجم والمساحة والحدود.
- حفظ Feature History والمصادر وهويات عناصر Foundation/BIM المرتبطة.

### 3.5 التكامل مع Unified Engineering Project

- ربط كل Body اختيارياً بمعرف Engineering Element.
- ربط BIM Element صراحةً عبر Geometry Reference مسجل.
- لا يتم الربط بالاسم ولا بالتشابه الهندسي التلقائي.
- فحص هوية المشروع وإطار الإحداثيات ووحدة الإطار ومراجع المصدر وبصمات SHA-256 مقابل Foundation.
- عند طلب قبول ربط BIM، يجب تسجيل الربط الصريح بين BIM Element وEngineering Element وSolid Body.

## 4. الثوابت والقيود

1. المحول الحالي يعمل بالميليمتر فقط. تحويل m/ft أو CRS يجب أن يكون صريحاً قبل إنشاء SolidDocument، مع إنشاء/تحديد Reference Frame متوافق. لا يوجد تحويل وحدات خفي.
2. إحداثيات SolidDocument مرتبطة بـ`frame_id` المعلن، لكن هذا المحرك لا ينفذ تحويلات Geodetic/Datum/Geoid.
3. STEP يحفظ الشكل الهندسي؛ خصائص BIM والعلاقات والـFeature History والمصادر تحفظ في Manifest جانبي، ولا نزعم أن STEP وحده يحمل كل دلالات BIM.
4. مقارنة إعادة الفتح تتحقق من BREP ومؤشرات الحجم/المساحة/الحدود وتعدادات الطوبولوجيا. لا تثبت تطابق Feature Parameters أو دلالة عنصر IFC أو Revit.
5. `shape_signature` بصمة هندسية مختصرة للمراجعة؛ ليست معرفاً رياضياً فريداً لكل شكل. تكميم القياسات يستعمل غلافاً خطياً قدره 10× سماحية النموذج لامتصاص فروق Bounding Box الصغيرة المسموح بها بعد STEP/Fuzzy Boolean، مع فحص الحجم والمساحة والطوبولوجيا والحدود ضمن حدود مستقلة. SHA-256 للـSTEP payload يظل فحصاً دقيقاً لبايتات الملف.
6. نجاح BREP validation لا يساوي فحص تعارضات كامل للمبنى، ولا يثبت كفاية إنشائية أو مطابقة كود أو اعتماد تصنيع.
7. لا توجد بعد Sketch Constraint Solver أو Feature Regeneration/History Editing أو Fillet/Chamfer/Offset/Loft/Sweep عام أو BREP authoring كامل لكل كيانات IFC.

## 5. التحقق المنفذ

- 39 اختبار قبول جديداً في `test_v094_solid_kernel.py`.
- اختبارات أحجام تحليلية للـBox/Cylinder/Sphere والقطاعات المقعرة.
- اختبارات Fuse/Cut/Common مقابل أحجام مرجعية.
- حالات Boolean الفارغة والـmulti-solid والـvolume invariants.
- اختبارات Rigid transforms ورفض Scale/Shear/Reflection.
- اختبار STEP import مع تطابق بصمة المصدر.
- اختبار حزمة متعددة الأجسام وإعادة فتحها وفحص topology.
- اختبارات كشف تعديل STEP/Manifest وPath Traversal وتعارض أسماء ملفات الحزمة.
- إعادة تشغيل المثال المتكامل كشفت توسعاً محدوداً في Bounding Box بعد STEP لـFuzzy Boolean؛ تم ضبط توقيع الهندسة ليتسق مع غلاف السماحية، وإضافة اختبار يقبل التغير دون السماحية ويرفض التغير الجوهري، ثم اجتاز المثال إعادة الفتح والتحقق.
- اختبارات ربط Solid Body بعناصر BIM/Foundation والتحقق من source digests.
- اختبار دمج wall-solid الناتج من DXF مع Feature History للـSolidDocument.

**نتيجة البيئة الحالية:** OCP/OCCT 7.9.3.1 متاح. مجموعة v0.8.0 + dev.1 + dev.2 + dev.3 + dev.4 اجتازت 340/340 اختباراً على Linux / Python 3.13.5.

## 6. ما لم يتم اعتماده

- لم يتم اختبار Windows أو Python 3.10 runtime فعلياً.
- لم يتم اختبار ملفات CAD/STEP/IFC من مشروع مستخدم.
- لا توجد مراجعة هندسية خارجية أو اعتماد مهني.
- لم يتم اختبار الأداء على نماذج مبانٍ ضخمة أو توازي عمليات Boolean.
- IFC Native Authoring/GlobalId/IDS/COBie ما زالت بوابات منفصلة؛ BREP STEP لا يثبتها.

## 7. التشغيل

```powershell
$env:PYTHONPATH = "."
python -m pytest -q tests/engineering_platform/test_v094_solid_kernel.py
python examples/v094_native_solid_demo.py
```

متطلبات المرحلة: `cadquery-ocp>=7.9,<8`، مع تثبيت إصدار محدد في بيئة التشغيل المستهدفة قبل اعتماد النشر.
