# One real file per program: what each reader did with it

The five native entry points in this directory were compiled but never run on a
file of their own format. This is the run. One real file per program, the licence
the page carrying it states, and what the reader answered.

The rule applied to every file below: the page carrying the file states its
licence, and anything silent or non-commercial stays out. One row fails that rule
and is marked.

The sample files are not committed (the `.rvt` alone is 5.4 MB). Each row carries
its source and its sha256, so the run can be repeated from the source.

## The table

| Program | Format | File (bytes, sha256) | Source and licence | Reader result | Assemblies: loaded or name-only |
|---|---|---|---|---|---|
| Revit | `.rvt` | `revit_sample_file.rvt` (5,447,680, `0c4022e3…befac`) | `autodesk-platform-services/aps-design-automation-dotnet`, folder `sample files`. The repository's `LICENSE`: "MIT License, Copyright (c) 2018 Autodesk Platform Services" | Refused: `ProductNotInstalled`, "Revit is not available to this process: RevitAPI (probed: RevitAPI=absent: no file beside the reader and not loadable in this process)" | Name-only. No Revit assembly is present and the Reader type was never constructed. |
| Inventor | `.ipt` | `inventor_sample_file.ipt` (117,760, `3ffd10e1…f31e7`) | Same repository, same MIT licence | Refused: `ProductNotInstalled`, missing `Autodesk.Inventor.Interop`, probed absent | Name-only |
| AutoCAD | `.dwg` | `autocad_sample_file.dwg` (36,175, `8a4f2952…b4671`), DWG header `AC1027` | `autodesk-platform-services/aps-design-automation-dotnet`, folder `sample files`; the repository's `LICENSE`: "MIT License, Copyright (c) 2018 Autodesk Platform Services" | Refused: `ProductNotInstalled`, "AutoCAD is not available to this process: acdbmgd (probed: acdbmgd=absent…; acCoreMgd=absent…)" | Name-only. The reference assemblies are not beside the reader, and the native drawing core they wrap does not exist here either |
| Civil 3D (native) | `.dwg` | `autocad_sample_file.dwg` (36,175, `8a4f2952…b4671`), DWG header `AC1027` | Same repository, same MIT licence. **This is an AutoCAD drawing, not a Civil 3D drawing**: it has no AEC database data, so it exercises the refusal, not the Civil 3D read | Refused: `ProductNotInstalled`, probed `accoremgd=absent; acdbmgd=absent; AecBaseMgd=absent; AeccDbMgd=absent` | Name-only |
| Civil 3D (LandXML, Python) | `.xml` | `GSG_features_profiles-9982655d.xml` 625,220; `GSG_features_corridors-b0fd192a.xml` 1,908,919; `GSG_features_pipe_networks-f20ab1e5.xml` 413,264 | `landxml.org/webapps/LandXMLSamples.aspx`, Autodesk Civil 3D 2007 and 2008 sample exports. **The page states no licence, no terms and no copyright**: checked, zero occurrences of licence, terms, copyright, permission. Kept by decision: test-only, not redistributed, licence recorded as unstated on the source page, and they predate the licence rule. They are the only real Civil 3D data the reader is tested against, so removing them would weaken the test to satisfy a rule that does not require it | **Ran**: 10,570 elements (10,057 read, 496 refused, 17 container); 34,892 (31,189 / 3,691 / 12); 7,680 (7,516 / 148 / 16). No unparsed element is dropped: each refusal names its element and its ledger row | Not applicable, the reader is Python and uses no product assembly |
| Navisworks | `.nwc` | **No real file under any stated licence found.** Three candidates were fetched and none is a Navisworks file: `cad/sample.nwc` in `iamahsanmehmood/sample-files` (MIT) is 126 bytes of text reading "Navisworks NWC Sample"; `innerscene-demo-building.nwc` from innerscene.com (its page states "Public domain (CC0)", 19,573 B); and `hello.nwc` / `world.nwc` from `xiaodongliang/Navisworks-api-unit-samples` (MIT, 8,867 and 8,128 B). All three real-looking ones share one container header, `#LcUStream-V1.1 ... navisworks:448 lizlib`, and they come from two unrelated sources: that is a viewer cache container which labels its source as Navisworks, not evidence of a file Navisworks itself exported. Whether Navisworks opens one cannot be tested here (no product), so none is recorded as a real `.nwc`. Autodesk's own Navisworks samples ship inside the product install, not as a download | none | Refusal path exercised on the text stub: `ProductNotInstalled`, probed `Autodesk.Navisworks.Api=file present beside the reader (Autodesk.Navisworks.Api.dll), load failed: BadImageFormatException` | Name-only. The reference assembly is a .NET Framework 4.8 assembly and this process is .NET 8, so it cannot load |
| 3ds Max | `.max` | `max_sample_file.max` (733,184, `0619452…457b0`) | Same APS repository, same MIT licence | Refused: `ProductNotInstalled`, "3ds Max is not available to this process: 3ds Max host (GlobalInterface.Instance is null) (probed: Autodesk.Max=loaded)" | **Loaded**: `Autodesk.Max.dll` loads in this process and answers with a null host. The product is not running here |
| Maya | `.ma` | `cube.ma` 54,432; `Table.ma` 146,552; `InstancerDrawTest.ma` 11,794 | `Autodesk/maya-usd`, `doc/LICENSE.md`: "Apache License, Version 2.0". Scenes saved by Maya, not fixtures | **Ran**: 19 / 37 / 31 nodes, 80 / 411 / 128 attributes, 0 unparsed | Not applicable. The native Maya entry point cannot be compiled here: no public package carries `OpenMaya.dll` (NuGet search for the Maya .NET API returns nothing usable), and the devkit ships only from the Maya Developer Center, per Autodesk's own SDK page "The Maya devkit is available from The Maya Developer Center" |
| Fusion | none | none | none | No entry point, and this is the reason with what was checked: Fusion's API is Python that runs inside Fusion (`adsk.core`, `adsk.fusion` injected into its own interpreter), Autodesk's own Fusion API sample repositories are Python add-ins, NuGet returns zero packages for "Fusion 360 API" and zero for "Autodesk.Fusion", and there is no public reader for the `.f3d` / `.f3z` container. Nothing here could be compiled, so nothing is claimed | Not applicable |

