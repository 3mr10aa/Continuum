# CONTINUUM v0.9.0-dev.5 — Cumulative Engineering Overlay

هذه الحزمة تراكمية فوق مستودع v0.8.0. لا تحتوي على نسخة بديلة كاملة من المستودع الأساسي؛ بل ملفات Overlay ومسار دمج مع نسخ احتياطية.

## أبرز تغييرات dev.5

- Parametric Sketch/Feature graph مع constraints، topological ordering، transactional recompute، وmanifest rehydration.
- Seven-stage BIM Lifecycle دائم باستخدام SQLite DAG، Approval Gates، Quality Gates، event history، dependency digests وcontent-addressed caching.
- ربط Parametric BREP في مرحلة العمارة بعناصر BIM الدلالية، والتحقق من الروابط في مرحلة التبادل.
- اشتقاق QTO من أحجام BREP الفعلية ببصمة مرحلة التصميم كدليل مصدر.
- دمج Frame 2D + Q4/MITC4 Plate + Tet4 Solid في مرحلة Structural.
- ربط IfcOpenShell Native Authoring اختيارياً؛ الاختبار في هذه الدفعة استخدم API fake adapter فقط.
- دعم CRS/datum operations عبر pyproj/PROJ مع رفض Ballpark operations.

## التشغيل

```powershell
$env:PYTHONPATH = "."
python -m pytest -q tests/engineering_platform
python examples/v095_parametric_architectural_demo.py
python examples/v095_seven_stage_bim_lifecycle_demo.py
```

راجع `../README_AR.md` وتقرير التسليم لمصفوفة النطاق والقيود.
