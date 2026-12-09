# The same file in every program: what each one answered

Written 2026-12-09 15:25 EET. Three files we already hold were handed to every
entry point in `native/registry.py`, through one call, `registry.read(path,
program=...)`. Nine program keys, three files, 27 attempts, recorded in
`evidence/cross-program.tsv` and reproduced by `tools/cross-program.py`.

The point of the exercise is the comparison, and the honest form of it on this
host is this: **no Autodesk product is installed here, so no product opened
anything.** Every column for an uninstalled program is empty and named with the
sentence that program's entry point returned. Nothing in this document is filled
in from documentation, and no cell is a guess about what a program would say.

## The three files

| File | Bytes | sha256 | Where it came from |
|---|---|---|---|
| `autocad_sample_file.dwg` | 36,175 | `8a4f2952a9693e3926199472c6e3871b879540b9b49924774fa618a03f7b4671` | `autodesk-platform-services/aps-design-automation-dotnet`, folder `sample files`, MIT |
| `cube.ma` | 54,432 | `212335b2dcf4743cfd38032b5d5b537de961846f8e22fa3d25822872fd2465c6` | `Autodesk/maya-usd`, Apache 2.0; saved by Maya 2017 |
| `GSG_features_profiles-9982655d.xml` | 625,220 | `87ef81c7b9f37462a5856d338a1c9853b0ea82096dfd3b1af204c0b38b24d0f7` | LandXML sample set for Civil 3D 2007, landxml.org; the page states no licence (see `REAL-FILES.md`) |

## The matrix

`READ` means the reader returned an `instinct.scene/1` document for that file.
Every other cell is the refusal, in the program's own words, shortened only by
cutting the repeated tail "Nothing was read; this is a refusal, not an empty
scene."

| Program (entry point) | `.dwg` (AutoCAD drawing) | `.ma` (Maya scene) | `.xml` (Civil 3D export) |
|---|---|---|---|
| **AutoCAD** (`native/autocad/Reader.cs`) | refused `ProductNotInstalled`: acdbmgd, acCoreMgd absent | refused, same sentence | refused, same sentence |
| **Revit** (`native/revit/Reader.cs`) | refused `ProductNotInstalled`: RevitAPI absent | refused, same sentence | refused, same sentence |
| **Civil 3D native** (`native/civil3d/Reader.cs`) | refused `ProductNotInstalled`: accoremgd, acdbmgd, AecBaseMgd, AeccDbMgd absent | refused, same sentence | refused, same sentence |
| **Civil 3D LandXML** (`civil3d-reader/readers/civil3d_landxml.py`) | refused `FormatRefused`: "not a LandXML document: no `<LandXML>` root in the first 400 bytes" | refused, same sentence | **READ**: 10,570 elements, 10,057 read, 496 refused, 17 container; 2,588 cgpoints, 7 alignments, 1 profile, 1 surface of 2,405 points and 4,727 faces |
| **Navisworks** (`native/navisworks/Reader.cs`) | refused `ProductNotInstalled`: Autodesk.Navisworks.Api present beside the reader, load failed `BadImageFormatException` | refused, same sentence | refused, same sentence |
| **Inventor** (`native/inventor/Reader.cs`) | refused `ProductNotInstalled`: Autodesk.Inventor.Interop absent | refused, same sentence | refused, same sentence |
| **3ds Max** (`native/max/Reader.cs`) | refused `ProductNotInstalled`: GlobalInterface.Instance is null, `Autodesk.Max=loaded` | refused, same sentence | refused, same sentence |
| **Maya `.ma`** (`maya-reader/readers/maya_ma.py`) | refused `FormatRefused`: "not a Maya ASCII scene: first line is the DWG's `AC1027` header" | **READ**: 19 nodes, 80 attributes, 4 connections, 147 statements, 0 unparsed; mesh with 8 vertices, 12 edges, 6 faces, 14 UVs | refused `FormatRefused`: "not a Maya ASCII scene: first line is `<?xml version="1.0"?>`" |
| **Maya native .NET** | not compiled: no public package carries `OpenMaya.dll`, the devkit is a sign-in download | same | same |
| **Fusion** | refused `NoEntryPoint`: its API exists only inside a running Fusion | same | same |

