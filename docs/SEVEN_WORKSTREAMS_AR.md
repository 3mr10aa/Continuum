# المحركات السبعة — نطاق v0.5.0 وحدودها

هذا الملف يصف ما ينفذه الكود فعلًا في هذه الدفعة، لا ما نطمح إليه مستقبلًا.

## 1. المعماري

`stages/architecture_detail.py`
- حائط مركب من طبقات مواد وسماكات معلنة، مع حساب طول المحور وسماكة المجموع والحجم الإجمالي.
- فتحات مستضافة على حائط محدد، مع فحص تجاوز المحور/الارتفاع والتداخل بين الفتحات، وحساب الحجم الصافي فقط عندما لا توجد ملاحظات.
- قلبة سلم مع حساب ارتفاع القائمة وعمق النائمة ومجموع الراحة، ومقارنة مع حدود يمررها المشروع.
- `adapters/dxf.py` يقرأ كائنات DXF شائعة ويحفظ Handle/Layer/units وخصائص الكائن؛ التعيين الدلالي يتطلب خريطة صريحة.

**غير المنفذ:** بناء solids حقيقية، curved walls، junction topology، Curtain Wall authoring، اكتشاف الفتحات من رسم CAD تلقائيًا، تحويل تلقائي من DWG، فحص كود مباني محلي. ما زال DXF layer mapping صريحًا لا استدلالًا دلاليًا آليًا. أبعاد الجدار بالمليمتر على عقد هذا kernel، وتحتاج وحدة/تحويلًا مثبتًا من القارئ الأصلي.

## 2. المساحة والأرض

`stages/survey_adjustment.py`, `terrain.py`
- Weighted 2D least squares لمسافات بين نقاط ومشاهدات XY مستقلة، بتثبيت نقاط تحكم، وتقدير covariance وvariance factor وresiduals وredundancy.
- TIN Delaunay مع استعادة Breakline edges، وإدخال نقاط عينة واقعة على القطعة، والتحقق أن كل خط كسر أصبح حافة في المثلثات.
- رفض الشبكات غير المسندة/ناقصة redundancy أو breaklines المتقاطعة/غير القابلة للاستعادة.

**المضاف في v0.5.0:** تسوية مناسيب موزونة من فروق ارتفاعات مع Datum ثابت، كشف disconnected components، وتحويلات WGS84 geodetic↔ECEF↔ENU. **غير المنفذ:** ضبط 3D شامل، زوايا واتجاهات وTraverse/GNSS، covariance blocks، Robust outlier estimation، تحويلات CRS/Geoid عامة، حدود holes/voids، TIN عالي الحجم production-scale. طريقة الاستعادة الحالية موجهة لبيانات صغيرة/متوسطة وليست محرك triangulation عالي الأداء.

## 3. الإنشائي

`stages/fem.py`
- FEM خطي مرن ثنائي الأبعاد لعناصر Frame منشورية، 3 درجات حرية لكل عقدة، أحمال عقدية، عقد مثبتة بالكامل، إزاحات، ردود أفعال، قوى نهايات محلية وطاقة انفعال.
- تدقيق مستقل لاتزان قوى X/Y والعزوم، وفحص residual لدرجات الحرية الحرة.

**المضاف في v0.5.0:** FEM خطي لقضبان 3D pin-jointed مع إزاحات وردود أفعال وقوى محورية واتزان قوى مستقل. **غير المنفذ:** 3D frame/shell/plates/solids، member distributed loads، releases، semi-rigid supports، material/geometry nonlinearity، dynamics، mesh convergence، soil-structure interaction، تصميم/تحقق كود. هذا solver تعليمي/مرجعي محدود الحجم ولا يعتمد للتصميم التنفيذي.

## 4. MEP

`stages/mep.py`
- فحص اتصال الشبكة ومراجع العقد والأنظمة.
- حساب أقل مسافة بين مقطعين مستقيمين محدودين في 3D، وخلوص بين أغلفة أسطوانية عبر radii معلنة وقيمة خلوص مطلوبة.
- Darcy–Weisbach لفقد الضغط في مقطع ماسورة مفردة، مع احتساب الفواقد الثانوية المدخلة.
- إصلاح فحص AABB ليستخدم توسيعًا محافظًا عند طلب فجوة دنيا موجبة، لا تقليص صناديق الحدود.

**المضاف في v0.5.0:** حل continuity فريد لشبكات الشجرات مع رفض loop networks. **غير المنفذ:** solid clash عام بين أشكال حقيقية، fittings أو insulation تلقائية، loop hydraulic/air network solver، مضخات/مراوح، HVAC balancing، load flow كهربائي، short-circuit، lighting أو كود حريق. الانتقال turbulent uses Swamee–Jain approximation؛ منطقة الانتقال Re بين 2300 و4000 لا تُعامل كمجال موثوق منفصل.

