# CONTINUUM — نواة BIM الدلالية v0.9.0-dev.3

**خط الأساس المعتمد:** v0.8.0  
**بناء التطوير:** v0.9.0-dev.3  
**حالة الاعتماد:** Development / Not Certified

## لماذا أُضيفت هذه الطبقة؟

وجود هندسة ثلاثية الأبعاد أو عناصر IFC لا يكفي وحده لبناء منصة BIM موحدة. يجب أن يكون للعنصر تعريف نوعي، وعقد خصائص قابل للتحقق، وموقع داخل الهيكل المكاني، ومواد ومنافذ وأنظمة وعلاقات صريحة، مع القدرة على حفظ هذه المعلومات وإعادة بنائها دون فقد الهوية أو الوحدات.

أضيفت `core/bim_domain.py` لتكون نموذجاً دلالياً محايداً عن برنامج التأليف. هذه ليست مكتبة IFC بديلة، ولا تدّعي تطبيق EXPRESS أو IFC4.3؛ إنها طبقة داخلية يمكن ربطها لاحقاً بمحولات IFC وRevit وAutoCAD وغيرها.

## المكونات

### 1. تعريف أنواع العناصر والعقود

- `ElementTypeDefinition`: يحدد اسم النوع، فئة IFC المرجعية، التخصص، النوع المسبق، Property Sets المسموح بها، وفئات المواد المقبولة.
- `PropertySetDefinition` و`PropertyDefinition`: يحددان اسم الخاصية ونوع قيمتها، وهل هي مطلوبة، ووحدتها أو بعدها الفيزيائي، وحدودها، وقيم التعداد أو نوع المرجع.
- التحقق يكتشف الخاصية المفقودة أو غير المعرفة أو المخالفة لنوعها أو بعدها أو حدودها.
- خصائص الكمية تُقارن بعداً ببعد، ويُتحقق من أن تعريف الوحدة داخل النموذج مطابق لتعريف الوحدة في قيمة الكمية؛ لا يكفي تطابق رمز الوحدة فقط.

### 2. الهيكل المكاني

`SpatialContainer` يدعم Site وBuilding وStorey وSpace وZone. يراجع المحرك:

- وجود الأصل المكاني.
- نوع الأصل المسموح به لكل مستوى.
- غياب الأصل عند المستوى الذي يتطلبه.
- دورات الاحتواء.
- وحدة ومرجع منسوب المستوى المكاني.

### 3. المواد والتركيب الطبقي

- `MaterialDefinition` يحتفظ بالهوية والفئة والخصائص ومراجع المصدر.
- `MaterialAssignment` يربط المادة بالعنصر ودورها، وسمكها، ونسبتها الحجمية عند توفرها.
- طبقات الحوائط/التركيبات التي تستخدم role من نوع layer أو coating أو insulation تتطلب سمكاً و`layer_index`.
- يتم رفض فهارس الطبقات المكررة أو المتقطعة، ونسب المواد التي يتجاوز مجموعها 1، وفئات المواد غير المسموح بها لنوع العنصر.
- لا يحسب المحرك أداءً حرارياً أو إنشائياً من هذه البيانات تلقائياً.

### 4. الأنظمة والمنافذ

- `Port` له مالك، ونطاق هندسي (كهرباء، مياه، صرف، تهوية، حريق، بيانات، تحكم، أو إنشائي)، واتجاه، وموصل، ومقاس اسمي اختياري، وحد أقصى للاتصالات.
- `PortConnection` يربط منفذين موجودين.
- `SystemDefinition` يجمع عناصر ومنافذ ضمن نظام محدد النطاق.
- التحقق يكتشف اختلاف النطاق أو الموصل أو المقاس أو اتجاه الاتصال، تجاوز عدد الاتصالات، تكرار الاتصال، أو إضافة منفذ إلى نظام دون إضافة العنصر المالك له.
- لم يُنفذ بعد تحليل تدفق الموائع أو حسابات القصر أو Load Flow عبر هذا الرسم؛ هو عقد اتصال دلالي وطوبولوجي فقط.

