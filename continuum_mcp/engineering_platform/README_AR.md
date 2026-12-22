# CONTINUUM Engineering Platform — v0.9.0-dev.3

طبقة محركات هندسية ونواة بيانات BIM مشتركة فوق v0.8.0.

## BIM Semantic Domain Core

`core/bim_domain.py` يقدم نموذجاً دلالياً محايداً عن برنامج التأليف:

- `BIMModel` لإدارة هوية المشروع وموارده.
- `ElementTypeDefinition` و`PropertySetDefinition` و`PropertyDefinition` لعقود الأنواع والخصائص.
- `SpatialContainer` لبنية الموقع والمبنى والأدوار والفراغات والمناطق.
- `MaterialDefinition` و`MaterialAssignment` للمواد والتركيب الطبقي.
- `Port`, `PortConnection`, `SystemDefinition` لطوبولوجيا الأنظمة والمنافذ.
- `BIMRelationship` للعلاقات الدلالية بين العناصر.
- `BIMProjectRepository` للحفظ الدائم والتحقق من سجل الأحداث.

تظل هندسة الشكل في `core/geometry_kernel.py` و`core/foundation.py`، والتحليل المتخصص في `stages/` و`engines/`، والتكامل الخارجي في `adapters/`.

## التشغيل

```powershell
$env:PYTHONPATH = "."
python -m pytest -q tests/engineering_platform
python examples/v092_bim_semantic_demo.py
```

حالة الإصدار: development / not_certified. وجود نموذج دلالي لا يعني IFC conformance أو اعتماداً هندسياً.
