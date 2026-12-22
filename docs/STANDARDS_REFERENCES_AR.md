# مراجع المعايير والواجهات — Continuum v0.8.0

تمت مراجعة المراجع التالية في 22 ديسمبر 2026. وجود مرجع رسمي لا يعني أن موصل Continuum حقق المطابقة؛ حالة المطابقة الفعلية موضحة في `adapters/standards.py` و`TEST_RESULTS_AR.md`.

| المجال | المرجع الرسمي | الاستخدام في المنصة |
|---|---|---|
| IFC 4.3 | [buildingSMART — IFC 4.3](https://www.buildingsmart.org/standards/bsi-standards/industry-foundation-classes/) و[IFC 4.3.2.0](https://standards.buildingsmart.org/IFC/RELEASE/IFC4_3/) | تبادل عناصر البناء والبنية التحتية. |
| IDS 1.0 | [buildingSMART — Information Delivery Specification](https://www.buildingsmart.org/standards/bsi-standards/information-delivery-specification-ids/) | تعريف متطلبات المعلومات والتحقق منها على IFC. |
| BCF 3.0 | [IfcOpenShell BCF documentation](https://docs.ifcopenshell.org/bcf.html) | تبادل قضايا التنسيق؛ يتضمن BCF-XML وBCF-API. |
| IfcOpenShell validation | [IfcOpenShell validation documentation](https://docs.ifcopenshell.org/ifcopenshell-python/validation.html) | فحص schema وقواعد EXPRESS حيث تتوفر الأداة. |
| IfcTester | [IfcTester documentation](https://docs.ifcopenshell.org/ifctester.html) | تنفيذ IDS على نموذج IFC وإصدار تقرير. |
| IfcFM / COBie | [IfcOpenShell FM documentation](https://docs.ifcopenshell.org/ifcfm.html) | استخراج جداول تسليم الأصول بصيغ COBie المدعومة. |

## قراءة حالة المطابقة بدقة

- معيار IFC 4.3 يتضمن دعم نطاقات البنية التحتية مثل الجسور والطرق والسكك الحديدية والممرات المائية. لا يعني ذلك أن كل نوع بنية تحتية مدعوم داخل محول Continuum الحالي.
- IFC adapter الحالي يقرأ المنتجات والخصائص والعلاقات والتحويلات والوحدات، ويقارن Snapshot قبل/بعد إعادة الحفظ. لا يفحص بعد التطابق الهندسي التفصيلي لكل Representation أو كل العلاقات العكسية، ولا ينشئ نموذج IFC كاملًا تلقائيًا من CAD.
- IDS adapter يفوض التحقق الرسمي إلى IfcTester عند تثبيته. لا تُعتبر نتيجة Requirement pass/ fail معتمدة قبل اختبار عينات إيجابية وسلبية من IDS/IFC.
- BCF reader يستعمل محمّل الإصدارات العام في `bcf.bcfxml`، والـwriter يصدر Topics أساسية. لا توجد بعد حزم viewpoints أو snapshots أو component selections.
- COBie writer يصدر workbook عبر IfcFM؛ لكنه لا يثبت اكتمال حقول التسليم أو ملاءمتها لعقد المشروع.

**قاعدة الحوكمة:** تظل `implemented=false` في سجل القدرات حتى اجتياز ملفات معيارية Golden Files، والتحقق من round-trip في أكثر من تطبيق، وتوثيق حدود الفقد والتحويل.

## مراجع إضافات v0.7.0

| المكوّن | المرجع | ملاحظة تنفيذ |
|---|---|---|
| OCP / OpenCascade | [CadQuery Primer — OCCT API](https://cadquery.readthedocs.io/en/stable/primer.html) | OCP يتيح استدعاء وحدات OCCT مباشرة؛ محولنا يثبت BREP وBoolean وSTEP على إصدار bindings المثبت. |
| STEP IO | [Open CASCADE STEP processor guide](https://documentation.help/Open-Cascade/occt_user_guides__step.html) | نجاح الكتابة والقراءة داخل kernel لا يثبت توافق كل برامج CAD. |
| IfcOpenShell | [IfcOpenShell Python docs](https://docs.ifcopenshell.org/ifcopenshell-python.html) | قراءة وكتابة IFC وgeometry/util APIs؛ نحتاج Golden files على النسخة الفعلية. |
| IFC validation | [IfcOpenShell validate](https://docs.ifcopenshell.org/ifcopenshell-python/validation.html) | adapter يشغل validator CLI وEXPRESS rules عند توفر المكتبة. |
| IDS | [IfcTester documentation](https://docs.ifcopenshell.org/ifctester.html) | CLI validation وتنفيذ IDS على IFC؛ لم يُشغّل على IFC واقعي داخل بيئة البناء الحالية. |
| BCF XML 3.0 | [buildingSMART BCF-XML release 3.0](https://github.com/buildingSMART/BCF-XML/tree/release_3_0/Documentation) | BCF package preflight عندنا لا يساوي XSD validation كاملًا ولا يغطي BCF API server. |
| BCF API | [buildingSMART BCF-API release 3.0](https://github.com/buildingSMART/BCF-API/tree/release_3_0) | لم يتم بعد بناء موصل REST API أو إدارة جلسات/صلاحيات BCF server. |

**تأكيد مهم:** هذه المراجع تثبت وجود واجهات ومعايير موثقة فقط. لا تمنح Continuum شهادة توافق أو اعتمادًا. حالة التنفيذ لكل بند موجودة في `INTEGRATION_STATUS_V070_AR.md`.


## مراجع IFC authoring في v0.8.0

- [IfcOpenShell project.create_file](https://docs.ifcopenshell.org/autoapi/ifcopenshell/api/project/index.html): إنشاء ملف IFC واختيار IFC4X3 schema token.
- [IfcOpenShell unit.add_si_unit](https://docs.ifcopenshell.org/autoapi/ifcopenshell/api/unit/add_si_unit/index.html) و[unit.assign_unit](https://docs.ifcopenshell.org/autoapi/ifcopenshell/api/unit/assign_unit/index.html): إنشاء وحدات SI وتعيينها للمشروع.
- [IfcOpenShell geometry.add_wall_representation](https://docs.ifcopenshell.org/autoapi/ifcopenshell/api/geometry/add_wall_representation/index.html): تمثيل الحائط المستطيل المبثوق داخل Body context.
- [IfcOpenShell geometry.edit_object_placement](https://docs.ifcopenshell.org/autoapi/ifcopenshell/api/geometry/edit_object_placement/index.html): تعيين Object Placement بمصفوفة 4×4 ووحدات صريحة.
- [IfcOpenShell spatial.assign_container](https://docs.ifcopenshell.org/autoapi/ifcopenshell/api/spatial/assign_container/index.html): إسناد المنتج إلى IfcSpatialStructureElement.

تمت مراجعة واجهات التوثيق لهذه الجولة، لكن IfcOpenShell نفسه لم يُثبّت في بيئة البناء؛ لذلك مراجع API لا تعني أن مولّد IFC خضع لتشغيل حي أو IFC schema/IDS validation.
