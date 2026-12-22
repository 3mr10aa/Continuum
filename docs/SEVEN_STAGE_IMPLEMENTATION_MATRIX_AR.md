# مصفوفة تنفيذ دورة حياة BIM ذات المراحل السبع — dev.5

| المرحلة | مدخلات العقد | محركات منفذة ومتصلة | مخرجات المرحلة | بوابة الجودة | المتبقي قبل الاعتماد |
|---|---|---|---|---|---|
| 01 Site & Survey | CRS، Vertical Datum، Control Points، Boundary، Alignment، Epoch/Transform | Survey Control Network، Chainage، PROJ Transformer | دقة النقاط، المساحة، الأطوال، عملية التحويل وبصمتها | رفض CRS المفقود/النقاط غير الصالحة/التحويل غير المقبول | ملفات GNSS/Total Station فعلية، شبكة ضبط مرجعية، Geoid/Grid validation؛ XYZ مع CRS أفقي ثنائي الأبعاد يمرر Z كما هو ولا يحول Datum الرأسي |
| 02 Architecture & Parametric | Walls، Openings، Spaces، Parametric Manifest، body-to-element map | Wall/opening validation، space analysis، Sketch solver، Parametric Feature DAG، OCCT BREP | مساحات/حجوم، feature order، BREP validation، model digest، BIM identity map | رفض إعادة التوليد غير الصالح والروابط غير الصحيحة | Arcs/splines/advanced sketch constraints، persistent topology، Revit round-trip |
| 03 Structural | Frame 2D، Q4 plate، Tet4 solid، materials/loads/restraints | Linear 2D frame، Mindlin-Reissner MITC4، Tet4 linear elasticity | Displacements، reactions، stress/moments، equilibrium residual | فحوص اتزان/استقرار المحلّل، ثم review_required | General shell 6-DOF، nonlinear/contact/plasticity، code checks، benchmarks مستقلة واسعة |
| 04 MEP & Electrical | Graph edges/nodes، route boxes/segments، pipe data، ABC network | Connectivity، AABB/segment clearances، Darcy-Weisbach headloss، unbalanced ABC power flow | Network findings، clearances، hydraulic losses، voltage/losses/balance | أي clash/dangling/mixed junction/فشل اتزان حرج يفشل المرحلة | HVAC load/duct sizing، fire code، protection/fault/harmonics، neutral models، real Revit MEP |
| 05 BIM Exchange & Coordination | Semantic elements، property requirements، IFC/IDS paths، COBie contract، authoring spec، BCF | Internal requirements، optional IfcOpenShell authoring/validation، IDS/COBie، optional BCF-XML | Exchange checks، authoring report، findings، dependency links | فشل المتطلبات أو IFC/IDS/COBie يمنع التسليم | IfcOpenShell + IfcTester real runtime، IFC samples، GlobalId preservation، geometry semantic round-trip، BCF viewpoints/API |
| 06 Construction & Delivery | QTO rules/elements، activities، predecessors، calendars، BREP QTO switch | Evidence-backed QTO، Native BREP volume QTO، CPM calendar schedule | Quantity records + derivation digests، critical path، finish date | بيانات الكميات المفقودة/المخالفة تفشل القاعدة | 4D simulation، resource leveling، cost database، procurement/earned value، project-specific measurement rules |
| 07 Operations & Twin | Assets، allowed metrics، telemetry points/events | Telemetry validation، SQLite event store، idempotency | Quality findings، event history، persistent telemetry count | أي بيانات قياس غير سليمة تفشل البوابة | MQTT/OPC-UA/BACnet/Modbus connectors، CMMS/ERP، commissioning، alarm/security/access review |

## منطق الاعتماد

- `passed`: اجتازت الفحوص البرمجية المعرفة داخل المرحلة.
- `review_required`: اجتازت checks المحددة لكن بها فجوة تتطلب مراجعة هندسية/بيانات خارجية.
- `failed`: وجد فشل جودة صريح؛ لا تستهلك المراحل التابعة هذه المخرجات.
- `awaiting_approval`: توقف مقصود إلى حين تسجيل المراجع وسبب الموافقة والدليل.

`runtime_status=completed` يعني أن تنفيذ الـDAG انتهى؛ لا يعني أن كل Quality Gates مرت، ولا أن التصميم معتمد. تقرير القبول يحمل دائماً `professional_engineering_approval=false` و`production_certification=false`.

## عقود التكامل المهمة

- Parametric Manifest يُقرأ ويُطبع في مدخلات الخطة قبل التشغيل؛ لو أُدخل عبر ملف، محتواه SHA-256 يدخل في Cache key، لذا تغيير الملف في نفس المسار يلغي صلاحية Cache القديمة.
- المرحلة 02 تنتج body-to-element map. المرحلة 05 تتحقق أن كل Element ID المشار إليه موجود في النموذج الدلالي.
- المرحلة 06 تستطيع استهلاك حجم BREP بوحدة mm3، وتربط السجل ببصمة ناتج مرحلة 02 وبصمة اشتقاق مستقلة.
- كل مرحلة تسجل `dependency_digests` للمخرجات التي استهلكتها.

## نموذج تشغيل جاهز

يوجد عقد JSON اختباري قابل للتعديل في:

`overlay/examples/data/continuum-seven-stage-demo-payload.json`

تشغيله:

```powershell
python examples/v095_seven_stage_bim_lifecycle_demo.py `
  --payload-json examples/data/continuum-seven-stage-demo-payload.json `
  --project-id MY-PROJECT `
  --run-id RUN-001 `
  --output-dir .\artifacts\MY-PROJECT
```

يحتوي الملف على بيانات synthetic للتجربة فقط. يجب استبدال CRS/Datum والمواد والأحمال والهندسة والـQTO rules ببيانات المشروع الحقيقية ومراجعتها قبل أي استخدام مهني.
