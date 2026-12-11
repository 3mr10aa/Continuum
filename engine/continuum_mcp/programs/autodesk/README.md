# Autodesk Unified MCP Server — v0.3 (Agentic BIM backbone)

سيرفر MCP واحد بيربط AutoCAD وRevit وInventor و3ds Max وFusion (عن طريق Autodesk Automation API في السحابة)، وبيقرا أي صيغة (عن طريق Model Derivative). كله Python stdlib بس، **من غير أي مكتبات خارجية**.

كل حاجة ماشية على حلقة: **SENSE → PLAN → ACT → VERIFY → LEARN**. وأي حاجة بتطلع منه هي **مسودة لازم المهندس يعتمدها**.

## التشغيل

```bash
# Python 3.10+
export APS_ACCESS_TOKEN=...            # or APS_CLIENT_ID + APS_CLIENT_SECRET (2LO, auto-refresh)
export APS_DA_REGION=us-east           # optional
export APS_BUCKET=my-bucket            # optional (default agbim-<nickname>)
python -m autodesk_mcp                 # stdio MCP server
```

إعداد العميل (Claude Code / Claude Desktop / Cursor / Codex):
```json
{"mcpServers": {"autodesk": {"command": "python", "args": ["-m", "autodesk_mcp"],
  "cwd": "/path/to/autodesk-mcp", "env": {"APS_ACCESS_TOKEN": "..."}}}}
```

تشغيل تجريبي من غير نت: `APS_DRY_RUN=1`. الاختبارات: `python -m unittest tests/test_all.py`.

## الأدوات (40)

| المرحلة | الأدوات |
|---|---|
| Status | `aps_status`, `products`, `engines`, `local_status` |
| Data | `oss_upload`, `oss_download`, `oss_signed_url`, `md_translate`, `md_manifest`, `md_properties` |
| Automation (سحابة) | `da_upsert_appbundle`, `da_upsert_activity`, `da_run`, `da_status`, `autocad_run_script` |
| SENSE | `dwg_extract` (سحابة) · `dxf_extract` (أوفلاين) · `local_extract` (AutoCAD/Civil 3D شغال على الجهاز) · `civil_alignments`, `civil_surfaces` |
| PLAN | `geometry_to_model` |
| VERIFY | `model_verify`, `model_quantities`, `model_compare` |
| ACT | `model_to_revit`, `model_to_dxf`, `local_draw_model`, `local_command`, `local_open`, `local_saveas` |
| Pipelines | `pipeline_dwg_to_revit`, `pipeline_dxf_roundtrip` |
| LEARN | `lessons_record`, `lessons_query`, `run_journal` |
| CSI (قراءة بس، أوفلاين) | `csi_tree`, `csi_lookup`, `csi_map`, `csi_gaps`, `csi_verify` |

### ثلاث قنوات لـ AutoCAD
1. **أوفلاين (DXF):** من غير Autodesk ومن غير نت. شغالة ومتجربة.
2. **سحابة (Automation):** محتاجة توكن APS.
3. **على الجهاز (`desktop_bridge/`):** بلجين بيتعمله NETLOAD في AutoCAD العادي أو Civil 3D، وبيفتح HTTP على localhost. أدوات Civil بتشتغل بس لو البلجين اتبنى وفيه مكتبات Civil.

قايمة الأدوات اللي في تعليمات الخادم **بتتولد تلقائي** من الأدوات المتسجلة، وفيه تستات بتقع لو أي أداة ناقصة من التعليمات أو من الـ README أو من غير مجموعة.

دليل التشغيل خطوة بخطوة، ومعاه مخرجات حقيقية: **`RUNBOOK.md`**.

أي استثناء بيحصل في أي أداة بيتسجل تلقائي كدرس في `~/.autodesk_mcp/lessons.jsonl`. وكل تشغيلة ليها سجل كامل في `~/.autodesk_mcp/runs/<run>/`.

## خطة الاختبار للوكيل اللي معاه التوكن (بالترتيب)

1. `aps_status` → لازم يرجع nickname. بعدها `engines` → اتأكد من أسماء محركات 2026/2027 الحقيقية. لو AutoCAD 2027 مش متطابق، حدّث `AUTOCAD_YEAR_TO_ENGINE` في `adapters.py`.
2. `dwg_extract` على DWG حقيقي → راجع `entities.json` (الوحدات والطبقات). ده أول اختبار للـ LISP على المحرك الحقيقي.
3. `geometry_to_model` + `model_verify` على النتيجة.
4. ابني الـ appbundle بتاع Revit على ويندوز:
   `cd revit_appbundle && dotnet build -c Release && pwsh package.ps1`
   وبعدين `da_upsert_appbundle {bundle_id:"CanonicalToRevit", product:"revit", year:2026, zip_path:".../CanonicalToRevit.zip"}`.
