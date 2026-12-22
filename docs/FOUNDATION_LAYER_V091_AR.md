# CONTINUUM — طبقة الأساس الهندسي المتكاملة v0.9.0-dev.2

**خط الأساس:** v0.8.0  
**الدفعة السابقة:** v0.9.0-dev.1  
**الدفعة الحالية:** v0.9.0-dev.2  
**الحالة:** Development / Not Certified

## 1. لماذا هذه الدفعة؟

إضافة محللات CAD وFEM وMEP وIFC لا تكفي لبناء منصة هندسية متكاملة إذا لم توجد أرضية موحدة تمنع خلط الوحدات، أو إزاحة الإحداثيات بين المراجع، أو فقد مصدر المعلومة، أو اعتماد عنصر لا يمكن تتبع أساسه. لذلك ركزت هذه الدفعة على طبقة الأساس التي يجب أن تستخدمها المحركات المتخصصة بدلاً من أن يبني كل محرك قواعده الخاصة.

## 2. مكونات طبقة الأساس

### A. محرك الكميات والوحدات ذات الأبعاد الفيزيائية

**الملف:** `continuum_mcp/engineering_platform/core/foundation.py`

- تعريف أبعاد مستقلة للكتلة والطول والزمن والتيار ودرجة الحرارة والزاوية.
- تحويلات صريحة بين وحدات الطول والمساحة والحجم والكتلة والزمن والقوة والضغط والطاقة والقدرة والجهد والتيار والمقاومة والكثافة.
- التحقق من تطابق الأبعاد عند الجمع والطرح والتحويل.
- الاحتفاظ بوحدات النتائج المركبة عند الضرب والقسمة ورفع الكمية لقوة صحيحة.
- رفض الوحدة المجهولة وعدم استنتاج معامل تحويل لها.

أمثلة: `1 MPa = 1 N/mm2`، و`2 ft + 6 in = 0.762 m`. الزاوية لها بُعد هندسي مستقل داخل هذا المحرك لمنع جمعها مع كمية عديمة الوحدة بلا تصريح.

### B. سجل الأطر المكانية والتحويلات

- حفظ `ReferenceFrame` بمعلومات CRS الأفقي وVertical Datum ووحدة الإحداثيات وCoordinate Epoch وAxis Order وLocal Origin.
- بناء شبكة تحويلات من `CoordinateTransform` المسماة ذات جهة/مصدر ودقة معلنة.
- تركيب مسارات التحويل متعددة الخطوات، واستخدام العكس عند الحاجة.
- رفض التحويل إذا لم يوجد مسار أو وُجد أكثر من أقصر مسار؛ لا يختار النظام مساراً جيوديسياً ملتبساً تلقائياً.
- رفض التحويل بين أطر ذات وحدات خطية مختلفة ما لم تُعرّف عملية تطبيع مستقلة أولاً.

**حد النطاق:** التحويل الحالي affine 4×4. لا يدعي تنفيذ عمليات Datum Grid أو Geoid أو شبكات تحويل CRS متخصصة ما لم تُقدَّم كعملية تحويل موثقة من موصل جيوديسي مستقل.

### C. سجل التحقق الهندسي

`GeometryRecord` يدعم Point وPolyline وPolygon وTriangular Mesh مع وحدة طول وإطار مكاني إلزاميين.

- رفض وحدات الهندسة غير المعروفة أو غير الخطية.
- كشف المقاطع ذات الطول الصفري.
- فحص تسطح الـPolygon ومساحته والتقاطعات الذاتية الأساسية.
- تدقيق عدد مرات استخدام حواف الـMesh، والحدود، والحواف غير المتعددة، واتجاه الأوجه.
- خيار اشتراط شبكة مغلقة ثنائية manifold.

**حد النطاق:** هذا فاحص صلاحية/Topology وليس BREP kernel؛ لا يحسب Boolean operations ولا يثبت خلو الـMesh من جميع حالات self-intersection ثلاثية الأبعاد.

