# The mass report: why the console route cannot produce it, and the route that can

Written 2026-12-07 for the competing-implementation brief, item 3 of 0.3. It does
not retry the measured failure. It names the mechanism that makes the failure
structural, then writes the route the brief itself names, in code.

State of everything here: **DESIGNED**. Nothing in this folder has been compiled,
uploaded or run. That is stated once at the top so no sentence below has to
pretend otherwise.

---

## 1. What the other account measured, in their words

From the state-and-gap brief, version 4, section 5.5:

- MASSPROP was attempted **five ways** from the console adapter: a selection set
  as its argument, `_all`, `_N`, the file prompt with one closing Enter, the file
  prompt with two, and as a script line after the driver load.
- Every attempt **sat silent for sixty seconds and the engine killed the job.**
- The `.mpr` is therefore **unavailable on that route**, and the mass report was
  withdrawn rather than promised.
- The route they name for later: **a .NET command inside an AppBundle, which
  writes the properties itself.** They call it a different route, not a retry.

That is the whole of what is known by measurement. Everything below is a
mechanism argument plus code, and it is labelled as such.

## 2. Why the console route fails, so that nobody tries it a sixth time

Two properties of the console route combine, and neither is a bug in anyone's
script:

1. **MASSPROP is prompt-driven.** It asks for a selection, then for an output
   file name. In a console session there is no dialog to answer those prompts.
2. **A script file cannot answer prompts reliably.** Every space in a `.scr` is
   an Enter key feeding whatever prompt happens to be live. When a prompt does
   not appear in the order the script assumes, the next line is consumed by the
   wrong prompt and the sequence desynchronises. The brief records the same
   property from the other direction: a `.scr` cannot stop on error, which is why
   their logic moved into LISP. A prompt sequence cannot be *driven* from a
   `.scr` for exactly the same reason.
3. **There is no LISP escape either.** The console has no ActiveX (the brief lists
   "ActiveX not available in Core Console" among the facts verified today), so a
   LISP driver cannot read a solid's volume through `vla-` calls. The values are
   not reachable from the script language at all.

The measured sixty-second silence is the signature of a job waiting on a prompt
that will never be answered. Five variations all waiting is not five failures of
the same bug; it is one structural wall.

## 3. The route that can produce it

A .NET command in an AppBundle. The engine loads the AppBundle, a script invokes
the command by name, and the command writes the file itself:

- **No prompts.** The values come from `Solid3d.MassProperties`, a property that
  returns an object with `Volume`, `Centroid`, `Extents` and `MomentsOfInertia`.
  There is no selection set to build and no file-name prompt to answer.
- **No stdout dependency.** The numbers go into a JSON file the command writes,
  so the verdict is read from an artefact, the same rule the rest of this package
  follows.
- **No density question.** The API returns geometry. `.mpr` states density is
  always 1.00, which is why the two numbers coincide there; here the report says
  what it is: geometry, with density not applied.

Files in this folder:

| File | What it is |
|---|---|
| `MassReportCommand.cs` | The command. `ADSKMASSREPORT` walks model space, reads `MassProperties` on every `Solid3d`, writes `mass-report.json`, and writes `START:` / `SOLIDS:` / `OK:` / `END:1` or `FAIL:` markers to the same marker log the LISP driver uses |
| `PackageContents.xml` | AppBundle manifest template. The `ModuleName` must match the built DLL |
| `activity.json` | The Activity: engine, `commandLine` with `/i`, `/al`, `/s`, and the five parameters including `MassReport` as a `put` |
| `job.scr` | Setup, then the command name. Nothing else |

## 4. Evidence for every external fact used here

| Fact | Source, read on 2026-12-07 |
|---|---|
| `Solid3d.MassProperties` exists and returns the mass properties object | https://help.autodesk.com/cloudhelp/2026/ENU/OARX-ManagedRefGuide/files/OARX-ManagedRefGuide-Autodesk_AutoCAD_DatabaseServices_Solid3d_MassProperties.html |
| An Activity carries `commandLine` (array), `engine`, `appbundles`, and named `parameters` each with a `verb` of `get`/`put`/`read`/`head`/`post`/`patch` | https://aps.autodesk.com/en/docs/design-automation/v3/reference/http/activities-POST |
| An AppBundle is a zip with a `PackageContents.xml` manifest and the DLL, uploaded to the service | https://aps.autodesk.com/en/docs/design-automation/v3/tutorials/autocad/task3-upload-appbundle/ |
| A WorkItem takes `activityId` and `arguments`, and the nine statuses are `pending`, `inprogress`, `cancelled`, `failedLimitProcessingTime`, `failedDownload`, `failedInstructions`, `failedUpload`, `failedUploadOptional`, `success` | https://aps.autodesk.com/en/docs/design-automation/v3/reference/http/workitems-POST and https://aps.autodesk.com/en/docs/design-automation/v3/reference/http/workitems-id-GET |
| The `/al <appbundle path>` pattern in an AutoCAD Activity command line, with `/s` for the script | https://aps.autodesk.com/blog/run-command-autocad-appbundle (the post exists to explain exactly how DA knows which command to run) |
| The console loads .NET assemblies and ObjectARX modules (`/loadmodule`), and dialog-only commands are unavailable | our own routes report, section 3 (`autodesk-headless-routes-2026-12-07.md`), which cites Autodesk's Core Console page |

One thing I could not read today: the `PackageContents.xml` schema itself. The
tutorial page names the file and its role; it does not print the full element
list I used. The manifest here is a template shaped like Autoloader manifests,
and it is the part of this folder most likely to be wrong on first contact.

## 5. What must be true for it to work, and the check that settles each

| Assumption | How it is settled |
|---|---|
| The DLL compiles against the AutoCAD 2026 managed references (`acdbmgd.dll`, `acmgd.dll`, .NET Framework 4.8) | Build it on a machine with AutoCAD installed; a compile with zero errors settles it |
| The engine accepts this `PackageContents.xml` and loads the DLL from the `/al` path | One WorkItem whose report shows the command being found. A load failure appears in the WorkItem report |
| `ADSKMASSREPORT` is reachable from a `.scr` line in a console session | The same WorkItem: `START:massreport` in the marker log proves the command ran |
| The engine's working directory is writable, so `mass-report.json` lands where the `put` parameter expects it | `MassReport` downloads non-empty. If it does not, the report shows the working directory |
| `.NET` commands are supported in the core console beyond the `/al` pattern | The same run. This is the single biggest unknown in this folder |
| The numbers are right | A drawing with one 100 × 100 × 100 box must report volume 1000000.0, the same geometry the other account's measured run used |

## 6. What would count as producing it

One run, recorded the way this package records everything:

1. `mass-report.json` downloaded, containing `"solid_count":1` and
   `"volume":1000000` for the 100 mm box.
2. `aa_markers.log` containing `START:massreport`, `OK:massreport`, `END:1`.
3. `service_state` and `operation_verdict` recorded as two separate fields, with
   no defect, or with the defect named if they disagree.

That is the artefact the other account says it does not have. Until a run exists,
this folder is a design and is labelled as one.

## 7. What I will not claim

- That it works. It has not been compiled or run.
- That density applies. `MassProperties` returns geometry; `.mpr` fixes density at
  1.00 and that is a different artefact.
- That the AppBundle manifest here is correct. It is the least evidenced file in
  the folder.
- Any timing, any cost, any engine limit. Those are the other account's measured
  numbers or nobody's.
