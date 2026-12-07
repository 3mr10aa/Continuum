# Driving an installed, licensed Autodesk product on Windows with nobody clicking

Prepared 2026-12-07 for Amr's APS/product-automation thread.

## What was actually run here

Nothing. This environment is Linux and has no Autodesk software, no Windows, and no access to Amr's machines. Every "works" claim below rests on two kinds of evidence only:

- vendor documentation that names a non-UI entry point, and
- third-party reports (Autodesk forums, GitHub, a render-farm vendor's docs, a paid consultancy) of someone running that entry point.

So treat this as a map of entry points with their evidence, not as a demonstration. Each route below says what would prove it on his machine and what the failure looks like.

## Ranking: most likely to work first time, top to bottom

Ranked on (a) whether the entry point ships with the product, (b) how much of the product's own API it exposes, and (c) how much evidence exists of people running it unattended.

| # | Product | Entry point | Needs his machine | Needs a credential from him | Confidence |
|---|---------|-------------|-------------------|-----------------------------|------------|
| 1 | Maya | `mayabatch.exe`, `mayapy.exe`, `Render.exe` in `...\Maya20xx\bin` | yes | no | high |
| 2 | 3ds Max | `3dsmaxbatch.exe` in the install root | yes | no | high |
| 3 | AutoCAD | `accoreconsole.exe` in the install root | yes | no | high for LISP/.NET work, medium for plotting/publish |
| 4 | Inventor | `Inventor.ApprenticeServer` COM, or `Inventor.Application` with `Visible=False` | yes | no | medium-high |
| 5 | Civil 3D | `accoreconsole.exe /product C3D` + Target Product shortcut | yes | no | medium |
| 6 | Revit | `pyrevit run`, Revit Batch Processor, journal playback | yes | no | medium, and never headless |
| 7 | Fusion | none locally; APS Automation API Fusion engine in the cloud | no (cloud) | yes (APS client id/secret) | not a local route |

Everything except Fusion needs a licensed install on his Windows machine. Nothing here needs a card, a published artifact or a repo write.

## 1. Maya: `mayabatch.exe` / `mayapy.exe` / `Render.exe`

**Entry points.** `<install>\Autodesk\Maya20xx\bin\mayabatch.exe`, `mayapy.exe`, `Render.exe`. `mayabatch` takes `-file scene.mb -command "python(\"...\")"` style arguments; `mayapy` is a plain Python interpreter with `maya.standalone` available; `Render.exe` is render-only.

**What it can do with no UI.** Essentially the whole Maya command set through MEL or Python. This is the mechanism commercial render managers use: Deadline's MayaBatch plugin keeps a scene loaded in memory between frames and drives `mayabatch` (https://docs.thinkboxsoftware.com/products/deadline/latest/1_User%20Manual/manual/app-maya.html). Autodesk documents the command line renderer as "a background task [with] no graphical user interface" (https://help.autodesk.com/cloudhelp/2026/ENU/Maya-Rendering/files/GUID-C032F699-60F3-418A-8276-3B67E0C0CF5A.htm).

**Cannot.** Anything that needs a viewport, a Qt panel, or a plugin with a UI. Behaviour differs between Maya versions: Autodesk has a support article about the same MEL/Python line behaving differently in `mayabatch` between 2020 and 2022 (https://www.autodesk.com/support/technical/article/caas/sfdcarticles/sfdcarticles/Using-MEL-and-Python-code-in-mayabatch-command-line-shows-different-results-in-Maya-versions-2020-and-2022.html).

**Licensing, the one real unknown.** A 2021 forum thread reports that `mayapy` and `maya.standalone` make no call to the licence server at all, and nobody from Autodesk answered it (https://forums.autodesk.com/t5/installation-licensing-forum/licensing-requirements-for-mayapy/td-p/10683404). Do not build a business process on that. `mayabatch` and `Render.exe` do consume Maya licences, and Arnold needs its own render licence.

**Reliability.** Highest of the list. This is a shipped, documented, farm-proven entry point.

## 2. 3ds Max: `3dsmaxbatch.exe`

**Entry point.** `C:\Program Files\Autodesk\3ds Max <ver>\3dsmaxbatch.exe <script.ms|script.py> [scene] [options]`. Documented switches include `-v <0-5>` for verbosity and `-dm on` for a dialog monitor that watches for plug-in dialogs and closes them (https://help.autodesk.com/cloudhelp/2026/ENU/3DSMax-Batch/files/GUID-48A78515-C24B-4E46-AC5F-884FBCF40D59.htm).

**What it can do.** Full MAXScript and Python (`pymxs`), not just rendering. Autodesk's own framing: create LODs, clean geometry, generate new scenes, render (https://help.autodesk.com/cloudhelp/2022/ENU/3DSMax-Batch/files/GUID-0968FF0A-5ADD-454D-B8F6-1983E76A4AF9.htm). Python users are told to use `3dsmaxbatch` rather than a bare interpreter, because you cannot drop into an interactive Max session from Python (https://www.tech-artists.org/t/standalone-3dsmax-python-using-pymxs/15413).

**`-dm on` is the less obvious part.** Without it, one plug-in dialog stalls an unattended run forever. This is the difference between a demo and a job.

**Licensing.** An Autodesk support reply in 2021 said the UI is what triggers a licence check, that render-farm batch use "shouldn't be checking for a licence", and that the renderer (Arnold, V-Ray, Redshift) is what actually needs licensing (https://forums.autodesk.com/t5/3ds-max-forum/max-batch-licence/td-p/10334463). A separate thread has a user confirming their tests showed no licence taken, and an Autodesk answer that `3dsmaxbatch` needs no special licence beyond the product's (https://forums.autodesk.com/t5/3ds-max-forum/regarding-3dsmaxbatch/td-p/9712391). Both predate the current named-user sign-in model, so treat as likely-but-unverified on a 2023+ install.

**Cannot.** Be a persistent server: each call pays full start-up cost; the same thread confirms it is not a daemon that waits for commands.

## 3. AutoCAD: `accoreconsole.exe`

**Entry point.** `C:\Program Files\Autodesk\AutoCAD <ver>\accoreconsole.exe [/i <dwg>] /s <script.scr> [/product <product>] [/l <lang>] [/isolate <userid> <userDataFolder>] [/readonly] [/p <profile>] [/loadmodule <module>]`. All of those switches are in Autodesk's own page (https://help.autodesk.com/cloudhelp/2026/ENU/AutoCAD-Core-Console/files/AUTOCAD_CORE_CONSOLE.html).

**What it can do.** The full AutoCAD API family: AutoLISP, .NET assemblies, ObjectARX. Batch across directories, plot, purge, audit, extract data, run custom .NET commands.

**Cannot, and this is where naive attempts fail.** Any command that opens a dialog or palette is unavailable; you must use the command-line variant (`-LAYER` not `LAYER`, `CHPROP` instead of the Properties palette). MFC and WPF dialogs are inaccessible to loaded code. Autodesk keeps a table of unsupported commands on the page above.

**Evidence of real runs.** A working `.bat` loop over a directory from a long-time forum contributor (https://forums.autodesk.com/t5/visual-lisp-autolisp-and-general/accoreconsole-batch/td-p/8487768); an Autodesk University class on scripting from the core console (https://www.autodesk.com/autodesk-university/class/AutoCAD-Scripting-Core-AutoCAD-Core-Console-2018); an AU handout describing it as "AutoCAD in silent mode" (https://static.au-uw2-prd.autodesk.com/Class_Handout_TR322385_Michael_Best.pdf); an open-source wrapper (https://github.com/albisserAdrian/acadCC); and a consultancy reporting 145 drawings in 11 minutes versus 58 in full AutoCAD (https://fdestech.com/resources/accoreconsole-guide-headless-cad-automation/).

**Failure modes to expect.** Two documented ones matter more than the happy path:

- No authorisation, no error. With a named-user licence already in use elsewhere, `accoreconsole.exe` "will just hang at loading, and then quit the program silently", no message, no exception (https://forums.autodesk.com/t5/net-forum/accoreconsole-exe-shouldn-t-crash-silently-when-the-autocad/td-p/13125648). Any script that trusts exit code 0 is wrong; the proof is the output file.
- Publish/`.dsd` batch plotting does not simply work: a 2024 thread has a `.bat` that "runs through the code as if it is doing something" but writes neither the `.dsd` nor the PDF, and the fix was loading the LISP properly rather than assuming it ran (https://forums.autodesk.com/t5/visual-lisp-autolisp-and-general/running-script-in-accoreconsole-not-working-as-expected/td-p/12701892).

**Licensing.** It ships inside the AutoCAD install and is not a separate purchase, but it is not licence-free: the forum answer is "It is not free, its part of autocad" (https://forums.autodesk.com/t5/autocad-forum/autocad-core-console/td-p/8104223). The consultancy's "no extra license required" claim means no *extra* licence, not no licence.

## 4. Inventor: three different entry points, only two of them useful

**a) Apprentice Server (headless COM, no UI at all).** `New-Object -ComObject Inventor.ApprenticeServer` then `Open()` a part, read iProperties, B-Rep, assembly structure (https://help.autodesk.com/cloudhelp/2026/ENU/Inventor-API/files/Apprentice_Overview.htm). Autodesk's developer blog shows the whole thing in PowerShell, run for real (https://blog.autodesk.io/accessing-inventor-apprentice-server-with-powershell/). Limits: it is a subset of the API, geometry and assembly structure are **read-only**, only file references and properties are writable. In 2026 it became registry-free and requires Inventor Professional, and it is a separate install (https://help.autodesk.com/cloudhelp/2026/ENU/Inventor-WhatsNew/files/INV2026-APPRENTICE-SERVER.htm). Good for metadata, conversion and inspection; not for building or changing models.

**b) Full Inventor driven by COM with `Visible=False`.** `Inventor.Application` gives the whole modelling API in a process with no visible window. Autodesk's blog exports a drawing to PDF from PowerShell this way (https://blog.autodesk.io/powershelling-the-inventor-api/), and users tune `Application.Visible` versus document visibility for speed (https://forums.autodesk.com/t5/inventor-programming-forum/application-visible-vs-open-document-invisible-performance/td-p/9572666). This is the route production job processors use when they need real modelling. It still starts the full Inventor process and takes a licence.

**c) Inventor Task Scheduler (ships with Inventor).** A batch processor with predefined and custom tasks, run on a schedule, logging each run (https://help.autodesk.com/cloudhelp/2026/ENU/Inventor-Help/files/GUID-08A6F75B-FBF4-4D48-BC50-5A581078ECC2.htm). Reality check: users report it slow and unresponsive in 2021 and 2024 (https://forums.autodesk.com/t5/inventor-forum/when-is-task-scheduler-going-to-get-fixed/td-p/13293031). Fine for nightly migrate/export batches, not for interactive-speed work.

**d) Inventor Server, the one most people miss.** Autodesk documents "Inventor Server" as a *headless* version of Inventor with no user interface **and no licence requirement**, and says the Vault Job Processor has used it instead of standard Inventor since Vault 2018.2/2019 (https://www.autodesk.com/support/technical/article/caas/sfdcarticles/sfdcarticles/How-to-Configure-Vault-Jobserver-without-Inventor-license.html). It is also the engine behind the Inventor cloud automation service. What I could **not** verify is whether it can be installed standalone without Vault. That is the open question, and the probe checks for `InventorServer.exe` on the machine.

## 5. Civil 3D: core console works, but it is the fragile one

Same `accoreconsole.exe`, pointed at the Civil 3D flavour with `/product C3D` and, when Civil 3D objects are involved, `/loadmodule "...\AecBase.dbx"` and a Civil profile. Two documented traps:

- If full AutoCAD is installed next to Civil 3D, the core console loads only the AutoCAD core and silently lacks Civil 3D modules; Autodesk's own fix is to uninstall AutoCAD and use a shortcut with the Target Product set (https://www.autodesk.com/support/technical/article/caas/sfdcarticles/sfdcarticles/AcCoreConsole-exe-does-not-load-Civil-3D-Modules.html).
- In R2024 and R2025 the .NET API fails to recognise Civil 3D objects in the core console with a cast error (`ImpCurve` to `Site/Surface`), with a documented workaround of also loading `accoremgd.dll` (https://www.autodesk.com/support/technical/article/caas/sfdcarticles/sfdcarticles/Accoreconsole-exe-fails-to-recognize-Civil-3D-objects-in-the-R2024-and-R2025-NET-API.html).

There is a 2026 Autodesk University class built entirely on headless Civil 3D via AcCoreConsole, and its abstract lists five approaches that failed, including `ConvertToSolid` crashing headless databases and zero-triangle access violations (https://www.autodesk.com/autodesk-university/class/Headless-Civil-3D-Batch-Exporting-to-NWC-and-IFC-Without-Ever-Opening-the-Drawing-2026). That is the honest picture: it works, it costs days to get right, and Dynamo inside the core console is not a settled path (https://forum.dynamobim.com/t/using-dynamo-with-core-console/69120).

## 6. Revit: no headless route exists, at any price, locally

Autodesk's support article is unambiguous: `RevitCoreConsole.exe` "is not part of Revit and only exists for AutoCAD and Autodesk Platform Services", there is no standalone version, and the supported headless path is APS (https://www.autodesk.com/support/technical/article/caas/sfdcarticles/sfdcarticles/Cannot-find-the-RevitCoreConsole-exe-program-in-Revit.html). Jeremy Tammik's forum answer says the same thing from the API side: "The Revit API requires a running session of Revit in the Windows OS" (https://forums.autodesk.com/t5/revit-api-forum/can-i-use-my-revit-addin-directly-without-opening-revit/td-p/10322742).

What that leaves, all of which run a real Revit process that a person must already be signed into Windows to own:

- **pyRevit CLI** (`pyrevit run <script.py> --revit=2024`). Runs a Python script in an installed Revit from the command prompt, prints an execution-environment block with product, version, journal path and log path (https://docs.pyrevitlabs.io/latest/cli/run/). Underneath it is journal playback plus a generated `.addin`, which is why it can report what it did. The most "fail loudly" of the Revit options.
- **Revit Batch Processor** (open source, 435 stars, 113 forks, still updated for Revit 2027 in a beta). Python task scripts open documents in memory; Dynamo task scripts open them in the UI (https://github.com/bvn-architecture/RevitBatchProcessor). Note the maintainer has said he can no longer support it.
- **Journal playback** by hand (`Revit.exe /nosplash` plus a journal), the fallback everybody names.

**Reliability.** Works unattended in practice, but dialogs can block a run (https://forums.autodesk.com/t5/revit-api-forum/run-revit-without-ui-and-suppressing-all-pop-up-s/td-p/9882947), and any of these needs an interactive Windows session, so a scheduled task running while logged off is a coin flip.

## 7. Fusion: there is no local route

The API only exists inside a running Fusion client: "the API is only accessible from a script or add-in running inside of Fusion 360" (https://forums.autodesk.com/t5/fusion-api-and-scripts-forum/fusion-360-api-stand-alone-applications/td-p/8132000), and the same is still true in 2026 write-ups that send batch work to cloud APIs instead. The only non-UI route is the APS Automation API Fusion engine, which is TypeScript-only, runs in Autodesk's cloud, and needs APS credentials (https://aps.autodesk.com/en/docs/design-automation/v3/developers_guide/fusion_specific/). Its restrictions page also rules out anything that waits for user input (https://aps.autodesk.com/en/docs/design-automation/v3/developers_guide/restrictions).

## The less obvious routes, collected

1. `mayapy.exe` with `maya.standalone` - a Python interpreter that never opens Maya at all (https://help.autodesk.com/cloudhelp/2022/ENU/Maya-Scripting/files/GUID-D457D6A0-1E7F-4ED2-B0B4-8B57153B563B.htm).
2. `3dsmaxbatch -dm on` - auto-closes plug-in dialogs, the single flag that makes unattended Max survive.
3. **Inventor Server** - headless Inventor that Autodesk says needs no licence, already shipped inside Vault's Job Processor.
4. `pyrevit run` - journal playback with a log and a version report instead of a hand-built journal.
5. `accoreconsole /isolate` and `/readonly` - run against a copy without touching the user's profile or locking drawings.
6. `Inventor.Application` with `Visible=False` - full modelling API where Apprentice is read-only.
7. `Render.exe` - Maya render-only, the cheapest way to prove the pipeline before scripting edits.

## What would prove each route, and what failure looks like

Run `Check-AutodeskHeadless.ps1` first (attached). It is read-only, needs no admin, launches nothing, prints what it found and exits 3 with a clear line if it found nothing.

Then one smoke test per product, each of which writes a file. The file, not the exit code, is the proof.

| Product | Smoke test | Pass looks like | Failure looks like |
|---|---|---|---|
| Maya | `mayapy -c "import maya.standalone; maya.standalone.initialize(); import maya.cmds as cmds; print('OK', cmds.about(version=True))"` | a version string on stdout | ImportError, or a licence dialog on the desktop |
| 3ds Max | a two-line `.ms` that writes a text file, run as `3dsmaxbatch.exe smoke.ms -v 3` | file written, script's print in the log | silent hang on a plug-in dialog, or a licence/sign-in window |
| AutoCAD | `accoreconsole.exe /i <any.dwg> /s smoke.scr` where the `.scr` writes a proof file with LISP | proof file exists | exit 0 with no file (the silent no-authorisation case), or "Unknown command" for a dialog-only command |
| Inventor | `New-Object -ComObject Inventor.ApprenticeServer`, open a part, print `PartNumber` | part number printed | COM class not registered, or Apprentice not installed |
| Civil 3D | same as AutoCAD with `/product C3D`, a Civil drawing, and a command that reads a surface | surface name or count printed | cast error (`ImpCurve` to `Site/Surface`), or Civil commands missing |
| Revit | `pyrevit run <script.py>` where the script prints the document count | execution-environment block plus the count | Revit launches and stops on a dialog, or no pyRevit attached to that Revit version |
| Fusion | nothing local to test | - | - |

## First thing to try, and why

1. **The probe.** Five seconds, no risk, and it converts this whole document from "probably" into a list of what exists on his machine. Everything else is guesswork until it runs.
2. **Then the fastest loud failure among the products he actually has.** In order: `mayapy`, then `3dsmaxbatch`, then `accoreconsole`. Those three are the only routes whose smoke test needs no sample file, no template and no add-in, and all three either print something or do nothing visible, so the result is unambiguous in under a minute.
3. **Only then** move to the modelling-heavy routes (Inventor COM, Civil 3D) where a failure costs an afternoon.

## Open questions I could not settle

- Whether `InventorServer.exe` can be installed without Vault. The probe answers whether it is on his machine; the licence-free claim comes from Autodesk's Vault article only.
- Whether current named-user 3ds Max and Maya accept `3dsmaxbatch` / `mayabatch` with no signed-in session. The Autodesk answers saying they do not check are from 2020-2021, before the sign-in model changed.
- Whether `mayapy` truly needs no licence. One forum report, no official answer.
- Which products he actually has. Nothing in memory records them, and the probe is the cheap way to find out rather than asking him to list them.