5. `model_to_revit` → افتح الـ `.rvt`، وراجع `report.json` و`roundtrip`.
6. `pipeline_dwg_to_revit` من الأول للآخر.
7. بعد كل فشل: `lessons_query`، صلّح، أعد التشغيل، وبعدين `lessons_record {verified:true}`.

## شجرة CSI MasterFormat

البيانات في `tools/data/csi_masterformat.json` (الأقسام) و`tools/data/csi_tool_map.json` (الربط بالأدوات)، وبتتقري من الديسك من غير نت.

- **الموجود فعلاً:** الـ 50 خانة Division (00 لـ 49): 35 ليهم عنوان، و3 متنازع عليهم بين المصدرين (15 و16 و20)، و12 محجوزين. كل واحد ليه مصدره، والاختلافات مسجلة مش متحلّة بالتخمين.
- **مش موجود:** المستويات 2 لـ 4 (الأقسام الفرعية). مفيش نسخة رسمية اتقرت هنا، ومفيش أرقام اتحطت من الذاكرة. `csi_verify` بيرجع `incomplete` وبيقول ليه.
- **عشان تكمّل الشجرة:** هات ملف الأرقام والعناوين الرسمي من ترخيص CSI بتاعك، وشغّل `python scripts/csi_import.py FILE --edition "MasterFormat 20XX"`. المستورد بيسجل sha256 للملف، ويرفض الأقسام اللي قسمها محجوز، ويبلّغ عن أي سطر ماتفهمش.
- `csi_gaps` بيطلّع الأقسام اللي مالهاش أداة مرتبة بالأولوية (تقدير تحريري مكتوب في ملف الربط) وبعدين بحجم القسم لما الأقسام الفرعية تتحمّل.
- الاختبارات: `python -m unittest -v tests/test_csi.py`.

## حدود لازم تكون معروفة

- Civil 3D وNavisworks وRobot **ملهمش محرك Automation**. Civil 3D ليه دلوقتي البلجين اللي في `desktop_bridge/`، وده **UNVERIFIED**: لسه ماتبناش ولا اشتغل. الدليل هيتجاب بـ `scripts/verify_bridge.py`. Navisworks وRobot لسه مالهمش جسر.
- التعرّف على الحوائط مبني على أزواج الخطوط المتوازية (سمك من 50 لـ 600 مم) وأسماء الطبقات. الرسومات المعقدة (الأقواس، الحوائط المتقاطعة اللي محتاجة wall joins) محتاجة تطوير، وده مكان "عقل فهم الرسومات".
- `model_verify` بيعمل فحوصات هندسية ومنطقية بس، **مش تصميم إنشائي ولا مطابقة كود**. الاعتماد على المهندس.
- كود الـ C# (Revit والبلجين) والـ LISP **ماتجربوش على محرك حقيقي** (البيئة اللي اتبنوا فيها مفيهاش Autodesk). اعتبرهم أول نسخة لازم الوكيل يختبرها.
- أسماء حزم NuGet في `.csproj` محتاجة تتأكد على nuget.org وقت البناء.

## الهيكل
```
tools/protocol.py   MCP JSON-RPC over stdio
tools/aps.py        auth, OSS, Model Derivative, Automation + FakeTransport
tools/adapters.py   products, channels, engine resolution
tools/model.py      canonical-bim/1, recognition, verify, quantities, compare
tools/pipelines.py  dwg_extract, model_to_revit, dwg_to_revit (+ run journal)
tools/lessons.py    self-learning store
tools/dxf.py        offline AutoCAD channel (DXF read/write)
tools/local.py      client for desktop bridge
desktop_bridge/            C# AutoCAD + Civil 3D bridge plugin
examples/                  sample DXF/model + captured outputs
scripts/                   demo + sample generator
.github/workflows/ci.yml   tests on Windows + Linux, Python 3.10-3.13
tools/resources/extract_entities.lsp
revit_appbundle/           C# Revit 2026 appbundle (canonical JSON -> RVT + readback)
tests/test_all.py
```
