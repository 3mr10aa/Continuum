# Deep Research — معمارية منظومة CONTINUUM BIM

**تاريخ التحقق:** 22 ديسمبر 2026  
**الغرض:** تثبيت قرارات المعمارية والتكامل بالاستناد إلى مواصفات ومراجع رسمية، وفصلها عن ما تم اختباره في هذا البناء.

## 1. OpenBIM وIFC

- أحدث إصدار IFC رسمي معلن من buildingSMART في تاريخ هذا التحقق هو **IFC 4.3.2.0 / IFC4X3_ADD2**، وهو منشور كمعيار ISO 16739-1:2024. تشير buildingSMART إلى أن IFC5 ما زال قيد التطوير، وليس الإصدار الرسمي الحالي.
- يضيف IFC 4.3 قيمة مهمة لنطاق Continuum لأنه يشمل مجالات المباني والبنية التحتية. لذلك يُعامل IFC4.3 كهدف تبادل أساسي للبنية التحتية، مع ضرورة الحفاظ على Profiles توافق منفصلة عندما يفرض برنامج التأليف أو العميل إصداراً آخر.
- IFC هو نموذج تبادل دلالي ومكاني؛ ليس مجرد ملف Mesh. يجب الحفاظ على الكيانات والعلاقات المكانية وProperty Sets وQuantities والـIDs والمصادر عند التصدير وإعادة الفتح.
- IDS 1.0 معيار buildingSMART رسمي لمتطلبات المعلومات القابلة للقراءة آلياً: أنواع العناصر والتصنيفات والمواد والخصائص والقيم. IDS لا يحل محل فحص الهندسة أو الـClash Detection؛ لذلك يفصل Continuum بين بوابة دلالية/معلوماتية وبوابة هندسية مكانية.
- BCF معيار لإدارة الموضوعات والمشكلات المرتبطة بنموذج IFC، ويمكن تبادلها كملف أو عبر REST API. يجب أن يشمل النضج المستقبلي viewpoints ومراجع عناصر GUID والمواقع والتعيينات والتعليقات؛ محول Continuum الحالي محدود ولا يثبت هذا النطاق كاملاً.

## 2. IFC authoring and validation

- IfcOpenShell يوفر Python/C++ APIs لقراءة وكتابة وتعديل IFC، مع طبقة API عالية المستوى لإدارة الكيانات والهرمية المكانية والعلاقات. يدعم IFC4.3 في القراءة/الكتابة حسب وثائقه، لكن دعم الهندسة التفصيلي يختلف بين إصدارات IFC؛ لا يجوز مساواة دعم Schema بدعم كل أنواع الهندسة.
- في هذه الدفعة تم ربط `IfcNativeAuthoring` بمرحلة BIM Exchange كمسار اختياري. اختبرنا عقد التكامل باستخدام fake API adapter فقط لأن IfcOpenShell غير مثبتة في بيئة البناء. لذلك لا توجد نتيجة IFC file round-trip حقيقية أو IDS acceptance.
- يجب أن تتضمن مرحلة الاعتماد اللاحقة ملفات IFC حقيقية من Revit/ArchiCAD/BlenderBIM/غيرها، مع فحص Syntax/Schema/Where Rules، GlobalId preservation، spatial decomposition، Psets/Qtos، geometry fidelity، وRound-trip semantic comparison.

## 3. Coordinate reference systems and survey

- PROJ يميز بين Projection وConversion وTransformation؛ والتحويلات المركبة يمكن أن تُبنى كسلسلة خطوات، مثل Datum shift ثم Projection.
- قد تتطلب بعض العمليات Grid files أو Coordinate Epoch. يجب عدم الرجوع تلقائياً إلى Ballpark transformation لأن دقتها غير معروفة وقد تتجاهل Datum shift.
- `ProjCoordinateTransformer` يستخدم اختيار العمليات المتاحة، `always_xy`، `allow_ballpark=False`، ويستطيع رفض عملية لا تحقق حد الدقة المطلوب أو تفتقد Grid operation. عند استخدام CRS ديناميكي يجب تمرير epoch.
- النتيجة ما زالت تتطلب اعتماداً مساحياً للمشروع: EPSG identifiers وحدها لا تكفي من دون تحديد Vertical Datum وGeoid model والحقبة ووحدات الإدخال ونطاق صلاحية العملية.

## 4. Native geometry

- Open CASCADE يمثل BREP من Geometry plus Topology: Vertex/Edge/Wire/Face/Shell/Solid. عمليات Fuse/Common/Cut تعمل على Shapes ومخرجاتها تحتاج فحص صحة وطوبولوجيا وحجوم وحدود.
- هذا يبرر فصل Solid kernel عن Mesh display: Mesh مناسب للعرض والتحليل العددي، لكنه لا يحل محل BREP كتمثيل قابل للتحرير والتصدير الهندسي.
- Parametric feature history يجب أن يخزن تعريف العملية ومدخلاتها ومصدرها وقيمها، ثم يعيد توليد BREP بصورة حتمية أو يصرح بالفروق. البصمات لا تُثبت التكافؤ الهندسي وحدها؛ يلزم التحقق من topology/geometry tolerances.