### D. مجمع المشروع الموحّد

`FoundationProject` يربط:

- Project / Sites / Buildings / Levels.
- Reference Frames / Coordinate Transforms.
- Engineering Elements / Typed Relationships.
- Source Artifacts / Derivation Records / Approval Records / Facts.
- Ground Models / Terrain Surfaces / Boreholes.

ويضيف:

- Revision إجمالي لعمليات الـAPI المدعومة، منفصلاً عن Hierarchy Revision.
- Snapshot digest حتمي يتأثر بتغير محتوى العناصر، وليس مفاتيحها فقط.
- Validation يعيد رموز أخطاء منظمة، ومنها مصادر العناصر المرصودة المفقودة، والمشتقات غير المرتبطة، والموافقات المفقودة، والمراجع المعلقة.
- `from_snapshot()` لإعادة بناء المشروع ككائنات typed من Snapshot داخل الذاكرة أو من JSON المحفوظ.

تُعامل الخرائط الداخلية للكائنات باعتبارها جزءاً من Aggregate المشروع؛ ولتتبع Revision يجب إجراء التعديلات عبر واجهات FoundationProject، لا تعديل القواميس الداخلية مباشرة.

### E. نموذج الأرض والتربة

**الملف:** `continuum_mcp/engineering_platform/ground_model.py`

- ربط Terrain TIN وGeotechnical Boreholes تحت Site وReference Frame واحد.
- منع خلط CRS أفقي أو Vertical Datum أو وحدات مختلفة ضمن Ground Model واحد.
- مقارنة Collar Elevation للجسة مع سطح Terrain عند نفس XY وضمن سماحية يحددها المستخدم.
- استخراج طبقات الجسة مع إظهار الفواصل غير المسجلة كـ`unknown_gap`.
- حساب منسوب المياه الجوفية من منسوب رأس الجسة وعمق القياس في نفس وحدة الجسة.
- منع الاستيفاء الجيولوجي بين الجسات؛ الفراغات لا تتحول إلى طبقات مفترضة.
- فحص مصادر بيانات السطح والجسات والطبقات والمياه عند ربط Ground Model بالمشروع.

**حد النطاق:** لا توجد بعد عملية إنشاء Geological Solid أو طبقات سطحية ثلاثية الأبعاد من جسات متفرقة، ولا تقدير تلقائي لخصائص التربة أو تعميمها مكانياً.

## 3. إصلاحات في الأساس الموجود

- `ProjectGraph.validate()` يستخدم DFS تكرارياً لا يعتمد على recursion depth؛ ويستطيع فحص رسوم كبيرة دون الوصول إلى حد استدعاء Python.
- `DerivationRecord` يرفض نتيجة غير ممثلة ببصمة SHA-256 صحيحة.
- `ProjectStore` يحوّل Dataclasses وEnums وTuples إلى تمثيل canonical قبل التخزين؛ وهذا يمنع تحويل الكائنات الهندسية إلى نصوص repr ثم فشل Snapshot digest عند إعادة القراءة.
- يظل سجل أحداث ProjectStore append-only ومحميًا بـSQLite triggers وOptimistic Revision وHash Chain.

## 4. مثال استخدام مختصر