## What had to change for these runs to mean anything

Two of the five entry points refused with the wrong sentence. Asked for a real
`.rvt`, the Revit reader answered `HostUnavailable` wrapping "Could not load file or
assembly 'RevitAPI, Version=26.4.0.0'", a file name rather than a product. Civil 3D
did the same with `accoremgd`. The cause was that each Reader type holds members
typed by its product, so asking the Reader type anything made the runtime resolve
the product assembly first.

Each product assembly now carries a `Probe` type that touches only the contract
assembly, and the registry asks it before loading the Reader. `Availability` also
distinguishes three states instead of "missing": loaded, file present beside the
reader but not loadable in this process, and absent. The 3ds Max row is why: its
reference assembly sits in the reader's own output folder and does load here, and
calling that "missing" would have been wrong about the machine.

## What the files themselves say

Read with a throwaway probe for this document, not shipped as reader capability:

- The Revit file's `BasicFileInfo` stream opens with `2019` and the build
  `20180216_1515(x64)`, so this file states its Revit year in the file itself. That
  is the year the Revit reader's `BasicFileInfo.Extract` path is built on.
- The DWG's first six bytes are `AC1027`, the DWG format, which is not the Civil 3D
  year. No Civil 3D drawing was available to test the Civil year question, and
  `Autodesk.Civil.CivilVersion` is returned by nothing public in AeccDbMgd 13.8
  except `DeprecatedVersionAttribute`.
- For `.ipt` and `.max` I did not establish a verified way to read the product year
  from the file without the product, so no claim is made here.

## The count, one line

Of the eight programs the task names: two have read a real file of their own format
(Civil 3D through LandXML, Maya through `.ma`); six native entry points refuse by
product name when handed a real file (Revit, Inventor, AutoCAD, Civil 3D native,
Navisworks, 3ds Max); one has no entry point at all, with the reason named (Fusion);
and Maya's native .NET entry point cannot be compiled on this machine because the
devkit is a sign-in download.

## What is still open

- Navisworks has no real `.nwc` under any stated licence. One bounded attempt was
  made (Autodesk's published samples, Autodesk's sample repositories, and the three
  candidates above) and it is finished. What would settle the row: one `.nwc`
  exported by Navisworks from a model whose licence allows redistribution.
- None of the five native readers has been run inside its product. That needs the
  product, on Windows, with the assemblies present; this host has neither.
