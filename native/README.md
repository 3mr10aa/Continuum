# Native entry points: one per program, the same signature, the same document

**Status: NOT VERIFIED.** None of the six readers below has been run inside its
product: no Autodesk product is installed where they were built, so what exists
here is code compiled against the products' own assemblies, refusing a file by
name when the product is absent. Nothing in this repository may describe them as
readers that work. The tag lifts one reader at a time, on a run inside its
product with the artefact kept. `native/tools/check-reader-status.py --check`
holds this line in CI.

Every program on the list has one input point in our code. Two of them are
readers of text formats that can be proven on this machine (`maya-reader/`,
`civil3d-reader/`). The six here are native: C# written against the product's
own API, because those formats have no published specification and only the
product opens them.

The signature is the same everywhere:

```csharp
public Scene Read(string path);      // AdskScene.ISceneReader, contract/Scene.cs
```

`Scene` is the canonical document, schema `instinct.scene/1`, with the same
field names as `readers/canonical.py`, so the model layer above never learns
which program it is talking to. `native/registry.py` is the server-side entry:

```python
import registry
doc = registry.read("/path/to/file.rvt")            # program inferred from extension
doc = registry.read("/path/to/file", program="inventor")
doc = registry.read("/path/to/scene.ma")           # the Python reader, same call
```

It raises instead of guessing: `NoEntryPoint` when a program has no entry point
at all, `ProductNotInstalled` when the entry point was reached but the product is
not on this machine, `HostUnavailable` when this process cannot call it, and
`FormatRefused` when the reader exists and refuses this file's format in its own
words. It never returns an empty document, because an empty document cannot be
told apart from a file with nothing in it.

## What each one is, and what has actually been proven

| Program | Directory | Compiled against | Target | Compiles here | Run inside the product |
|---|---|---|---|---|---|
| Revit | `revit/` | `RevitAPI.dll` + `RevitAPIUI.dll`, NuGet `Nice3point.Revit.Api.RevitAPI(-UI)` 2026.4.0 (net8) and 2027.0.0 (net10) | `net8.0-windows7.0`; `net10.0-windows7.0` | yes, 0 warnings 0 errors, both targets | **no** |
| Inventor | `inventor/` | `Autodesk.Inventor.Interop`, NuGet `TylerWarner.Inventor.Api.Interop` 2026.4.1 | `net8.0` | yes, 0 errors, 2 `CA1416` warnings (`Type.GetTypeFromProgID` is Windows-only; the target is `net8.0`, not `net8.0-windows`) | **no** |
| AutoCAD | `autocad/` | `acdbmgd` + `accoremgd`, NuGet `AutoCAD.NET.Model`/`Core` 25.0.0 (net8) and 26.0.0 (net10) | `net8.0-windows7.0`; `net10.0-windows7.0` | yes, 0 warnings 0 errors, both targets | **no** |
| Civil 3D (native) | `civil3d/` | `AeccDbMgd`/`AecBaseMgd` (NuGet `Civil3D.NET` 13.8.1516) + `acdbmgd`/`accoremgd` (NuGet `AutoCAD.NET.Model`/`Core` 25.0.0) | `net8.0-windows7.0` | yes, 0 warnings 0 errors | **no** |
| Navisworks | `navisworks/` | `Autodesk.Navisworks.Api.dll`, NuGet `Speckle.Navisworks.API` 2026.0.1 | `net48` | yes, 0 warnings 0 errors | **no** |
| 3ds Max | `max/` | `Autodesk.Max.dll`, NuGet `3dsMax_API_x64` 2022.0.2 | `net48` | yes, 0 warnings 0 errors | **no** |
| Fusion | none | - | - | nothing to compile | **no, and nothing can be** |

The assemblies are Autodesk's. The NuGet packages are third-party repackagings
of them, which is the only public way to obtain a reference assembly without the
product installed. Each reader's header names the exact package and version.

