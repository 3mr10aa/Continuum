# Continuum Engineering Reconstruction Engine — v0.2.0

نواة هندسية قابلة للتشغيل والتدقيق لمعالجة مخططات 2D وبناء نماذج 3D بارامترية أولية. هذا الإصدار يركز على تقوية قراءة DXF، حفظ مصدر كل عنصر، وفحص Fidelity والقبول. ليس منتج BIM مكتملًا ولا أداة لاعتماد رسومات تنفيذية.

## تغييرات جوهرية في v0.2.0

- إصلاح Python 3.10: إزالة `enum.StrEnum` وتغيير متطلب Python إلى `>=3.10`.
- مسار قراءة ثلاثي المراحل: `ezdxf.readfile` ثم `ezdxf.recover.readfile` ثم قارئ ASCII salvage عند فشل الاثنين.
- فك INSERT وMINSERT والبلوكات المتداخلة مع حفظ block path ومصفوفات التحويل وبيانات INSERT الخام.
- دعم DIMENSION كعنصر مستقل مع قياسه، ومحاولة استخراج الرسومات المرتبطة به من anonymous geometry block.
- دعم/حفظ LINE وLWPOLYLINE وPOLYLINE وCIRCLE وARC وTEXT وMTEXT وATTRIB وPOINT وSPLINE وELLIPSE وLEADER وSOLID وHATCH وDIMENSION؛ والكيانات الأخرى تحفظ كـ UNKNOWN بدل إسقاطها بصمت.
- تقريب bulge arcs وSPLINE وELLIPSE لأغراض المعاينة مع الاحتفاظ ببيانات DXF الخام وإظهار ذلك في سجل التحذيرات.
- حفظ الإحداثيات الخام وسمات DXF الأصلية المتاحة، طبقة المصدر، Layout، معرّف الكيان، مسار البلوك، وسلسلة التحويل. لا ينفذ القارئ Snap أو Healing تلقائيًا.
- وحدات مجهولة تُرفض ما لم يقدم المستخدم وحدة صريحة أو معايرة `mm per raw unit`.
- Fidelity لكل عنصر: Hausdorff distance، فرق الطول، فرق المساحة، وIoU. للخطوط لا يتم اختراع مساحة: يتطلب IoU/فرق مساحة عرض مقارنة صريحًا (سماكة أو corridor معلوم).
- درجات اليقين: observed / derived / inferred / assumed / approved. الانتقال إلى approved يتطلب سجل اعتماد بشري صريح.
- حالات القبول: REJECTED / REVIEW_REQUIRED / STRUCTURE_VALID / GEOMETRY_CHECKS_PASSED. اجتياز الفحوص لا يعني المطابقة.
- تصدير GLB وOBJ مع تقارير preflight وmesh QA وacceptance.

## مسار قراءة DXF

1. المحلل القياسي `ezdxf.readfile`.
2. عند فشله: `ezdxf.recover.readfile`، والنتيجة تصنّف للمراجعة ولا تعتمد تلقائيًا.
3. عند فشل الاثنين: قارئ ASCII احتياطي محدود يحاول إنقاذ HEADER وENTITIES وBLOCKS، مع فك INSERT الأساسي والمتداخل وMINSERT وبيانات DIMENSION. لا يدعم هذا المسار Binary DXF أو كل خصائص DXF المتقدمة.
4. إذا لم ينتج أي هندسة، يكتب CLI تقرير رفض منظم بدل ترك استثناء غير معالج.

## المتطلبات

- Python 3.10 أو أحدث.
- Windows x64 أو Linux/macOS مع إصدارات المكتبات المتوافقة.

## التثبيت على Windows PowerShell

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip setuptools wheel
pip install -e ".[dev]"
pytest -q
```

يمكن استخدام Python 3.11 أو 3.12 أيضًا. لم يعد 3.11 شرطًا أدنى.

## فحص DXF

```powershell
continuum-engine inspect .\drawing.dxf --out .\inspection.json
```

ملف بوحدة معروفة لكن دون INSUNITS:

```powershell
continuum-engine inspect .\drawing.dxf --assume-unit mm --out .\inspection.json
```

ملف بلا وحدة، مع معايرة صريحة من بعد مرجعي موثوق:

```powershell
continuum-engine inspect .\drawing.dxf --calibration-mm-per-unit 1.0 --out .\inspection.json
```

لفحص Paper Space أيضًا:

```powershell
continuum-engine inspect .\drawing.dxf --include-paperspace --out .\inspection-all-layouts.json
```

`--calibration-mm-per-unit` تعني عدد المليمترات لكل وحدة خام في الملف. لا تستخدم قيمة تخمينية؛ احسبها من بُعد معروف وموثوق.

## بناء نموذج بارامتري

```powershell
continuum-engine build .\examples\synthetic_demo.json --out .\build-output --export-dxf
```

النواتج:

- `model.glb`
- `model.obj`
- `qa-report.json` و`qa-report.md`
- `preflight-report.json`
- `acceptance-report.json` حتى عند رفض البناء قبل إنشاء المجسمات
- `plan-outline.dxf` عند طلب `--export-dxf`

## Fidelity

يجب أن يحتوي المشروع على `reference_geometry.elements` بعناصر ذات IDs مطابقة لعناصر النموذج. يمكن تحديد الحدود التالية:

- `fidelity_tolerance_mm`
- `fidelity_length_tolerance_mm`
- `fidelity_area_tolerance_mm2`
- `fidelity_iou_min` بين 0 و1
- `fidelity_line_corridor_mm` لقياس IoU/فرق مساحة العناصر الخطية عندما لا تكون سماكة العنصر محددة ضمن المرجع نفسه.

الخطوط تقارن كخطوط في Hausdorff والطول. ويحسب IoU/فرق المساحة للخطوط فقط عند وجود عرض مقارنة صريح، وتظهر قيمة العرض المستخدمة في التقرير. لا يتم اختراع عرض أو سماكة.

## حدود يجب معرفتها قبل التشغيل على ملفات إنتاجية

- قارئ ASCII هو مسار إنقاذ وليس بديلًا كاملًا عن معيار DXF أو ezdxf. لا يدعم Binary DXF ولا يضمن كل كيانات الوكلاء/الامتدادات الخاصة.
- دعم DWG المباشر غير متوفر. حوّل DWG إلى DXF باستخدام أداة موثوقة مع الاحتفاظ بنسخة المصدر وسجل التحويل.
- XREF الخارجية غير المضمنة لا يمكن فكها؛ ستظهر كتقرير تحذير.
- دعم OCS/3D غير المستوي، الوحدات المختلفة داخل تعريفات البلوكات، MLEADER وخصائص CAD الخاصة يحتاج تحققًا إضافيًا؛ لا تُفسر نتيجة `REVIEW_REQUIRED` على أنها قبول.
- `STRUCTURE_VALID` تعني سلامة بنية البيانات فقط. `GEOMETRY_CHECKS_PASSED` تعني أن فحوصات الشبكات المحددة اجتازت، ولا تعني التطابق مع المخطط.
- `reference_geometry` المستقلة وحدود القبول ضرورية لأي ادعاء Fidelity. لا يتم استنتاج سماكات أو ارتفاعات مفقودة من صورة دون دليل.

## القاعة متعددة الاستخدامات

`configs/multipurpose_hall_template.json` يحفظ فقط المعلومات المتاحة بصورة مؤكدة، ويترك السماكات والارتفاعات والأبعاد غير المعروفة ضمن `unresolved`. لا تستخدم المثال الصناعي كمرجع لأبعاد القاعة.