Two of 27 attempts read anything. The other 25 are four different kinds of "no",
and the difference matters when this is read as a status report:

* the product is absent from this machine (AutoCAD, Revit, Inventor, Civil 3D native);
* the assembly is here but cannot load into this process at all (Navisworks, .NET Framework 4.8);
* the assembly loads and the product is not running (3ds Max);
* the file is not that reader's format (both Python readers, on the other two files);
* there is nothing to build (Fusion, Maya native).

## The file every program claims: the `.dwg`

All eight products in the task list can be handed a `.dwg` in principle. Here,
all eight refused, each in a different sentence. That is the reason
`native/registry.py` deliberately does not map `.dwg` to a program: AutoCAD and
Civil 3D both write it, and a Civil 3D drawing opened by an AutoCAD reader comes
back as plain geometry, not as the program it came from. That reason is recorded
in the `BY_EXTENSION` comment in the code.

It is a design reason, not a measurement, and the difference is the point. The
measurement would be one `.dwg` opened in AutoCAD and in Civil 3D with both
counts side by side, and that needs both products. Until then the claim "AutoCAD
sees geometry where Civil 3D sees a corridor" stays a hypothesis that our own
code has not tested.

What the file itself says, without any program: its first six bytes are
`AC1027`, the DWG format version, which is not a Civil 3D year and not an entity
count.

## What each program calls the object classes

Only the two readers that ran can answer this, and they answer in each product's
own vocabulary, which is the vocabulary the comparison will need later:

* **Maya, `cube.ma`**: `transform` 5, `camera` 4, `script` 2, `mesh` 1,
  `displayLayer` 1, `displayLayerManager` 1, `lightLinker` 1,
  `poseInterpolatorManager` 1, `renderLayer` 1, `renderLayerManager` 1,
  `shapeEditorManager` 1.
* **Maya, `Table.ma`**: 22 node types, including `RenderMan` 5, `PxrDisney`,
  `PxrFractal`, `RMSEnvLight`, `shadingEngine`, `materialInfo`, `partition` 2,
  `groupId`, `creaseSet`, `hyperGraphInfo`, `hyperLayout`, `hyperView`.
* **Civil 3D, the profiles export**: `Alignment` 7, `CgPoint` 2,588,
  `Surface` 1 (2,405 `P` points, 4,727 `F` faces), `Profile` 1, and the refused
  `CrossSect` 117 and `Parcel` 5.

## What each program says it cannot read

* **Maya**: `.mb` binary scenes, with the reason (no vendor-published format,
  needs Maya or `mayapy`). Referenced scenes (`file -rfn`) are recorded and not
  read. Two connection ends in `cube.ma` point at nodes Maya creates at startup;
  they are named in `data.dangling_connection_ends`, not dropped.
* **Civil 3D LandXML**: `CrossSect` (ledger rows 14, 15, 16, 17, 20, 417),
  `Parcel` (rows 18, 19), `Roadway` (no ledger row, outside the 420-class
  ledger), and `PointFiles`, whose points live in an external binary `.tin`.
  Refused elements take their whole subtree with them, and the children are
  counted and named rather than skipped.
* **The other six**: nothing yet, because none of them opened a file.

## What was not done, and why

* **No drawing was modified.** The files above are vendor samples, not Amr's, and
  none was edited. Nothing was converted, re-saved or round-tripped.
* **A DWG to DXF conversion or a re-save** would need a product to do it. It
  would also change the file, so it would only be done on a copy, and it is not
  attempted here.
* **Parsing the `.dwg` ourselves** would mean writing a new binary format reader,
  which is outside this line by the earlier instruction not to add more format
  readers.
* **No product's own report exists**, because no product is installed. The empty
  columns stay empty and named.