Which of those reference assemblies can even load on this host is a property of the
assemblies, not of our work: `RevitAPI`, `AeccDbMgd` and `Autodesk.Navisworks.Api` are
mixed-mode (`ILONLY=False`, `NATIVE_ENTRYPOINT=True`) and cannot be loaded into a .NET
process on Linux at all, so their types answer only from metadata; `acdbmgd`,
`Autodesk.Max` and `Autodesk.Inventor.Interop` are pure IL and load and resolve here.
See `REFPROOF-2027.md`.

Fusion is the one program with no entry point and no way to build one here:
Fusion's API is Python that is injected into Fusion's own interpreter
(`adsk.core`, `adsk.fusion`) when Fusion runs. There is no assembly to compile
against and no public file reader, so the registry refuses by name and says so.

## The Revit AppBundle

`revit-appbundle/` is the Revit reader packaged for the Design Automation line
the repository already has: `PackageContents.xml`, the add-in manifest, the three
assemblies, `activity.json` (engine `Autodesk.Revit+2026`) and an example
`workitem.json`. `build-bundle.sh` builds, stages and zips it. The document
arrives through Autodesk's own bridge (`Autodesk.Forge.DesignAutomation.Revit`
2026.0.0, `DesignAutomationReadyEvent`), because a DB application is handed a
`ControlledApplication` that has no `OpenDocumentFile`. Nothing has been
submitted: see `revit-appbundle/README-for-add-in-line.md` for what a run has to
show before anyone calls it working.

## The product year comes from the file

No reader carries a default year. `program_version` in the reply is derived from
the file being read, and when the file does not state a year the field says so in
words (`"unknown: ..."`) and the same document carries a `program_version_unknown`
warning. A blank or a build-year would both let a downstream consumer answer with
a release that is not the one executing.

| Program | Where the year comes from |
|---|---|
| Revit | `BasicFileInfo.Extract(path).Format`, the file's own format year |
| Inventor | `Document.SoftwareVersionCreated.DisplayName`, the version that created the document |
| Navisworks | `Document.FileVersion` when it names a year (`Navisworks2024` -> `2024`) |
| Civil 3D | unknown, with the DWG format version in the text: a DWG records the format it was saved in, not the Civil 3D year |
| 3ds Max | `getMaxFileVersionData` through MAXScript (`IGlobal.ExecuteMAXScriptScript`): the file's own version, and the 3ds Max version that saved it |

Two registry tests hold this: no reader may assign a literal year to
`program_version` or declare a `ProductVersion` constant, and every reader must
carry the `program_version_unknown` warning path.

For 3ds Max the route is the product's own scripting surface rather than a format
reader: MAXScript's `getMaxFileVersionData` returns `#(fileVersion, savedBy)`
(3ds Max 2013 and later), and `year = savedBy/1000 + 1998` follows Autodesk's own
example - `#(13000, 16000)` is a 3ds Max 2014 file saved as 2011. Source: "MAX
File Version Access", Autodesk 3ds Max MAXScript Help,
https://help.autodesk.com/cloudhelp/2024/ENU/MAXScript-Help/files/MAXScript-Tools-and-Interaction/File-Access/3ds-Max-Scene-Files-Access/GUID-F693FDB5-1B1B-4A4D-9C48-ECF91272FD88.html

## Build

```bash
export DOTNET_ROOT=$HOME/dotnet PATH=$HOME/dotnet:$PATH       # .NET 8 SDK, installed 2026-12-09
for p in inventor civil3d navisworks max; do (cd native/$p && dotnet build); done

export DOTNET_ROOT=$HOME/dotnet10 PATH=$HOME/dotnet10:$PATH   # .NET 10 SDK, for the 2027 targets
for p in revit autocad; do (cd native/$p && dotnet build); done   # each builds net8 and net10
```

