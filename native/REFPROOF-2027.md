# The reference path, walked as far as it goes without the product

The five native entry points had never been run. This is the next best thing, and it
is more than a compile: compile the reader against a real 2027 reference set, then
load that set and resolve a real type out of it by reflection, and report the type and
the version that answered.

Program picked: **Revit**. It has the smallest dependency set of the five (two
packages, one product assembly), so a failure would be about the reference path and
not about a pile of interop.

## What was done

1. `native/revit/AdskScene.Revit.csproj` targets two frameworks from one source file:
   `net8.0-windows7.0` against Revit 2026 (Nice3point 2026.4.0, RevitAPI 26.4.0.0) and
   `net10.0-windows7.0` against Revit 2027 (Nice3point 2027.0.0, RevitAPI 27.0.0.0).
   `RevitApp.cs`, the Design Automation AppBundle entry, stays net8 only because
   `Autodesk.Forge.DesignAutomation.Revit` has no 2027 build.
2. `native/registry.py` picks the build that matches the runtime an entry declares.
   With two targets in one folder tree, sorted paths would hand the .NET 8 host the
   .NET 10 build, which it cannot load, and the refusal would be about our folder
   layout instead of the product.
3. `native/tools/refprobe/` is new: it takes an assembly path and a type name, tries to
   load the assembly for real, and when that fails it resolves the type from metadata
   with `MetadataLoadContext` and says which route answered.

## Which 2027 build, because there is more than one

Three Revit 2027 packages exist and they are not the same build:

| Package | Assembly version | File version |
|---|---|---|
| Nice3point.Revit.Api.RevitAPI 2027.0.0 | 27.0.0.0 | 27.0.0.370 |
| Nice3point.Revit.Api.RevitAPI 2027.0.20 | 27.0.20.0 | 27.0.20.10 |
| Nice3point.Revit.Api.RevitAPI 2027.4.0 | 27.4.0.0 | 27.4.0.31 |

The net10 target is pinned to **2027.0.0**, the release build, because that is the set
the 2027 assemblies were verified against and a reader should bind to the surface an
installed 2027 has, not to a later update. All three compile; the 2027.4.0 build was
run and also gives 0 errors. A report that says "built against Revit 2027" without the
build number cannot be reproduced, so the build number is in the manifest.

## The proof

Revit 2027 release reference assembly, `RevitAPI.dll`, package 2027.0.0, 33,953,112
bytes, sha256 `fa938ecb…7acc9`:

```
file version   : 27.0.0.370
product version: 27.0.0.0
load           : FAILED in this process: BadImageFormatException
load           : metadata only (MetadataLoadContext)
loaded         : RevitAPI, Version=27.0.0.0, Culture=neutral, PublicKeyToken=null
type           : Autodesk.Revit.DB.Document
type assembly  : RevitAPI, Version=27.0.0.0, Culture=neutral, PublicKeyToken=null
```

and the same assembly resolving the type the reader holds as its host handle:

```
type           : Autodesk.Revit.ApplicationServices.Application
type assembly  : RevitAPI, Version=27.0.0.0, Culture=neutral, PublicKeyToken=null
```

The reader itself, built for net10 against that set, resolving its own type and its
member signatures:

```
type           : AdskScene.Revit.Reader
public members : Method System.String Check()
                 Method System.String Probed()
                 Method AdskScene.Scene Read(System.String)
                 Method AdskScene.Scene ReadDocument(Autodesk.Revit.DB.Document, System.String, System.Boolean)
```

`ReadDocument` names `Autodesk.Revit.DB.Document` in its signature, and that type came
from `RevitAPI, Version=27.0.0.0`. The entry point is bound to the 2027 API, not to a
name it hoped for.

## The finding: three of the six cannot load here, ever

`RevitAPI.dll` **cannot be loaded into a .NET process on this machine at all.** Its CLR
header says `ILONLY=False`, `NATIVE_ENTRYPOINT=True`: a mixed-mode assembly, which the
runtime refuses on Linux with `BadImageFormatException`. Compiling against it works
because the compiler reads metadata; loading it does not, on any framework, for any
purpose, here. That is why the types above answered from metadata.