## 5. Autodesk interoperability

- Autodesk Platform Services Design Automation يوفر تشغيل محركات مثل Revit وAutoCAD وInventor و3ds Max في السحابة، ويمكن تشغيل Revit add-ins لقراءة وإنشاء وتعديل RVT/RTE/RFA ضمن بيئة APS.
- AEC Data Model API GraphQL موثق للوصول إلى بيانات AEC الدقيقة في السحابة؛ صفحة التوثيق تصف الوصول الأولي إلى عناصر وخصائص نماذج Revit المنشورة كـread-only. لذلك لا يُستخدم وحده كمسار authoring؛ يلزم Revit API عبر add-in أو APS Design Automation للتعديل.
- لا توجد في هذه الدفعة credentials أو App Bundle أو Revit WorkItem أو اختبار Autodesk حقيقي. الموصلات لا تُعتبر منفذة لمجرد وجود API wrapper أو عقد.

## 6. bSDD and shared dictionaries

- buildingSMART Data Dictionary API يوفر Classes وProperties من قواميس متعددة. التوصية هي ربط تعريفات أنواع العناصر والخصائص الداخلية في Continuum بمراجع bSDD/IFC عند اختيار القاموس، مع حفظ URI/version/provenance وتجنب تخزين نسخة غير مؤرخة من مصطلحات القاموس.
- bSDD لا يقرر صحة التصميم الإنشائي أو الميكانيكي؛ هو مصدر تعريف وتصنيف دلالي.

## 7. قرارات معمارية مُعتمدة داخل dev.5

1. **Canonical Project Data**: Foundation + BIM semantic graph + geometry/provenance + revisions.
2. **Multiple representations**: Parametric BREP للهندسة القابلة للتحرير، IFC للتبادل الدلالي، Mesh للتحليل/العرض، ولا يتم الخلط بينها.
3. **Seven-stage DAG**: كل مرحلة تستهلك مخرجات موثقة وبصمات الاعتماديات من المراحل السابقة.
4. **Fail-closed quality gates**: نتيجة Clash/Validation حرجة توقف المراحل التابعة.
5. **Approval gates**: مراجعة بشرية موثقة قبل استكمال مراحل تتطلب اعتماداً.
6. **No silent coordinate operation**: لا Ballpark fallback ولا اختيار Datum غير معلن.
7. **Evidence-based QTO**: الحجم المستخرج من BREP مرتبط ببصمة مرحلة الهندسة.
8. **Optional integrations remain optional**: IFC/IDS/BCF/Autodesk لا تعتبر ناجحة حتى تُشغّل المكتبات والأنظمة الفعلية.

## 8. المصادر الرسمية

- buildingSMART IFC: https://www.buildingsmart.org/standards/bsi-standards/industry-foundation-classes/
- IFC 4.3.2.0 specification: https://standards.buildingsmart.org/IFC/RELEASE/IFC4_3/index.html
- buildingSMART IDS: https://www.buildingsmart.org/standards/bsi-standards/information-delivery-specification-ids/
- buildingSMART BCF: https://technical.buildingsmart.org/standards/bcf/
- bSDD API guidance: https://technical.buildingsmart.org/services/bsdd/using-the-bsdd-api/
- IfcOpenShell API: https://docs.ifcopenshell.org/autoapi/ifcopenshell/api/index.html
- IfcOpenShell introduction: https://docs.ifcopenshell.org/introduction.html
- PROJ pipelines: https://proj.org/en/stable/operations/pipeline.html
- PROJ coordinate operations: https://proj.org/en/stable/operations/
- Open CASCADE Boolean operations: https://occt3d.com/dev/doc/overview/html/specification__boolean_operations.html
- Autodesk APS Design Automation: https://aps.autodesk.com/en/docs/design-automation/v3/overview
- Autodesk AEC Data Model API: https://aps.autodesk.com/en/docs/aecdatamodel/v1

## 9. ما لا يغطيه هذا البحث أو البناء

لا يثبت هذا البحث اعتماداً طبقياً كاملاً لكل برامج التأليف، ولا يغطي كل MVD/IDS/COBie implementation، ولا يحل محل كودات التصميم المحلية، ولا يثبت توافق كل نسخة Revit/IFC/OCCT. يجب إنشاء مصفوفة توافق فعلية بالملفات والنسخ والنتائج لكل موصل قبل إصدار الإنتاج.

**تنبيه Z في dev.5:** عند تمرير XYZ بين CRS ثنائي الأبعاد مثل EPSG:4326 وEPSG:32636، ينفذ المحول التحويل الأفقي فقط ويمرر Z دون تغيير، ويضع ذلك صراحة في `vertical_coordinate_handling`. يجب استخدام CRS مصدر وهدف لهما محاور رأسية/ثلاثية الأبعاد مع بيانات Geoid/Grid وDatum الصحيحة وطلب `require_vertical_transformation=true` قبل الادعاء بتحويل الارتفاع.
