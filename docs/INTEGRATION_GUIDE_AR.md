# دليل الدمج الآمن — v0.4.0

## 1) قبل الدمج

- خذ نسخة كاملة من مستودع Continuum، ويفضل branch/tag منفصل.
- افحص حالة Git وسجّل commit الحالي.
- هذه الحزمة Overlay: تستهدف مجلد `continuum_mcp/engineering_platform` واختبارات `tests/engineering_platform` فقط. لا تدمجها فوق إصدار غير معروف قبل مراجعة الـdiff.

## 2) تطبيق Overlay

من PowerShell:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\apply_overlay.ps1 -RepositoryRoot 'C:\Path\To\Continuum\engine'
```

السكربت ينسخ المجلدين المستهدفين ويحتفظ بنسخة احتياطية بالتوقيت إذا كان المجلد موجودًا. راجع المسارات قبل التشغيل.

## 3) الاختبار

من مجلد المحرك:

```powershell
python -m pytest -q tests/engineering_platform
```

ثم شغّل كامل اختبارات المشروع، وليس اختبارات Overlay وحدها. لا تعتمد النتائج إن كانت نسخ Python أو Pydantic أو القارئات الأصلية مختلفة عن بيئة الإنتاج.

## 4) الاعتماديات الاختيارية

راجع `requirements-optional.txt`. لا تثبّت كل شيء تلقائيًا على جهاز المستخدم؛ اختر ما يحتاجه المشروع، وثبّت إصدارات مصادقًا عليها في lockfile منفصل. يجب التحقق من توافق إصدار IfcOpenShell مع Python والمنصة.

## 5) ربط قارئ CAD/BIM الأصلي

على adapter الأصلي أن يمرر لكل عنصر:

- ID ثابت من المصدر (DXF handle أو IFC GlobalId أو GUID mapping موثق).
- الهندسة دون تعديل صامت، مع CRS/placement/OCS-WCS معروف.
- وحدة القياس ونوعها، وdatum الأفقي/الرأسي عند الحاجة.
- Evidence/source path/source digest/handle/line أو entity ID.
- الثقة وحالة الاعتماد منفصلة عن الاستنتاجات.

لا تحول اسم layer إلى `wall` أو `duct` تلقائيًا من غير mapping واضح ومراجع. احتفظ بالكائن الأصلي والبيانات التي لم تفهمها.

## 6) ربط محرك بمشروع واحد

مثال موجز على تدفق مشروع عام؛ كل مرحلة مسؤولة عن نوع artifact الذي تستقبله وتنتجه:

```python
from continuum_mcp.engineering_platform.core.pipeline import (
    PipelineArtifact, PipelineNode, run_project_pipeline,
)

source = PipelineArtifact(
    artifact_id="cad-source-v1",
    project_id="PROJECT-001",
    kind="cad_snapshot",
    payload={"drawing_id": "A-001", "unit": "mm"},
)

plan = [
    PipelineNode(
        id="architecture-model",
        output_kind="architectural_model",
        input_bindings={"drawing": "cad-source-v1"},
        required_kinds={"drawing": "cad_snapshot"},
        executor=lambda ctx: {
            "project": ctx.project_id,
            "source_digest": ctx.inputs["drawing"].digest,
        },
    ),
    PipelineNode(
        id="quantity-review",
        output_kind="quantity_review",
        input_bindings={"model": "architecture-model"},
        required_kinds={"model": "architectural_model"},
        executor=lambda ctx: {"model_digest": ctx.inputs["model"].digest},
    ),
]

result = run_project_pipeline("PROJECT-001", [source], plan, max_workers=2)
assert result.status == "succeeded"
print(result.manifest_digest)
```

هذا المثال يوضح إدارة الاعتماديات والبصمات فقط؛ executor هنا مثال وليس محرك CAD/BIM حقيقيًا. في التطبيق، استبدل lambda بدوال تحويل/حساب تمت مراجعتها واختبارها.

## 6.1) تشغيل المثال الشامل

من داخل `overlay`:

```powershell
$env:PYTHONPATH = "."
python examples/unified_project_demo.py --telemetry-db .\continuum_demo_telemetry.sqlite
```

المثال يبني DAG بثماني مراحل ويستعمل بيانات اصطناعية معلّمة. يتوقع `status=succeeded` ووجود manifest digest؛ عند تكرار التشغيل بنفس قاعدة SQLite، يجب أن يكون حدث القياس duplicate آمنًا لا صفًا جديدًا. لا تخلط هذا النجاح مع استيراد DWG/IFC أو تكامل حي؛ المثال لا يقوم بهما.

## 7) تفعيل خيارات المحركات

- Structure: `EngineContext.options["structural_frame"]` مع `nodes`, `members`, `supports`, `loads`.
- Survey: `survey_adjustment` مع initial/fixed coordinates ومشاهدات Distance/Coordinate.
- MEP: `mep_clearance_segments`, `mep_required_clearance`, `mep_pipe_calculations`.
- Construction: `quantity_rules`, `schedule_activities`, `schedule_project_start`, `work_calendar`.
- BIM: `ifc_path`, `ifc_roundtrip_output`, `ids_path`, `bcf_import_path` أو `bcf_export`, و`cobie_export`.
- Digital Twin: `telemetry_event_store_path`, `telemetry_event_batch`, و`allowed_telemetry_metrics`.

راجع توقيعات dataclasses داخل `stages/` قبل توليد payload من adapter أصلي. لا تُمرر أي رقم قبل ضمان وحدة القياس والمرجع المكاني.

## 8) قواعد عدم فقد البيانات

1. لا تكتب فوق snapshot المصدر أثناء التحليل.
2. استخدم `ProjectStore.commit` أو مسار الحفظ المعتمد في المشروع للتغييرات، وليس الكتابة المباشرة من UI أو Solver.
3. `inferred` و`assumed` لا يصبحان `approved` تلقائيًا.
4. سجل نسخة المحلل والمدخلات والبصمات والتسامحات ومخرجاته.
5. أي تعذر في الوحدة أو CRS أو الهوية أو صلاحية الشبكة ينتج finding/blocker، لا تخمين.
6. عند تغيّر المصدر، أعد الحساب فقط للمراحل المتأثرة بحسب digest مع الاحتفاظ بإصدار النتائج السابقة.

## 9) ما لا ينبغي تفعيله حاليًا

لا تستخدم FEM الحالي لتصميم مبنى، ولا QTO لتسعير تعاقدي دون قواعد قياس معتمدة، ولا IFC adapter للتسليم الرسمي قبل اختبار ملفات معيارية، ولا Digital Twin لربط BMS حي قبل تصميم أمن الشبكة وإدارة الأسرار والمراقبة والاستعادة.
