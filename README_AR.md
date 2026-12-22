# CONTINUUM — v0.9.0-dev.5

**حزمة تطوير تراكمية فوق v0.8.0 — لا تستبدل خط الأساس المعتمد.**

تجمع هذه الدفعة بين Parametric BREP regeneration، وربط الهندسة بالعناصر الدلالية، ومحرك دورة حياة BIM من سبع مراحل، مع تحويلات CRS صريحة باستخدام PROJ، وتشغيل محركات التحليل الإنشائي والـMEP داخل DAG دائم على SQLite.

## ما أُضيف في dev.5

- `core/parametric_model.py`: Sketch constraints وFeature DAG وtransactional regeneration وإعادة البناء من JSON manifest.
- `core/bim_lifecycle.py`: سبع مراحل دائمة من المسح الموقعي حتى Digital Twin، مع dependency digests وQuality Gates وApproval Gates.
- مرحلة العمارة تعيد توليد BREP من Parametric Manifest وتربط كل جسم بمعرّف BIM Element.
- مرحلة التحليل الإنشائي تشغّل اختيارياً 2D Frame وMindlin-Reissner Q4/MITC4 Plate وTet4 Solid، مع فحوص الاتزان.
- مرحلة BIM Exchange تتحقق من روابط BREP↔BIM وتدعم IfcOpenShell authoring اختيارياً وIFC/IDS/COBie وBCF حسب توفر المكتبات.
- مرحلة Construction تضيف QTO لحجم BREP الفعلي وتربطه ببصمة مرحلة التصميم، بالإضافة إلى CPM على تقويم المشروع.
- مرحلة Digital Twin تحفظ Telemetry Events في SQLite مع منع التكرار، دون الادعاء بوجود اتصال حي ببروتوكولات المباني.
- `adapters/proj_transform.py`: اختيار عملية إحداثيات بدون Ballpark وبحد دقة اختياري، مع دعم Epoch عند الحاجة.

## نطاق المراحل السبع

1. **Site & Survey** — نقاط التحكم، CRS/Vertical Datum، الحدود والمحاور، والتحويلات المساحية المحددة صراحةً.
2. **Architecture & Parametric Design** — الحوائط والفتحات والفراغات، وإعادة توليد أجسام BREP من Sketch/Feature Manifest.
3. **Structural Analysis** — الإطار الخطي 2D، صفائح Q4/MITC4، ومجسمات Tet4؛ النتائج ليست اعتماد تصميم كودي.
4. **MEP & Electrical** — الشبكات والاتصال والاصطدامات والخلوص وفقد الضغط، مع تحليل ABC ثلاثي الأطوار عند إدخال نموذجه.
5. **BIM Exchange & Coordination** — متطلبات الخصائص الداخلية، IFC/IDS/COBie، تأليف IFC اختياري، وBCF عند تثبيت العميل المطلوب.
6. **Construction & Delivery** — QTO موثق، حجم BREP الأصلي، وجدولة CPM على أيام العمل والعطلات.
7. **Operations & Digital Twin** — تحقق بيانات القياس وتخزين أحداثها بصورة دائمة؛ الموصلات الحية وCMMS/ERP ليست مفعلة في هذه الدفعة.

## طريقة الدمج مع v0.8.0

نفّذ من PowerShell على نسخة عمل من المستودع:

```powershell
.\apply_overlay.ps1 -RepositoryRoot "C:\Path\To\CONTINUUM"
```

يقوم السكربت بإنشاء نسخ احتياطية مؤرخة للمجلدات والملفات التي سيستبدلها. لا تدمج مباشرةً على نسخة تشغيل مهمة دون مراجعة النسخ الاحتياطية.

## التشغيل والاختبارات

من جذر المستودع بعد الدمج:

```powershell
python -m pytest -q tests/engineering_platform
python examples/v095_parametric_architectural_demo.py --output-dir .\artifacts\parametric-demo
python examples/v095_seven_stage_bim_lifecycle_demo.py --output-dir .\artifacts\lifecycle-demo
python examples/v095_seven_stage_bim_lifecycle_demo.py --payload-json examples/data/continuum-seven-stage-demo-payload.json --project-id MY-PROJECT --run-id RUN-001 --output-dir .\artifacts\MY-PROJECT
```

لفحص مخططات JSON، استخدم `jsonschema` وملفات `schemas/`.

## حالة البناء والاعتماد

- آخر خط أساس معتمد: **v0.8.0**.
- dev.5: حزمة Overlay تطويرية وليست إصدار GA.
- الاختبارات الحالية: 366 ناجحاً على Linux/Python 3.13.5.
- تم إجراء فحص قواعد صياغة Python 3.10؛ لم يتم تشغيل Runtime فعلياً على Python 3.10.
- OCCT/OCP وNumPy وSciPy وezdxf وShapely وpyproj متاحة في بيئة البناء.
- IfcOpenShell وIfcTester وBCF client غير متاحة؛ لذلك لم يتم تنفيذ IFC حقيقي أو IDS أو BCF round-trip في هذه البيئة.
- لم يتم اختبار Windows Runtime أو Autodesk APS/Revit الحقيقي أو ملفات مشروع إنتاجية.
- المخرجات الحسابية لا تمثل موافقة مهندس مسؤول أو تحققاً من كود تصميم محلي.

راجع:
- `docs/DEV5_HANDOFF_AR.md`
- `docs/DEEP_RESEARCH_BIM_STACK_AR.md`
- `docs/SEVEN_STAGE_IMPLEMENTATION_MATRIX_AR.md`
- `docs/TEST_RESULTS_DEV5_AR.md`
- `docs/PARAMETRIC_GEOMETRY_ENGINE_AR.md`
- `BUILD_REPORT.json` و`SHA256_manifest.json`.