```python
from continuum_mcp.engineering_platform import (
    FoundationProject, UnitContext, Site, ReferenceFrame,
    ProjectLevel, Building, SourceArtifact, GroundModel,
    SurveyVertex, TerrainSurface,
)

project = FoundationProject("P-001", "Pilot", UnitContext.declared("m"))
project.add_site(Site("SITE-01", "Main Site",
    ReferenceFrame("RF-01", "EPSG:32636", "EGM96", "m"),
    terrain_surface_ids=("EXISTING-GROUND",)))
project.add_level(ProjectLevel("L0", "Ground", 0.0, UnitContext.declared("m")))
project.add_building(Building("B-01", "Building A", "SITE-01", ("L0",)))
project.add_source(SourceArtifact("SURVEY-01", "survey.csv", "text/csv", "a" * 64))

ground = GroundModel("GROUND-01", "SITE-01", "EPSG:32636", "EGM96", "m")
project.add_ground_model(ground)
vertices = (
    SurveyVertex(0, 0, 10, "P1", "SURVEY-01"),
    SurveyVertex(20, 0, 11, "P2", "SURVEY-01"),
    SurveyVertex(0, 20, 10.5, "P3", "SURVEY-01"),
)
project.add_ground_surface("GROUND-01", TerrainSurface(
    "EXISTING-GROUND", vertices, ((0, 1, 2),),
    "EPSG:32636", "EGM96", "m", ("SURVEY-01",)))

report = project.validate()
assert report["valid"], report["issues"]
restored = FoundationProject.from_snapshot(project.snapshot())
assert restored.digest() == project.digest()
```

ملاحظة: SHA-256 في المثال توضيحي فقط؛ يجب استبداله ببصمة الملف المحسوبة فعلياً قبل الاستخدام.

## 5. التحقق في dev.2

ملف الاختبارات: `overlay/tests/engineering_platform/test_v091_foundation_layer.py`

عدد اختبارات الأساس الجديدة: **26**.

تشمل الاختبارات:

- وحدات وأبعاد وتحويلات مركبة ورفض البعد غير المتوافق.
- مسارات الإحداثيات الأمامية والعكسية والمتعددة، ورفض المسارات الملتبسة.
- هندسة Polygon ذات تقاطع ذاتي، وعدم الاستواء، والمساحة، واتجاه Mesh.
- Project aggregate وربط الأدلة والاشتقاقات والموافقات.
- Ground Model وTIN وCollar check وUnknown geological intervals وGroundwater elevation.
- منع مراجع مصادر غير مسجلة.
- الحفظ والتحميل وإعادة بناء المشروع بكائناته typed، مع مقارنة البصمة قبل وبعد التخزين.
- اختبار ProjectGraph عميق من 1,500 عقدة لاختبار DFS التكراري.

**نتيجة المجموعة الكاملة:** 209 اختبارات ناجحة في بيئة البناء الحالية (164 من v0.8.0 + 19 من dev.1 + 26 من dev.2).

- البيئة: Linux / Python 3.13.5.
- فحص Grammar لـPython 3.10: 89 ملف Python، دون أخطاء.
- `compileall`: ناجح.
- JSON Schema Draft 2020-12: اجتاز Snapshot canonical تم حفظه وإعادة قراءته عبر SQLite.
- لم يتم تشغيل هذه الدفعة على Windows حتى الآن.

## 6. حدود الاعتماد

هذه الدفعة تطور أساس المشروع، لكنها لا تمنح اعتماداً هندسياً أو جيوتقنياً. لا تزال هناك بوابات ضرورية:

1. اختبار Windows وPython 3.10 فعلياً، وليس تحليل Grammar فقط.
2. تشغيل Golden Datasets مساحية وجيوتقنية حقيقية بعد التحقق من مصدرها وترخيص استخدامها.
3. إدخال Datum/Geoid transformations المعتمدة من جهة جيوديسية عند التعامل مع مناسيب مرجعية مختلفة.
4. تدقيق Topology ثلاثي الأبعاد أوسع وBREP/solid validation عبر Kernel متخصص.
5. تشغيل IfcOpenShell وIfcTester واختبارات IFC/IDS/Round-trip على ملفات فعلية.
6. مراجعة مستقلة للمحللات العددية قبل أي استخدام في قرار تصميم أو تنفيذ.
7. اختبار الضغط، التوازي، النسخ الاحتياطي، والاستعادة من قاعدة بيانات تالفة/منقطعة.

**قرار الإصدار:** يبقى v0.8.0 آخر خط أساس معتمد. dev.2 حزمة تطوير تراكمية، ولا ترفع حالة الاعتماد إلى `production_ready`.
