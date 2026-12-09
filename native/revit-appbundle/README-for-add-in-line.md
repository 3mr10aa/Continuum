# Revit AppBundle for the Design Automation line

What this is: the Revit entry point from `native/revit/`, packaged as an
AppBundle so the engine can run it. It reads the document the engine opened and
writes the canonical document `instinct.scene/1` to `scene.json`.

**State: compiled, never submitted.** The bundle has not been uploaded, the
Activity has not been created, and no WorkItem has been posted from this tree.
The ids in `PackageContents.xml` and `activity.json` are placeholders.

## What is in the zip

    PackageContents.xml                  bundle manifest (Revit component, R2026)
    Contents/AdskScene.Revit.dll         the reader + the DA bridge subscription
    Contents/AdskScene.Contract.dll      the shared scene contract
    Contents/DesignAutomationBridge.dll  Autodesk's DA bridge (NuGet Autodesk.Forge.DesignAutomation.Revit 2026.0.0)
    Contents/AdskScene.Revit.addin       the Revit add-in manifest (DBApplication -> AdskScene.Revit.RevitApp)
    activity.json                        the Activity definition (engine Autodesk.Revit+2026)
    workitem.json                        an example WorkItem body with the two arguments
    SHA256SUMS.txt                       every file above, hashed

## What the engine does

`revitcoreconsole.exe /i <input.rvt> /al <bundle>` starts Revit with the input
open and the bundle loaded. Revit calls `RevitApp.OnStartup`, which subscribes to
`DesignAutomationBridge.DesignAutomationReadyEvent`. When the engine fires it,
the event args carry the full `Application`, the open `Document` and the input
path; the reader walks the element model and writes `scene.json` into the work
item's working directory, where the `SceneJson` put argument collects it.

Why the bridge rather than `OpenDocumentFile` in `OnStartup`: a DB application is
handed a `ControlledApplication`, and `ControlledApplication` has no
`OpenDocumentFile` (checked against RevitAPI.dll 2026 with
`native/tools/api-dump`). The bridge is Autodesk's own way to get the full
`Application` and the open document inside the engine.

## How to judge the run

Not by the service status. Read `scene.json`:

- success: `"schema":"instinct.scene/1"`, `"program":"revit"`, `"counts":{...}`
  with `elements` > 0 for a model, and `"unparsed":[]`.
- a refusal is also a JSON document and says so: `"refused":"<ExceptionName>"` and
  a `"detail"`. That means the entry point ran and the product was not there, or
  the document did not open. It is not an empty scene, and it is not a success.
- if `scene.json` is missing entirely, the entry point never ran: the bundle was
  not loaded, or the add-in manifest did not resolve.

## What has not been checked

Whether the engine invokes the DB application through this bundle layout, and
whether `/al` picks up `Contents/AdskScene.Revit.addin` as written. Both are the
documented shape, and neither has been exercised. If the add-in line sees the
add-in not load, the first thing to check is that the `.addin` file lands in
`Contents/` and that `Assembly` stays relative.
