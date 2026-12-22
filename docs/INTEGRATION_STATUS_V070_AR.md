# حالة التكامل والاختبار — v0.7.0

| الهدف | التنفيذ في الحزمة | ما اختُبر فعليًا هنا | ما يمنع إعلان الجاهزية الإنتاجية |
|---|---|---|---|
| OpenCascade | OCP BREP, Boolean, heal, STEP IO | أجسام BREP فعلية وFuse/Cut/Common وSTEP export/import على OCP 7.9.3.1 | ملفات CAD معقدة، تحويل DWG/DXF، kernels مستقلة، قياس tolerance على مشروع حقيقي |
| IFC Native | IfcOpenShell services, schema CLI, IfcTester CLI, BCF preflight, COBie extract | اختبارات mock للـCLI، BCF package fixtures، COBie source-preserving CSV fixture | IfcOpenShell وIfcTester غير مثبتين، لا IFC/IDS golden files، ولا XSD BCF كامل |
| Independent Solvers | Analytical beam reference + 1D EB FEM + external JSON bridge | FEM عند 1/2/4/8 elements مقارنة بالحل المغلق؛ external bridge fixture | لم تُشغّل CalculiX/OpenSees/Code_Aster، ولا FEM 3D shell/solid أو design code |
| Geometric Round-trip | Mesh fingerprint, Hausdorff vertex cloud, bijection, face connectivity, manifold checks | اختبارات تطابق، تفاوت، تبديل ترتيب، اختلاف connectivity، ووحدات | Surface Hausdorff كامل، NURBS/BREP round-trip، مقارنة برامج مستقلة |
| Persistent Evidence | SQLite WAL, hash chain, triggers, HMAC, atomic batch, backup/export | إعادة فتح، تزامن 4 كتاب، rollback، update/delete رفض، كشف العبث، HMAC وbackup | WORM خارجي، public-key signature، multi-tenant authorization، secret management وDR deployment |

## البيئة المستخدمة

- Python 3.13.5.
- إعادة تشغيل نهائية لمجموعة الاختبارات الموثقة (`PYTHONPATH=. python -m pytest -q tests/engineering_platform`): **142 passed**.
- إعادة تشغيل مثال التحقق الأصلي من الصفر: STEP export/import صالح، وFEM analytical benchmark ناجح، وMesh round-trip ناجح، وسلسلة Evidence صالحة.
- فحص صياغة Python باستخدام Grammar 3.10: **73 ملفًا، 0 أخطاء**؛ هذا فحص صياغي وليس تشغيلًا على Python 3.10.
- OCP 7.9.3.1 متاح ومختبر فعليًا.
- IfcOpenShell: غير متاح.
- IfcTester: غير متاح.
- SciPy متاح لتسريع nearest-neighbor mesh checks؛ يوجد fallback محدود عند غيابه.
- محاولة تثبيت IfcOpenShell/IfcTester من PyPI أثناء هذه الجولة فشلت بسبب DNS غير متاح في بيئة التنفيذ، لا بسبب فشل الكود.

## بوابات الدمج

1. تشغيل `pytest` الكامل للحزمة ثم كل اختبارات مستودع Continuum.
2. تثبيت/قفل إصدارات IfcOpenShell وIfcTester على نظام التشغيل المستهدف.
3. إضافة IFC4.3 golden files وIDS positive/negative fixtures وBCF schema fixtures وCOBie workbook corpus.
4. تشغيل Round-trip في تطبيقين مستقلين على الأقل وتسجيل الهندسة والدلالات والـGlobalIds والوحدات.
5. تشغيل bridges حقيقية إلى محللات مستقلة ومقارنة benchmark corpus.
6. اعتماد Evidence database backup/restore، OS ACLs، HMAC key rotation، ونسخ خارجية.
7. مراجعة نتائج كل تخصص بواسطة مهندس مختص؛ لا يوجد auto-approval للتصميم.
