# Unified Engineering Project — v0.9.0-dev.3

## الغرض

تمنع هذه الطبقة بقاء `FoundationProject` و`BIMModel` نموذجين متوازيين لا يعرف أحدهما شيئاً عن الآخر. وهي لا تلغي النموذجين؛ بل تجمعهما تحت Aggregate صريح واحد يملك التحقق المشترك والحفظ وإعادة البناء.

الملف الأساسي:

`overlay/continuum_mcp/engineering_platform/core/unified_project.py`

## ما الذي يربطه الـAggregate؟

- هوية المشروع ومراجعات كل طبقة.
- وحدات الطول العامة، مع مقارنة عامل التحويل الفيزيائي لا مجرد تطابق نص الوحدة.
- CRS الأفقي والـVertical Datum لكل Site BIM مقابل Site الأساس.
- Reference Frames المستخدمة في نموذج BIM مقابل Spatial Reference Registry.
- Source Artifacts في Foundation مقابل مصادر BIM ومصادر كل عنصر.
- Geometry IDs في BIM مقابل GeometryRecord الفعلية المسجلة في Foundation.
- عناصر BIM مقابل عناصر Engineering Graph.
- Site / Building / Storey مقابل Site / Building / ProjectLevel في Foundation.
- توافق Discipline بين نوع BIM وعنصر الهندسة.

## سياسة الربط

كل BIM object مربوط بعنصر هندسي واحد محدد. ويسمح لأكثر من BIM object أن يمثل أجزاء أو تمثيلات دلالية متعددة لعنصر هندسي واحد؛ لا يتم فرض one-to-one على الطرفين. لا يُنشأ الربط تلقائياً بالتشابه في الاسم أو النوع أو الإحداثيات، بل يجب تسجيله صراحة بواسطة `bind_element`.

Space وZone يظلان حاويات BIM دلالية داخلية؛ لا يُشترط وجود كيان مماثل لهما في Foundation في هذه الدفعة. أما Site وBuilding وStorey المشتركة فلا بد أن تتطابق هوياتها وعلاقاتها.

## التحقق

`UnifiedEngineeringProject.validate()` يجمع نتائج المدققين الأصليين ويضيف فحوصاً عبر الطبقتين. ومن أمثلتها:

- اختلاف project IDs أو وحدات الطول.
- اختلاف CRS أو Vertical Datum على مستوى الموقع.
- مصدر أو Frame أو Geometry غير مسجل في Foundation.
- عنصر BIM غير مربوط أو طرف ربط غير موجود.
- اختلاف Discipline أو عدم مشاركة Evidence أو Geometry بين العنصرين المربوطين.
- اختلاف Parent الخاص بالمبنى أو الدور.

لا يعني `valid=true` أن ملف IFC مطابق لمعيار IFC أو أن التحليل الهندسي معتمد؛ إنه يعني اجتياز عقود البيانات والروابط التي يغطيها هذا المدقق فقط.

## الاستمرارية والتخزين

`UnifiedProjectRepository` يستخدم `ProjectStore` وSQLite الموجودين بالفعل، ويحفظ الـFoundation والـBIM والروابط في Snapshot واحدة. ويوفر:

- إعادة بناء الكائنات Typed بعد التخزين.
- Optimistic revision checks لمنع الكتابة على مراجعة قديمة.
- حدثاً append-only لكل Commit.
- Snapshot content digest داخل `before` و`after` للحدث.
- فحص Hash-chain، واستمرارية digest بين المراجعات، ومطابقة آخر digest مع Snapshot الحالي.

هذا التخزين محلي على SQLite. لم تُضف بعد خدمة مزامنة متعددة الأجهزة أو توقيعاً رقمياً خارجياً أو نظام صلاحيات مستخدمين.

## التحقق المنفذ في dev.3

اختبارات `test_v093_unified_project.py` تغطي نموذجاً صالحاً، اختلافات الهوية والوحدة والإسناد المكاني، المصادر والهندسة، روابط العناصر، العلاقات المكانية المشتركة، التمثيل متعدد BIM إلى Foundation، Snapshot tampering، SQLite load/commit، optimistic conflicts، واستمرارية بصمات الأحداث عبر أكثر من Commit.

يشغّل المثال:

```bash
PYTHONPATH=overlay python overlay/examples/v093_unified_project_demo.py
```

ويتحقق من المشروع، ثم يعيد بناءه من Snapshot، ثم ينشئه ويحمله من SQLite ويتحقق من سلسلة الأحداث.

## ما زال خارج النطاق

- لا يوجد BREP/Boolean solid kernel كامل.
- لا يوجد IFC EXPRESS conformance أو native IFC authoring/reopen في هذه البيئة.
- لا يوجد mapping تلقائي مضمون بين Revit/AutoCAD وBIM semantic objects.
- لا توجد قاعدة تلقائية لتحويل sub-elements أو تقسيم هندسة المصدر إلى عناصر BIM؛ روابطها صريحة.
- CRS/Datum transformations ما زالت تعتمد على سجل التحويلات affine الحالي، ولا تغطي شبكات Geoid/Grid geodetic authoritative.
- لا يوجد Windows runtime أو Python 3.10 runtime execution في عملية التحقق الحالية.

**حالة الاعتماد:** طبقة تكامل تطويرية تم اختبارها برمجياً؛ ليست شهادة IFC أو اعتماداً هندسياً للإنتاج. يظل v0.8.0 آخر إصدار معتمد.
