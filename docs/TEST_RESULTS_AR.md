# نتائج الاختبارات — CONTINUUM v0.8.0 + v0.9.0-dev.1 + v0.9.0-dev.2

## Regression على خط الأساس

- اختبارات v0.8.0 الأصلية: **164 passed**.
- ملف الاختبارات الأصلي وبنيته محفوظان داخل الحزمة.

## اختبارات dev.1

- الملف: `overlay/tests/engineering_platform/test_v090_engineering_extensions.py`.
- النتيجة: **19 passed**.
- تشمل DXF curves/Bulges/INSERT، Shell FEM مع Navier reference، Unbalanced ABC، IFC dependency + COBie project contract، وSQLite persistent DAG runtime.

## اختبارات dev.2 — Foundation Layer

- الملف: `overlay/tests/engineering_platform/test_v091_foundation_layer.py`.
- النتيجة: **26 passed**.
- تشمل dimensional units، spatial transform graph، رفض التحويل الملتبس، Geometry polygon/mesh QA، FoundationProject provenance/approval، GroundModel/TIN/boreholes، تخزين وإعادة بناء typed project، وProjectGraph عميق.

## المجموعة الكاملة

- الأمر: `PYTHONPATH=overlay python -m pytest -q overlay/tests/engineering_platform`
- النتيجة: **209 passed**.
- بيئة التشغيل: Linux / Python 3.13.5.
- Python 3.10 Grammar: **89 ملف Python**، 0 أخطاء.
- `compileall`: نجح.
- مثال `v091_foundation_demo.py`: نجح، ونجحت إعادة بناء Snapshot وتطابق digest.
- مخطط `continuum-foundation-v1.schema.json`: تم التحقق منه ثم اختبار Snapshot canonical مسترجع من SQLite بنجاح.

## الاعتماديات المتاحة في بيئة البناء

- ezdxf 1.4.4، NumPy 2.3.5، openpyxl 3.1.5.
- IfcOpenShell وIfcTester غير مثبتين.
- لم يتم إنشاء/فتح IFC أصلي أو تشغيل EXPRESS/IDS أو IFC native round-trip.

## التحفظ

نجاح 209 اختباراً يثبت نتائج Fixtures والاختبارات المحددة فقط. لا يمثل شهادة هندسية، ولا اعتماد IFC/COBie، ولا إثبات توافق Windows، ولا تحققاً من ملفات مشروع BIM/CAD فعلية غير مرفقة. يظل v0.8.0 آخر إصدار أساس معتمد.
