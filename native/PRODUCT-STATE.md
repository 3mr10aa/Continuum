# One line per product: has a real file been read

Written 2026-12-09 18:25 EET on the Linux host that built this tree. No Autodesk
product is installed on it. The rule for the fourth column: a row that has never
been run says so, and no cell is filled with what the code suggests it would do.

| Product | Entry point | Format it reads | Real file of that format read and named? | What is missing |
|---|---|---|---|---|
| **Maya** | `maya-reader/readers/maya_ma.py` (Python, reached by `registry.read`). The native .NET entry point cannot be compiled here | `.ma` Maya ASCII, a documented MEL subset | **Yes.** `cube.ma` 54,432 B sha256 `212335b2…65c6` (19 nodes, 147 statements, 0 unparsed), `Table.ma` 146,552 B `2df7512b…d869` (37 nodes, 883 statements, 0 unparsed), `InstancerDrawTest.ma` 11,794 B `2198793f…db30` (31 nodes, 263 statements, 0 unparsed). All three saved by Maya, from `Autodesk/maya-usd`, Apache 2.0 | `.mb` binary scenes, referenced scenes, deformed geometry. The native .NET entry point needs the Maya devkit, which is a sign-in download |
| **Civil 3D** | `civil3d-reader/readers/civil3d_landxml.py` (Python, reached by `registry.read`) for the export format; `native/civil3d/Reader.cs` for the drawing itself | LandXML (the format Civil 3D exports), and `.dwg` through AeccDbMgd | **Yes, the export format.** `GSG_features_profiles-9982655d.xml` 625,220 B `87ef81c7…d0f7`: 10,570 elements, 10,057 read, 496 refused, 17 container. Corridors export 34,892 elements, pipes export 7,680. **No, the drawing.** The `.dwg` was handed to the native reader and refused by product name | The Civil 3D drawing model, which needs the product on Windows. Cross sections, parcels, roadways and external point files are refused by element name and ledger row |
| **AutoCAD** | `native/autocad/Reader.cs`, `Scene Read(string path)`, net8 against acdbmgd 25.0.0 and net10 against 26.0.0 | `.dwg` through the AutoCAD .NET API | **No, never run.** `autocad_sample_file.dwg` 36,175 B `8a4f2952…b4671`, header `AC1027`, was handed to it and refused: `ProductNotInstalled`, acdbmgd and acCoreMgd absent | Windows with AutoCAD installed, then `Database.ReadDwgFile` and the entity, layer, block and proxy tables |
| **Revit** | `native/revit/Reader.cs`, net8 against RevitAPI 2026.4.0 and net10 against 2027.0.0, plus the Design Automation AppBundle | `.rvt` through RevitAPI | **No, never run.** `revit_sample_file.rvt` 5,447,680 B `0c4022e3…befac` was handed to it and refused: `ProductNotInstalled`, RevitAPI absent. The file's own `BasicFileInfo` says 2019, read by a throwaway probe, not by the reader | Windows with Revit, or the Design Automation engine, which has never been submitted to |
| **Inventor** | `native/inventor/Reader.cs`, net8 against `Autodesk.Inventor.Interop` | `.ipt`, `.iam`, `.idw`, `.ipn` through the Inventor interop | **No, never run.** `inventor_sample_file.ipt` 117,760 B `3ffd10e1…31e7` was handed to it and refused: `ProductNotInstalled`, interop absent beside the reader | Windows with Inventor running, then `Document.SoftwareVersionCreated` for the year and the component, feature and sketch tree |
| **3ds Max** | `native/max/Reader.cs`, net48 against `Autodesk.Max`, year through MAXScript `getMaxFileVersionData` | `.max` through the 3ds Max SDK | **No, never run.** `max_sample_file.max` 733,184 B `0619452…57b0` was handed to it and refused: `ProductNotInstalled`, `GlobalInterface.Instance` is null (`Autodesk.Max=loaded`, so the assembly is here and the product is not running) | Windows with 3ds Max running, for the scene graph and for MAXScript to execute anything |
| **Navisworks** | `native/navisworks/Reader.cs`, net48 against `Autodesk.Navisworks.Api` | `.nwc`, `.nwd`, `.nwf` through the Navisworks API | **No, and no real file was even found.** Three candidates were examined and all three are one viewer-cache container, so none is recorded as a Navisworks export. The refusal path was exercised on a text stub: `BadImageFormatException`, a .NET Framework 4.8 assembly in a .NET 8 process | One `.nwc` or `.nwd` that Navisworks itself exported under a stated licence, and the product on Windows |
| **Fusion** | **None, and nothing can be built here** | none | **No, nothing to read.** Fusion's API is Python injected into Fusion's own interpreter (`adsk.core`, `adsk.fusion`). NuGet returns zero packages for "Fusion 360 API" and zero for "Autodesk.Fusion", and there is no public reader for the `.f3d`/`.f3z` container | A running Fusion. Nothing can be compiled against it from outside |

## The count

Two products have read a real file of their own format: Maya (`.ma`) and Civil 3D
(the LandXML export). Five have a native entry point that was handed a real file
and refused by product name: AutoCAD, Revit, Inventor, 3ds Max, and Civil 3D's
native reader. One product, Navisworks, has no real file to try. One, Fusion, has
no entry point at all. Maya's native .NET entry point is the one entry point that
could not be compiled here.

Full evidence per row, including every command and every refusal sentence:
`STATE-OF-THE-LINE.md`. The same files handed to every program:
`CROSS-PROGRAM.md`.
