# RUNBOOK — دليل التشغيل الحقيقي

كل ملف مذكور هنا موجود **جوه الأرشيف**، وفيه تست (`tests/test_all.py` → `test_runbook_paths_exist`) بيقع لو أي مسار هنا مش موجود.
كل الأرقام هنا متاخدة من تشغيلة حقيقية لـ `scripts/demo.py`، ومخرجاتها كاملة في `examples/demo_output/`.

حالة كل جزء:

| الجزء | الحالة |
|---|---|
| بروتوكول MCP، التحقق، الكميات، DXF أوفلاين، الذاكرة | ✅ اشتغل واتجرب (التستات + العرض) |
| عميل APS وخط DWG → Revit | ✅ اتجرب على محاكاة APS بس · ⏳ محتاج توكن حقيقي |
| `tools/resources/extract_entities.lsp` | ⏳ ماتجربش على محرك AutoCAD حقيقي |
| `revit_appbundle/` (C#) | ⏳ ماتبناش ولا اشتغل |
| `desktop_bridge/` (AutoCAD + Civil 3D) | ❌ UNVERIFIED: ماتبناش ولا اشتغل ولا مرة. أي كلام عنه كلام لحد ما يتحط ملف دليل في `examples/bridge_evidence/` (القسم 4) |
| تستات ويندوز | ⏳ متجهزة في `.github/workflows/ci.yml`، ومحتاجة تشتغل هناك |

---

## 0. المتطلبات
- Python 3.10 أو أحدث، ومفيش أي مكتبات تتسطب.
- عشان السحابة: `APS_ACCESS_TOKEN`، أو `APS_CLIENT_ID` و`APS_CLIENT_SECRET`.
- عشان الجسر والـ appbundle: ويندوز، و.NET 8 SDK، وAutoCAD أو Civil 3D أو Revit 2026.

## 1. التستات (أي نظام)
```bash
cd autodesk-mcp
python -m unittest -v tests/test_all.py
```
المتوقع: كل التستات تعدي `OK`. على ويندوز من PowerShell نفس الأمر بالظبط.
لو حاجة وقعت على ويندوز، ابعت الـ traceback كامل.

## 2. العرض الكامل من غير Autodesk
```bash
python scripts/demo.py
```
ده اللي طلع فعلاً (النسخة المحفوظة):
```json
{"model": {"walls": 5, "openings": 4, "columns": 4}, "verify_ok": true, "walls_m": 47.6,
 "dxf_roundtrip": true, "cloud_dryrun": "draft_ready_for_engineer_review",
 "revit_roundtrip": true, "aps_calls": 35}
```
- المدخل: `examples/sample_plan.dxf`، وده وحدتين، وحوائطه 200 مم، وفيه بابين وشباكين و4 أعمدة. بيتولد تاني بـ `scripts/make_sample.py`.
- الكميات (`examples/demo_output/4_model_quantities.json`): الحوائط 47.6 م طولي، و135.78 م² صافي، و27.156 م³، والأعمدة 1.08 م³ خرسانة.
- سجل تشغيلة السحابة: `examples/demo_output/7_run_journal.json`.

## 3. ربطه بعميل MCP
```json
{"mcpServers": {"autodesk": {"command": "python", "args": ["-m", "autodesk_mcp"],
  "cwd": "C:/path/to/autodesk-mcp",
  "env": {"APS_ACCESS_TOKEN": "...", "PYTHONIOENCODING": "utf-8"}}}}
```
فحص يدوي سريع من غير عميل (PowerShell أو bash):
```bash
echo {"jsonrpc":"2.0","id":1,"method":"tools/list"} | python -m autodesk_mcp
```

## 4. الجسر على الجهاز (AutoCAD العادي أو Civil 3D) — لسه ماتثبتش
**أول حاجة مطلوبة:** يتبني مرة واحدة ويشتغل مرة واحدة، ويتحفظ الدليل.
```powershell
cd desktop_bridge
dotnet build -c Release -p:AcadDir="C:\Program Files\Autodesk\AutoCAD 2026"
```
1. افتح AutoCAD على رسمة **فاضية**، واعمل `NETLOAD` واختار `desktop_bridge\bin\Release\net8.0-windows\AgbimBridge.dll`، وبعدين `AGBIMSTATUS`.
2. من نفس الجهاز شغّل `python scripts/verify_bridge.py`. السكريبت بيعمل 8 فحوصات: الاتصال والتوكن، الرسم واتأكد إنه اتسجل في قاعدة بيانات الرسمة، القراءة تاني، التعرّف على الحوائط، الحفظ اتأكد إنه تم، رفض المسار اللي بيخرج بره المجلد، رفض الكتابة فوق ملف موجود من غير إذن، ورسالة Civil.
3. فحصين بإيدك: `bridge_audit.jsonl` فيه سطر لكل كتابة سواء نجحت أو فشلت، وCtrl+S في AutoCAD لسه بيحفظ في **الملف الأصلي**.
4. ارفع الملف اللي طلع في `examples/bridge_evidence/` للمشروع، وغيّر حالة الجسر في الجدول اللي فوق. فيه تست بيمنع إنك تقول عن الجسر إنه verified من غير الملف ده.

السكريبت `scripts/verify_bridge.py` اتجرب على جسر وهمي بس، عشان نتأكد إن السكريبت نفسه شغال. وده **مش** دليل على الجسر.

**الأمان (إجباري، مش اختياري):**
- **التوكن إجباري.** لو متغير `AGBIM_BRIDGE_TOKEN` مش موجود، الجسر بيولّد توكن عشوائي ويكتبه في `%LOCALAPPDATA%\Agbim\bridge.token`، والخادم بيقراه من هناك. أي طلب من غير توكن بيرجع 401. المقارنة ثابتة الزمن.
- **الحفظ (`local_saveas`)** بياخد **اسم ملف بس** (`plan_v2.dwg`)، وبيحفظ **نسخة** جوه مجلد واحد: `AGBIM_BRIDGE_ROOT`، والافتراضي `Documents\AgbimOutput`. بيقبل `.dwg` بس، ومبيكتبش فوق ملف موجود إلا لو بعت `overwrite=true`. بعد الحفظ بيتأكد إن الملف موجود، وإن حجمه أكبر من صفر، وبيقراه تاني ويقارن عدد العناصر. والرسمة المفتوحة **بتفضل مرتبطة بملفها الأصلي**، لأن الحفظ بيتعمل من نسخة (Wblock) مش من الرسمة نفسها. ولو أي فحص من دول فشل، الأداة بترجع خطأ.
- **الفتح (`local_open`)** بيفتح الملف **للقراءة بس**، وبيقبل `.dwg` و`.dxf` الموجودين فعلاً.
- **`local_command`** بيرجّع `executed=false`، لأن تنفيذ الأمر بيحصل بعدين ومحدش بيستناه. التأكيد بيكون بـ `local_extract` وبس.
- **سجلين:** الجسر بيسجل كل كتابة في `<root>\bridge_audit.jsonl`، والخادم بيسجل كل أداة بتكتب في `audit.jsonl`. الاتنين بيسجلوا النجاح والفشل (المسار، الوقت، النتيجة).

الكود: `desktop_bridge/AgbimBridge.cs` و`desktop_bridge/Civil.cs` و`desktop_bridge/AgbimBridge.csproj`.

## 5. السحابة (الوكيل اللي معاه التوكن)
1. `aps_status`، وبعدين `engines`. سجّل أسماء محركات 2026 و2027 الحقيقية، ولو AutoCAD 2027 مش متطابق، حدّث `AUTOCAD_YEAR_TO_ENGINE` في `tools/adapters.py`.
2. `dwg_extract` على DWG حقيقي. لو فشل، الـ `reportTail` بيتسجل تلقائي في الدروس، وتقدر تشوفه بـ `lessons_query {"text":"extract"}`.
3. Revit appbundle على ويندوز:
   ```powershell
   cd revit_appbundle; dotnet build -c Release; pwsh package.ps1
   ```
   وبعدين `da_upsert_appbundle {"bundle_id":"CanonicalToRevit","product":"revit","year":2026,"zip_path":"revit_appbundle/CanonicalToRevit.zip"}`.
4. `model_to_revit {"model_path":"examples/sample_model.json","year":2026}`: لازم `roundtrip.match = true`.
5. `pipeline_dwg_to_revit` على DWG حقيقي.
6. بعد كل تصليح اتأكد إنه شغال: `lessons_record {..., "verified": true}`.

## 6. لما حاجة تفشل
| العَرَض | السبب الأقرب | الحل |
|---|---|---|
| `bridge not reachable` | AutoCAD مقفول أو البلجين ماتحملش | `NETLOAD` و`AGBIMSTATUS` |
| `HTTP 401` / `no bridge token` | التوكن ناقص أو مختلف | شيل `AGBIM_BRIDGE_TOKEN` من الطرفين، والخادم هيقرا `%LOCALAPPDATA%\Agbim\bridge.token`. أو حط نفس القيمة في الاتنين |
| `save not verified` | الملف ماتكتبش، أو عدد العناصر مختلف، أو الرسمة اترتبطت بالمسار الجديد | راجع `bridge_audit.jsonl` ومتعتبرش إن الحفظ تم |
| `exists in output root` | فيه ملف بنفس الاسم | غيّر الاسم أو ابعت `overwrite=true` عن قصد |
| `No AutoCAD 2027 engine` | اسم المحرك مختلف | `engines`، وبعدين حدّث `tools/adapters.py` |
| `status: needs_input` | مفيش حوائط اتعرفت | حدد الطبقات، أو عدّل `WALL_LAYER` في `tools/model.py` |
| `blocked_by_verification` | فيه أخطاء في النموذج | اقرا `issues[].fix`، صلّح، أو استخدم `allow_errors` بقرار من المهندس |
| نص عربي بايظ على ويندوز | ترميز الكونسول | `PYTHONIOENCODING=utf-8` (والخادم كمان بيجبر UTF-8) |

## 7. السجلات
- سجل الكتابة في الخادم: `…\.autodesk_mcp\audit.jsonl`. سجل الكتابة في الجسر: `<AGBIM_BRIDGE_ROOT>\bridge_audit.jsonl`.
- الدروس: `%USERPROFILE%\.autodesk_mcp\lessons.jsonl`، أو `$AUTODESK_MCP_HOME`.
- التشغيلات: `…\.autodesk_mcp\runs\<run>\` وفيها journal وmodel وverify وreadback وreport وresult.rvt.