## 5. BIM Interoperability

`stages/bim_roundtrip.py`, `adapters/ifc.py`, `adapters/ids.py`, `adapters/bcf.py`, `adapters/cobie.py`
- مقارنة normalized snapshots: GlobalId وIFC class/name/type وplacement وPsets وquantities والعلاقات والوحدات، وبصمة representation إن وفرها المصدر.
- IfcOpenShell adapter اختياري: فتح IFC4X3، snapshot منتجات وعلاقاتها ووحداتها وPsets، تشغيل validator CLI، كتابة/إعادة فتح الملف، ومقارنة snapshot.
- IfcTester adapter اختياري لتشغيل IDS رسميًا وإخراج JSON report.
- BCF XML adapter اختياري ينشئ/يقرأ Topics الأساسية.
- IfcFM adapter اختياري لاستخراج Workbook وفق preset COBie 2.4 أو COBie 3.

**المضاف في v0.5.0:** IfcOpenShell adapter يحسب SHA-256 لبصمة مثلثات tessellated geometry بعد canonicalization للإحداثيات والترتيب، ويغلق بوابة النجاح إذا غابت البصمة لأي عنصر. **حد مهم:** لا يوجد authoring mapper كامل من EngineeringElements إلى IFC. BCF لا يتضمن viewpoints أو component selections. COBie export لا يثبت semantic completeness. المكتبات الاختيارية غير مثبتة في بيئة الاختبار الحالية، لذلك لم تُشغّل على ملفات فعلية ولم يُعلن أي اعتماد رسمي للمطابقة.

## 6. التنفيذ

`stages/quantity_takeoff.py`, `stages/calendar_schedule.py`
- QTO بقواعد صريحة: property، axis_length، rectangular_area، rectangular_volume، count. كل كمية مقاسة (عدا count) تحتاج Evidence، ويصدر سجل اشتقاق digest.
- CPM بالاعتماديات مع أيام عمل وتقويم أسبوعي/إجازات محددة، ES/EF/LS/LF/Float والمسار الحرج وتاريخ الانتهاء.

**المضاف في v0.5.0:** UnitRate engine للتسعير حسب quantity name والوحدة والعملة وتاريخ الصلاحية ومصدر السعر؛ يرفض الغموض ولا يخترع سعرًا. **غير المنفذ:** حسابات solids دقيقة/خصومات مركبة تلقائية، قواعد قياس محلية، مكتبة أسعار سوقية محدثة، ضرائب/عملة صرف، إنتاجية، تعدد الموارد، resource leveling، تحديث تقدم فعلي، baselines، 4D/5D متكامل. يجب أن تكون أبعاد الخصائص متجانسة مع وحدة القاعدة؛ لا يوجد تحويل وحدات تلقائي داخل QTO.

## 7. Digital Twin

`stages/digital_twin_stream.py`
- مخزن SQLite دائم لأحداث القياس؛ مفتاح idempotency يجمع `source_system + external_event_id`.
- تكرار الحدث بنفس المحتوى لا يكرر الصف؛ إعادة استخدام المعرف بمحتوى مختلف ترفض كحالة تضارب.
- حفظ الوقت مع timezone، والتحقق من asset ID وmetric عند تمرير قائمة مسموحة.

**المضاف في v0.5.0:** تلخيص نافذة زمنية للقياسات ورصد فجوات زمنية مع صفر عينات مستوفاة. **غير المنفذ:** موصل حي MQTT/OPC-UA/BACnet/Modbus، إدارة أسرار/شهادات، device registry service، buffer خارجي وdead-letter، lifecycle workflow وCMMS/CAFM/ERP integration، سياسات أمن وتشغيل إنتاجية. `TelemetrySourceConnector` عقد واجهة وليس موصلًا متصلًا.

## 8. تدفق المشروع الموحد

`core/pipeline.py`
- DAG صريح؛ كل Node يعلن منافذ المدخلات والمخرجات ونوع كل مدخل.
- تحقق المشروع/المعرفات/الأنواع والدورات قبل التشغيل.
- تنفيذ موازٍ للأعمال المستقلة، نسخ معزول للمدخلات والبيانات الوصفية، وحجب التابع لفشل upstream مع استمرار المستقل.
- Digest للمدخلات والنتائج وManifest حتمي الترتيب.

هذه الطبقة لا تعرف دلالات الهندسة بذاتها؛ يجب على طبقة integration أن توفر artifacts صحيحة، وتربط المحركات في DAG مناسب، وتتحقق من وحدات/CRS/هويات كل artifact قبل تمريره. يتضمن `examples/unified_project_demo.py` مثالًا اصطناعيًا بثماني مراحل مترابطة؛ بصمة الـmanifest تربط أيضًا البيانات الوصفية المؤثرة على التنفيذ.