| Product | Assembly | Kind | Loads in a .NET process on Linux | Type resolved |
|---|---|---|---|---|
| Revit 2027 (Nice3point 2027.0.0) | RevitAPI 27.0.0.0 | mixed-mode | No, metadata only | `Autodesk.Revit.DB.Document`, `Autodesk.Revit.ApplicationServices.Application` |
| Civil 3D 2027 (Civil3D.NET 13.9.628) | AeccDbMgd 13.9.0.628 | mixed-mode | No, metadata only | `Autodesk.Civil.ApplicationServices.CivilDocument` |
| Navisworks (Speckle.Navisworks.API 2026.0.1) | Autodesk.Navisworks.Api 23.0.0.0 | mixed-mode | No, metadata only | `Autodesk.Navisworks.Api.Document` |
| AutoCAD 2027 (AutoCAD.NET 26.0.0) | acdbmgd 26.0.0.0 | pure IL | Yes | `Autodesk.AutoCAD.DatabaseServices.Database` |
| 3ds Max (3dsMax_API_x64 2022.0.2) | Autodesk.Max 24.0.0.923 | pure IL | Yes | `Autodesk.Max.GlobalInterface` |
| Inventor (TylerWarner.Inventor.Api.Interop 2026.4.1) | Autodesk.Inventor.Interop 30.40.43500.0 | pure IL | Yes | `Inventor.Application` |

For the three mixed-mode rows, the sentence to carry: **exercising anything beyond
metadata needs a Windows host with the product installed, and nothing on this host
changes that.** The three pure-IL rows load and resolve here, which means their
reference path can be walked all the way; it still does not mean the product runs.

## AutoCAD: the second reader, and the one whose reference set loads

AutoCAD had no entry point at all, so it was the next one finished. `native/autocad/`
now holds the same shape as the others: `Scene Read(string path)` against
`acdbmgd`/`accoremgd`, a `Probe` that touches only the contract, and a registry row.

Its reference set is pure IL, which changes what the proof can say. `acdbmgd` 26.0.0.0
loads into this process for real, so the type resolves through normal reflection, not
through metadata:

```
load           : runtime
loaded         : acdbmgd, Version=26.0.0.0
type           : Autodesk.AutoCAD.DatabaseServices.Database
type assembly  : acdbmgd, Version=26.0.0.0
```

And the reader's own assembly references name the set it bound to, per target:

```
net10 build references: accoremgd 26.0.0.0, acdbmgd 26.0.0.0     (AutoCAD 2027)
net8  build references: accoremgd 25.0.0.0, Acdbmgd 25.0.0.0     (AutoCAD 2026)
```

That is the whole reference path walked: the assembly loads, the type resolves, and
the reader's metadata says which version it compiled against. What it still cannot do
is read a drawing, because the native drawing core (`acdb` itself) is Windows-only and
is not here. Handed a real DWG the reader refuses by name:

```
AutoCAD is not available to this process: acdbmgd
(probed: acdbmgd=absent: no file beside the reader and not loadable in this process; acCoreMgd=absent…)
```

## Build dependencies

A build that needs an SDK we installed is a build somebody else cannot reproduce until
they install it too, so the manifest carries these:

| Tool | Version | Needed for |
|---|---|---|
| .NET SDK | 8.0.428 | the net8 targets (Revit 2026, Inventor, Civil 3D) and the pythonnet host the registry uses |
| .NET SDK | 10.0.405 | the net10 target of `native/revit`; the Revit 2027 packages support `net10.0-windows7.0` only |
| Python 3 with pythonnet | as installed in the sandbox | `native/registry.py` calling the .NET entry points; without it the registry refuses by name |

## What this does not prove

- Nothing ran inside Revit. No document was opened, no element read, no scene produced.
  A refusal is still the only runtime answer this machine can give.
- Two types resolving proves the assembly is the right one and its metadata is readable.
  It does not prove every API the reader calls exists with the same signature; the
  compile is what covers the reader's own call sites, and it covers them for the 2027
  target as of this commit.
- The Forge Design Automation path stays on 2026, because that package has no 2027 build.

## Reproduce

```
export DOTNET_ROOT=$HOME/dotnet10        # .NET 10 SDK, needed for the 2027 target
cd native/revit && dotnet build           # both targets, 0 errors
cd ../tools/refprobe && dotnet build
refprobe <path to RevitAPI.dll from Nice3point 2027.0.0> Autodesk.Revit.DB.Document
refprobe <path to AdskScene.Revit.dll from bin/Debug/net10.0-windows7.0> \
         AdskScene.Revit.Reader <that same folder> --signatures
python3 ../tools/make-manifest.py         # from the repo root
```
