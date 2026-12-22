# Parametric Geometry & Regeneration Engine — dev.5

## النطاق الحالي

- Sketch points and line segments.
- Constraints: fixed, horizontal, vertical, coincident, distance, equal_length, parallel, perpendicular.
- Feature operations: box، cylinder، sphere، closed polygon extrusion، Boolean cut/fuse/common، rigid transform.
- Directed feature dependencies with deterministic topological ordering and cycle/missing-ref rejection.
- Transactional recompute: لا ينشر المستند الجديد إلا بعد نجاح كل Features وفحص BREP.
- JSON manifest يحفظ الوحدات والمصادر والرسومات والقيود والعمليات ومدخلاتها.
- Manifest restore يعيد تعريف النموذج ثم يعيد توليد BREP؛ لا يخزن STEP/BREP blobs داخل manifest النصي نفسه.

## التكامل

1. تنفذ مرحلة Architecture قراءة الـmanifest وإعادة توليد BREP.
2. يتحقق `SolidDocument.validate()` من سلامة المجسمات.
3. يسجل `body_to_element_mapping` علاقة صريحة بين كل Body ومعرّف BIM.
4. تتحقق مرحلة BIM Exchange أن العناصر المشار إليها موجودة في Canonical BIM Element list.
5. تستطيع مرحلة Construction اشتقاق Native Solid Volume من BREP بوحدة mm3 مع ربط السجل ببصمة مصدر مرحلة الهندسة.

## الضوابط

- لا يتم إنشاء حافة غير موجودة في Sketch؛ كل ضلع من حدود Extrusion يجب أن يقابله Segment مؤلف بالضبط.
- Fully-constrained مطلوب افتراضياً. يمكن السماح بنموذج under-constrained بشكل صريح فقط وتظهر ملاحظة في التقرير.
- لا تقبل التحويلات غير الصلبة مثل Scale/Shear/Reflection في أمر Rigid Transform.
- تبقى هندسة المستند الحالي سليمة إذا فشل Recompute لاحق.
- بصمة النموذج تشمل الوحدات والسماحية والعمليات والـSketch solve digests وحجوم BREP الكمية؛ ولا تعتبر وحدها برهاناً على تطابق topology في كل الحالات.

## القيود الحالية

- Sketch kernel لا يحتوي بعد على Arc/Circle/Spline constraints أو tangency/radius/equal angle/full constraint solver عام.
- لا توجد Persistent Topological Naming/Face-edge tracking مكتملة عند تعديل features.
- Extrusion يعتمد closed polygon profile وليس sketch surface عام.
- Fillet/Chamfer/Loft/Sweep/Pattern وAssembly constraints غير مكتملة.
- لا توجد مقارنة ضد CAD kernels تجارية على مجموعة ملفات مشتركة.

## الاختبار النموذجي

`examples/v095_parametric_architectural_demo.py` ينشئ Sketch حائط مضبوطاً، يبني Extrusion، ينشئ أداة فتحة الباب، ينفذ Boolean Cut، يحفظ manifest، يعيد بناءه، ويصدر STEP bundle ثم يعيد فتحه. هذه حالة هندسية اصطناعية لا تمثل اعتماداً معمارياً.
