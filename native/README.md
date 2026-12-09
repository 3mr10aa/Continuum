# Native entry points: one per program, the same signature, the same document

Every program on the list has one input point in our code. Two of them are
readers of text formats that can be proven on this machine (`maya-reader/`,
`civil3d-reader/`). The five here are native: C# written against the product's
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
```

It raises instead of guessing: `NoEntryPoint` when a program has no entry point
at all, `ProductNotInstalled` when the entry point was reached but the product is
not on this machine, `HostUnavailable` when this process cannot call it. It
never returns an empty document, because an empty document cannot be told apart
from a file with nothing in it.

## What each one is, and what has actually been proven

| Program | Directory | Compiled against | Target | Compiles here | Run inside the product |
|---|---|---|---|---|---|
| Revit | `revit/` | `RevitAPI.dll` + `RevitAPIUI.dll`, NuGet `Nice3point.Revit.Api.RevitAPI(-UI)` 2026.4.0 (net8) and 2027.0.0 (net10) | `net8.0-windows7.0`; `net10.0-windows7.0` | yes, 0 warnings 0 errors, both targets | **no** |
| Inventor | `inventor/` | `Autodesk.Inventor.Interop`, NuGet `TylerWarner.Inventor.Api.Interop` 2026.4.1 | `net8.0` | yes, 0 warnings 0 errors | **no** |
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
export DOTNET_ROOT=$HOME/dotnet PATH=$HOME/dotnet:$PATH     # .NET 8 SDK, installed 2026-12-09
for p in inventor revit civil3d navisworks max; do (cd native/$p && dotnet build); done
```

Five builds, `Build succeeded`, 0 warnings, 0 errors each. The exact log is
`evidence/build-log.txt`. Build output (`bin/`, `obj/`) is not committed.

## The refusal, run for real

`native/tests/test_registry.py` (8 tests, all passing) calls the registry for
every program on a machine where no Autodesk product is installed. The real
messages are in `evidence/refusals.txt`:

- `inventor` -> `ProductNotInstalled`: "Inventor is not installed on this
  machine: Autodesk.Inventor.Interop was not found (probed:
  Autodesk.Inventor.Interop=missing)".
- `3dsmax` -> `ProductNotInstalled`: "3ds Max is not installed on this machine:
  3ds Max host (GlobalInterface.Instance is null) was not found (probed:
  Autodesk.Max=present)". The assembly loads; the product is not running, and
  the refusal says which of the two is missing.
- `revit`, `civil3d_native`, `navisworks` -> `HostUnavailable`: the assembly is a
  Windows build (or a .NET Framework 4.8 build) that this Linux .NET 8 host
  cannot load. The refusal names the assembly and the reason.
- `fusion` -> `NoEntryPoint`, with the reason above.

Every one of those messages ends "Nothing was read; this is a refusal, not an
empty scene."

## What is proven, and what is not

Proven today: five entry points compile against real reference assemblies; the
registry reaches each of them and gets a named refusal on a machine without the
products; the registry raises rather than returning an empty document; the
contract is the same `instinct.scene/1` document the Python readers return.

Not proven: that any of these five reads a real file. That needs a machine with
the product, or the Revit Design Automation engine. The Revit reader is packaged
as an AppBundle (`RevitApp.cs`: `RevitCommand` as `IExternalCommand`, `RevitApp`
as `IExternalDBApplication`) precisely so it runs through the route this
repository already has - `client/adsk_da_client.py` submitting an AppBundle -
rather than a second Revit path. That route has not been exercised either.

## Layout

```
contract/Scene.cs        ISceneReader, Scene, ProductNotInstalledException, JSON writer, availability probe
registry.py              the server-facing registry: program -> entry point, refuses by name
tests/test_registry.py   8 tests, run against the real built assemblies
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