Six builds, `Build succeeded`, 0 errors each. Warnings: 0 in five of them, and 2
`CA1416` in Inventor, which targets `net8.0` and calls the Windows-only
`Type.GetTypeFromProgID`. They are recorded rather than suppressed. The log of
this run is `evidence/build-log.txt`. Build output (`bin/`, `obj/`) is not
committed.

## The refusal, run for real

`native/tests/test_registry.py` (20 tests, all passing) calls the registry for
every program on a machine where no Autodesk product is installed. The messages
below are the run in `evidence/refusals.txt`, each program handed the same real
`.dwg`:

- `autocad` -> `ProductNotInstalled`: "AutoCAD is not available to this process:
  acdbmgd (probed: acdbmgd=absent: no file beside the reader and not loadable in
  this process; acCoreMgd=absent...)".
- `revit` -> `ProductNotInstalled`: "Revit is not available to this process:
  RevitAPI (probed: RevitAPI=absent...)".
- `civil3d_native` -> `ProductNotInstalled`, probed `accoremgd=absent;
  acdbmgd=absent; AecBaseMgd=absent; AeccDbMgd=absent`.
- `inventor` -> `ProductNotInstalled`: "Autodesk.Inventor.Interop (probed:
  Autodesk.Inventor.Interop=absent...)".
- `3dsmax` -> `ProductNotInstalled`: "3ds Max host (GlobalInterface.Instance is
  null) (probed: Autodesk.Max=loaded)". The assembly loads; the product is not
  running, and the refusal says which of the two is missing.
- `navisworks` -> `ProductNotInstalled`: "Autodesk.Navisworks.Api (probed: file
  present beside the reader (Autodesk.Navisworks.Api.dll), load failed:
  BadImageFormatException)". A .NET Framework 4.8 assembly cannot load here.
- `fusion` -> `NoEntryPoint`, with the reason above.

Every one of those messages ends "Nothing was read; this is a refusal, not an
empty scene." The two Python readers are not refusals on their own formats:
`registry.read` returns their documents for `.ma` and `.xml`, and refuses a file
that is not their format, or a `.mb`, by name.

## What is proven, and what is not

Proven today: six entry points compile against real reference assemblies; the
registry reaches each of them and gets a named refusal on a machine without the
products; the registry raises rather than returning an empty document; the
contract is the same `instinct.scene/1` document the Python readers return.

The two Python readers are reached through that same `read(path)`: the module
named in `PROGRAMS` is loaded under a package name of its own, its document is
held to the schema, and only the reader's own refusal type becomes
`FormatRefused`. So `registry.read(".../cube.ma")` returns a scene today, and
`registry.read(".../x.mb")` raises with the reader's reason.

Not proven: that any of the six native entry points reads a real file. That needs
a machine with
the product, or the Revit Design Automation engine. The Revit reader is packaged
as an AppBundle (`RevitApp.cs`: `RevitCommand` as `IExternalCommand`, `RevitApp`
as `IExternalDBApplication`) precisely so it runs through the route this
repository already has - `client/adsk_da_client.py` submitting an AppBundle -
rather than a second Revit path. That route has not been exercised either.

## Layout

```
contract/Scene.cs        ISceneReader, Scene, ProductNotInstalledException, JSON writer, availability probe
registry.py              the server-facing registry: program -> entry point, refuses by name
tests/test_registry.py   20 tests, run against the real built assemblies
tools/api-dump/          reads a reference assembly's metadata; every member used in the readers was checked with it
evidence/                the build log and the refusal messages
<program>/Reader.cs      the entry point: Scene Read(string path)
revit/RevitApp.cs        the AppBundle entries for the Revit Design Automation route
```

`tools/api-dump` exists because the readers had to be written against the real
API surface, not a remembered one: it is how `Application.OpenDocumentFile`,
`ControlledApplication` having no opener, `DocumentCollection` having no `Open`,
and `IInterface.RootNode` were each checked before being used.

One real file per program, and what each reader did with it: `REAL-FILES.md`.

The reference path walked without the product, with what loads and what only reads
as metadata: `REFPROOF-2027.md`.
