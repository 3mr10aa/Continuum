# The reference path, walked as far as it goes without the product

The five native entry points had never been run. This is the next best thing, and it
is more than a compile: compile the reader against a real 2027 reference set, then
load that reference set and resolve a real type out of it by reflection, and report
the type and the version that answered.

Program picked: **Revit**. It has the smallest dependency set of the five (two
packages, one product assembly), so a failure would be about the reference path and
not about a pile of interop.

## What was done

1. `native/revit/AdskScene.Revit.csproj` now targets two frameworks from one source
   file: `net8.0-windows7.0` against Revit 2026 (Nice3point 2026.4.0, assembly
   26.4.0.0) and `net10.0-windows7.0` against Revit 2027 (Nice3point 2027.4.0,
   assembly 27.4.0.0, file version 27.4.0.31). `RevitApp.cs`, the Design Automation
   AppBundle entry, stays net8 only because the Forge package has no 2027 build.
2. `native/registry.py` now picks the build that matches the runtime an entry
   declares. With two targets in one folder tree, sorted paths would have handed the
   .NET 8 host the .NET 10 build, which it cannot load.
3. `native/tools/refprobe/` is new: it takes an assembly path and a type name, tries
   to load the assembly for real, and when that fails it resolves the type from
   metadata with `MetadataLoadContext` and says which route answered.

Ran: `dotnet build` in `native/revit` -> 0 warnings, 0 errors for both targets;
`cd native && python3 -m unittest discover -s tests` -> 15 tests, OK.

## The proof

Revit 2027 reference assembly, `RevitAPI.dll`, sha256 `ae3ba1e6…0621ab`, 34,031,960
bytes, package Nice3point 2027.4.0:

```
load           : FAILED in this process: BadImageFormatException
load           : metadata only (MetadataLoadContext)
loaded         : RevitAPI, Version=27.4.0.0, Culture=neutral, PublicKeyToken=null
type           : Autodesk.Revit.DB.Document
type assembly  : RevitAPI, Version=27.4.0.0, Culture=neutral, PublicKeyToken=null
public members : Equals | GetHashCode | GetTypeOfStorage | get_TypeOfStorage | get_Settings
```

And the reader itself, built for net10 against that set, resolving its own type and
its member signatures:

```
type           : AdskScene.Revit.Reader
public members : Method System.String Check()
                 Method System.String Probed()
                 Method AdskScene.Scene Read(System.String)
                 Method AdskScene.Scene ReadDocument(Autodesk.Revit.DB.Document, System.String, System.Boolean)
```

`ReadDocument` names `Autodesk.Revit.DB.Document` in its signature. That type came
from `RevitAPI, Version=27.4.0.0`, so the reader's entry point is bound to the 2027
API, not to a name it hoped for.

## The finding, and it is worth more than the compile

`RevitAPI.dll` **cannot be loaded into a .NET process on this machine at all.** It is
a mixed-mode assembly: `ILONLY=False`, `NATIVE_ENTRYPOINT=True` in its CLR header, so
the runtime refuses it with `BadImageFormatException` on Linux. The same is true of
Civil 3D's `AeccDbMgd.dll` and Navisworks' `Autodesk.Navisworks.Api.dll`. A compile
against them works because the compiler reads metadata; loading them does not, on any
framework, for any purpose, here.

That is why the type above was resolved from metadata. It is the honest ceiling of
the reference path on this host: the types and versions answer, the assembly does not
execute.

## Which reference sets can even load here

| Product and set | Assembly version | Loads in a .NET process on Linux | Type resolved | Route |
|---|---|---|---|---|
| Revit 2027 (Nice3point 2027.4.0, net10) | RevitAPI 27.4.0.0, file 27.4.0.31 | No: mixed-mode, `BadImageFormatException` | `Autodesk.Revit.DB.Document`, `Autodesk.Revit.ApplicationServices.Application` | metadata |
| Revit 2026 (Nice3point 2026.4.0, net8) | RevitAPI 26.4.0.0, file 26.4.0.32 | No: mixed-mode | `Autodesk.Revit.DB.Document` | metadata |
| Civil 3D 2027 (Civil3D.NET 13.9.628, net10) | AeccDbMgd 13.9.0.628 | No: mixed-mode | `Autodesk.Civil.ApplicationServices.CivilDocument` | metadata |
| AutoCAD 2027 (AutoCAD.NET 26.0.0, net10) | acdbmgd 26.0.0.0 | Yes | `Autodesk.AutoCAD.DatabaseServices.Database` | runtime |
| 3ds Max (3dsMax_API_x64 2022.0.2, net8) | Autodesk.Max 24.0.0.923 | Yes | `Autodesk.Max.GlobalInterface` | runtime |
| Navisworks (Speckle.Navisworks.API 2026.0.1, net48) | Autodesk.Navisworks.Api 23.0.0.0 | No: mixed-mode | `Autodesk.Navisworks.Api.Document` | metadata |
| Inventor (TylerWarner.Inventor.Api.Interop 2026.4.1, net8) | Autodesk.Inventor.Interop 30.40.43500.0 | Yes | `Inventor.Application` | runtime |

The rule behind the column: pure-IL assemblies (`ILONLY=True`) load and resolve at
run time here; mixed-mode ones (`ILONLY=False`, `NATIVE_ENTRYPOINT=True`) only ever
answer from metadata. Nothing about the product is proved by either.

One version note: the 2027 Revit set used here reports assembly 27.4.0.0 and file
version 27.4.0.31. If a 27.0.0.370 set is in hand elsewhere, that is a different
build of the same year, and the version in a report should name which set it came
from.

## What this does not prove

- Nothing ran inside Revit. No document was opened, no element read, no scene
  produced. A refusal is still the only runtime answer this machine can give.
- The types named are two of thousands. Resolving them proves the assembly is the
  right one and its metadata is readable, not that every API the reader calls exists
  with the same signature. The compile is what covers the reader's own call sites,
  and it covers them for the 2027 target as of this commit.
- The Forge Design Automation path stays on 2026: `Autodesk.Forge.DesignAutomation.Revit`
  has no 2027 build, so the AppBundle still packages against Revit 2026.

## Reproduce

```
export DOTNET_ROOT=$HOME/dotnet10        # .NET 10 SDK, needed for the 2027 target
cd native/revit && dotnet build           # both targets, 0 errors
cd ../tools/refprobe && dotnet build
refprobe <path to RevitAPI.dll> Autodesk.Revit.DB.Document
refprobe <path to AdskScene.Revit.dll from bin/Debug/net10.0-windows7.0> \
         AdskScene.Revit.Reader <that same folder> --signatures
```
