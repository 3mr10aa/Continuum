# نتائج اختبارات Continuum Engine v0.2.0

بيئة الاختبار الحالية: Python 3.13.5، ezdxf 1.4.4، Shapely 2.1.2، NumPy 2.3.5، Trimesh 4.11.1.

| الاختبار | النتيجة |
|---|---|
| تحويل الوحدات | PASS |
| معايرة المقياس | PASS |
| رفض الوحدة المجهولة | PASS |
| قراءة DXF عادي | PASS |
| بناء نموذج GLB/OBJ | PASS |
| إبقاء قالب الصالة غير المكتمل مرفوضًا | PASS |
| كشف انحراف Fidelity | PASS |
| توسيع INSERT المتداخل والتحويل الدوراني/المقياسي | PASS |
| قراءة DIMENSION وgraphics | PASS |
| ASCII salvage عند فشل ezdxf/recover | PASS |
| معايرة وحدة مجهولة صراحة | PASS |
| Hausdorff والطول والمساحة وIoU | PASS |
| منع اعتماد approved بلا اعتماد بشري | PASS |
| حفظ الكيانات غير المدعومة كـ UNKNOWN | PASS |
| استخراج DIMENSION graphics في salvage | PASS |
| توسيع MINSERT array | PASS |
| توثيق transform chain وسجل before/after في ASCII salvage | PASS |
| تقرير قبول عند رفض البناء | PASS |
| إجمالي | **19/19 PASS** |

## ما الذي تثبته النتائج؟

تثبت هذه الاختبارات عمل المسارات البرمجية على عينات DXF اصطناعية أو مبنية داخل الاختبارات. لا تثبت توافق ملف `26-3` أو `plan-level1` أو ملفات الباني الحقيقي قبل اختبار الملفات نفسها.

## Python 3.10

تمت إزالة استخدام `enum.StrEnum` وتغيير `requires-python` وRuff target إلى Python 3.10. كما اجتازت ملفات المصدر الـ23 فحص قواعد اللغة عبر `ast.parse(feature_version=(3,10))`. بيئة التنفيذ المتاحة هنا Python 3.13؛ لذلك لم يتم تشغيل الاختبارات على مفسر Python 3.10 فعليًا في هذه الجلسة. يلزم اختبار تثبيت وتشغيل على Python 3.10 Windows قبل إعلان التوافق التشغيلي النهائي.
