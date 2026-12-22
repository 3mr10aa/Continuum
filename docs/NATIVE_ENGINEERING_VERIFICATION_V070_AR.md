# الهندسة والتحقق الأصلي — v0.7.0

## 1) OpenCascade BREP

المحول `adapters/opencascade.py` يتعامل مع OCP/OCCT مباشرة، وليس مع Mesh تقريبي. يوفر:

- إنشاء Box وCylinder.
- عمليات Boolean: `fuse`, `cut`, `common`، مع fuzzy tolerance اختياري ومتحقق منه.
- `BRepCheck_Analyzer` لصلاحية الشكل و`ShapeFix_Shape` للإصلاح المبدئي.
- استخراج عدد Solids/Shells/Faces/Edges/Vertices، وSurface Area، وVolume، وCenter of Mass، وBounding Box.
- قراءة وكتابة STEP عبر `STEPControl_Reader/Writer`.

**نطاق الوحدة:** واجهة v0.7.0 مقيدة إلى mm. قيم الحجم بالـmm³ والمساحة بالـmm². لا يتم تحويل وحدات المشروع آليًا؛ يجب التحويل قبل إنشاء الشكل. كُتب اختبار STEP ثم قراءته مجددًا في نفس نواة OCCT، وتحققنا من حجم الجسم ومن تصريح `SI_UNIT(.MILLI.,.METRE.)` في الملف.

**ما لم يُنفّذ بعد:** DXF/DWG semantic-to-BREP reconstruction، Assembly graph، fillet/chamfer/offset/shell/loft production workflow، healing على ملفات تالفة حقيقية، مقارنة STEP بين kernels متعددة، وتحقيق tolerance stack-up صناعي.

## 2) IFC Native Services

`adapters/ifc_services.py` يقدم:

- فتح IFC مع فحص وجود الملف ومطابقة schema اختيارية.
- تنفيذ `python -m ifcopenshell.validate` مع EXPRESS rules وJSON output.
- تنفيذ `python -m ifctester <ids> <ifc>` وإنتاج HTML اختياري.
- فحص BCF ZIP: أسماء أعضاء مكررة، مسارات غير آمنة، CRC، `bcf.version`، XML الخاص بـmarkup، ووجود ملفات viewpoints/snapshots المشار إليها.
- استخراج Component-oriented CSV من `IfcElement` مع GlobalId وخصائص معروفة؛ الحقول التي لم يثبت مصدرها تظل فارغة ويظهر عدّاد النواقص.

**حدود المطابقة:** فحص BCF هنا package-integrity preflight وليس XSD validation كاملًا. CSV الناتج extract مساعد وليس COBie-certified workbook. لا يوجد IFC golden corpus في بيئة البناء، كما أن IfcOpenShell وIfcTester غير متاحين محليًا بسبب تعذر الاتصال بمستودع الحزم. يلزم تثبيتهما وتشغيل ملفات IFC4.3 وIDS إيجابية وسلبية قبل اعتماد هذا المسار.

## 3) Solver Verification

`core/benchmark_suite.py` يضيف نموذج Euler-Bernoulli cantilever analytical reference:

\[
\delta_{tip}=\frac{PL^3}{3EI},\qquad M_{fixed}=PL
\]

ويقابله محلل FEM مستقل داخل الحزمة باستخدام عناصر Euler-Bernoulli ذات cubic Hermite interpolation وتجميع مصفوفة الصلابة العالمية وحل Gaussian elimination مع partial pivoting. اجتاز مرجع الحل المغلق عند 1 و2 و4 و8 عناصر ضمن tolerance الاختبار.

كما يوفر `ExternalJSONSolver` بروتوكولًا عامًا لتشغيل bridge إلى محلل خارجي. البروتوكول يمرر Benchmark JSON على stdin ويتوقع نتيجة JSON على stdout. لا يستخدم `shell=True`، ويطبّق timeout، ويتحقق من الوحدات والقيم finite.

**حدود مهمة:** لم يتم تشغيل CalculiX أو OpenSees أو Code_Aster في بيئة البناء. محلل beam fixture ليس محلل FEM عامًّا، ولا يحل shell/solid/nonlinear/modal/design codes. لا يُعلن أي Solver معتمدًا؛ المقارنة تعطي `not_certified` دائمًا.

## 4) Geometric Round-trip

`core/geometric_roundtrip.py` يقبل MeshSnapshot مثلثيًا مع units وsource format وبصمة مصدر اختيارية. يحسب:

- بصمة canonical للمثلثات لا تتأثر بترتيب الوجوه أو winding.
- symmetric vertex-cloud Hausdorff metric.
- مطابقة one-to-one للرؤوس (مع SciPy KDTree اختياريًا، أو fallback محدود الحجم).
- مطابقة Face connectivity بعد mapping.
- مقارنة manifold/topology counts.

لا يقبل التقرير اختلاف الوحدات أو تغيّر اتصال الأوجه أو فشل one-to-one mapping. يجب إعلان tolerance بوحدة النموذج.

**حدود:** Vertex-cloud Hausdorff ليس Surface Hausdorff؛ وقد لا يلتقط كل انحراف بين الرؤوس داخل سطح منحني أو اختلافات NURBS/parameterization. يلزم tessellation tolerance موحد وsurface-distance kernel ومقارنة BREP/IFC semantics قبل round-trip اعتماد متعدد البرامج.

## 5) Persistent Evidence

`core/persistent_evidence.py` ينفذ:

- SQLite WAL وكتابة تسلسلية بـ`BEGIN IMMEDIATE` لتجنب سباقات الكتابة.
- Hash-chain يربط كل حدث بسابقه، ويدعم payload JSON ومصدر SHA-256.
- Triggers تمنع UPDATE/DELETE المعتاد؛ `verify()` يكشف التغيير المباشر في الصفوف.
- `append_batch()` ذري، و`backup_to()` يستعمل SQLite backup API، و`export_json()` يخرج سجلًا قابلًا للأرشفة.
- HMAC-SHA256 اختياري بمفتاح مشترك لا يقل عن 256 bit ومعرّف مفتاح. يمكن التحقق من توقيع كل حدث عند إعادة فتح قاعدة البيانات بالمفتاح نفسه.
- صلاحيات ملف قاعدة البيانات 0600 على POSIX عند الإمكان.

**حدود الأمن:** HMAC ليس توقيعًا عامًا/خاصًا؛ أي شخص يملك المفتاح يستطيع إنشاء توقيع صحيح. حماية SQLite ليست WORM أو مقاومة مسؤول نظام خبيث؛ يمكنه حذف triggers أو استبدال الملف. استخدم OS ACLs/Secret Manager، ونسخًا احتياطية خارج الجهاز، وتوقيعًا غير متماثل/خدمة ختم زمني عند الحاجة التنظيمية.

## كيفية تشغيل مثال الجولة

```powershell
cd overlay
$env:PYTHONPATH = "."
python examples/v070_native_verification_demo.py
```

المثال ينشئ BREP box، ينفذ Boolean، يصدر STEP ويعيد قراءته، يقارن FEM beam مع reference analytical، يقارن Mesh snapshots، ثم يسجل بصمة ملف STEP في Evidence Ledger دائم ويفحص سلسلة الدليل.
