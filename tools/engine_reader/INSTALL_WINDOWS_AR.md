# تثبيت وتشغيل Continuum Engine v0.2.0 على Windows

1. ثبّت Python 3.10 x64 أو 3.11/3.12 x64.
2. افتح PowerShell داخل مجلد المشروع.
3. نفّذ:

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip setuptools wheel
pip install -e ".[dev]"
pytest -q
```

4. افحص ملف DXF:

```powershell
continuum-engine inspect .\drawing.dxf --out .\inspection.json
```

إذا كانت وحدة الرسم معروفة لكن `$INSUNITS` غير مضبوط:

```powershell
continuum-engine inspect .\drawing.dxf --assume-unit mm --out .\inspection.json
```

إذا كانت الوحدة غير معروفة، استخدم معايرة هندسية موثوقة:

```powershell
continuum-engine inspect .\drawing.dxf --calibration-mm-per-unit 1.0 --out .\inspection.json
```

القيمة `1.0` مجرد مثال؛ يجب حساب القيمة الصحيحة من بُعد معلوم في الرسم.

5. جرّب النموذج الصناعي الاصطناعي:

```powershell
continuum-engine build .\examples\synthetic_demo.json --out .\demo-output --export-dxf
```

ستجد `model.glb` و`model.obj` و`acceptance-report.json` وتقارير QA.

## عند فشل قراءة DXF

المحرك يجرب القارئ القياسي، ثم ezdxf recovery، ثم ASCII salvage. إذا فشلت كل المسارات، ينشئ CLI تقريرًا بحالة `REJECTED` في ملف `inspection.json` بدل ترك traceback غير منظم. ملف Binary DXF غير مدعوم في مسار الإنقاذ النصي.

لا تعتمد أي ملف بحالة `REVIEW_REQUIRED` قبل مراجعة التشخيصات ومقارنة النتيجة بالمصدر.