### 5. علاقات العناصر

العلاقات المدعومة: aggregates وhosts وfills وsupports وserves وcontrols وreferences وconnected_to. يتم التحقق من المراجع، والدليل المرتبط بالعلاقة، والدورات، وتعدد آباء الاحتواء/الاستضافة.

### 6. الحفظ وإعادة البناء

- `canonical_dict()` ينتج تمثيلاً ثابتاً مرتباً.
- `digest()` يحسب SHA-256 عبر Canonical Model.
- `from_canonical_dict()` يعيد بناء الكائنات typed، بما فيها الكميات وإصدارات الوحدة المخصصة، ويرفض المخطط غير المعروف أو اللقطة غير الصالحة.
- `BIMProjectRepository` يربط النموذج بـ`ProjectStore` الموجود: SQLite، optimistic revision، snapshots، وسجل أحداث append-only مع hash chain.
- Revision النموذج داخل الذاكرة منفصل عن Revision التخزين؛ الأول يتتبع mutations المدعومة، والثاني يتتبع عمليات commit الدائمة.

## واجهات الاستخدام الأساسية

```python
from continuum_mcp.engineering_platform import (
    BIMModel, BIMElement, ElementTypeDefinition,
    PropertyDefinition, PropertySetDefinition,
    SpatialContainer, SpatialKind,
)

model = BIMModel(
    "project-001", units="m",
    horizontal_crs="EPSG:32636",
    vertical_datum="EGM2008",
)
model.add_property_set_definition(PropertySetDefinition(
    "Pset_WallCommon", "Wall Common",
    (PropertyDefinition("FireRating", "text", required=True),),
))
model.add_type(ElementTypeDefinition(
    "wall-type-001", "External Wall", "IfcWall", "architecture",
    property_set_ids=("Pset_WallCommon",),
))
model.add_spatial_container(SpatialContainer("site-001", "Site", SpatialKind.SITE))
model.add_element(BIMElement(
    "wall-001", "wall-type-001", "North Wall", "site-001",
    property_sets={"Pset_WallCommon": {"FireRating": "120 min"}},
))
report = model.validate()
assert report["valid"], report["errors"]
```

مثال أوسع يجمع حائطاً ومادة ومضخة وأنبوباً ومنافذ ونظاماً كاملاً موجود في `overlay/examples/v092_bim_semantic_demo.py`.

## حدود هذه الدفعة

- لا يوجد حتى الآن تحويل IFC Native bidirectional أو اختبار IfcOpenShell/IfcTester فعلي.
- لا يوجد BREP أو Solid Boolean kernel جديد في هذه الدفعة.
- لا يتم استنتاج العناصر أو الخصائص أو المواد من الرسومات بواسطة AI.
- لا يوجد محرك تحليل تدفق/طاقة/أحمال مدمج في منافذ الأنظمة.
- لا يوجد اختبار على ملفات المستخدم الأصلية أو على Windows في بيئة البناء.
- العقود الحالية تمثل نواة BIM داخلية؛ يجب مراجعة Mapping خاص بكل إصدار IFC وبرنامج تأليف قبل تبادل الإنتاج.

## معايير قبول هذه الطبقة

- سلامة المراجع والأنواع والخصائص والوحدات.
- سلامة التسلسل المكاني ومنع الدورات.
- سلامة المواد وفهارس الطبقات ونسبها.
- سلامة منافذ الأنظمة واتجاهاتها وأحجامها وحدود اتصالاتها.
- سلامة العلاقات والأدلة المرتبطة بها.
- تطابق Digest بعد canonical snapshot وإعادة البناء.
- توافق JSON Schema Draft 2020-12.
- حفظ واستعادة SQLite مع تحقق سلسلة الأحداث.
