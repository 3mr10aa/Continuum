# Continuum Autodesk Bridge Exception

Additional permission under section 7 of the GNU General Public License, version 3.

Continuum is licensed under GPL-3.0-or-later (see LICENSE). This file adds one permission, and it applies only to the
files under `native/` and `bridge/` that carry it, and to no other part of Continuum.

You may link those files against the Autodesk assemblies named below, and convey the resulting binaries, provided
that:

1. no Autodesk assembly, and no file copied from an Autodesk installation, is included in what you convey; the
   recipient supplies their own from their own licensed installation;
2. the binaries are conveyed under GPL-3.0-or-later together with this permission, and this permission is kept with
   them;
3. the Autodesk assemblies are not modified, and no right in them is sublicensed or transferred.

The assemblies this permission names, as the tree stands today:

- `RevitAPI.dll`, `RevitAPIUI.dll` - Autodesk Revit, for the add-in in `native/revit/` and the AppBundle it packages.
- `Autodesk.Navisworks.Api.dll` - Autodesk Navisworks, for `native/navisworks/`.
- `Autodesk.Inventor.Interop.dll` - Autodesk Inventor, for `native/inventor/`.
- `Autodesk.Max.dll` - Autodesk 3ds Max, for `native/max/`.
- AutoCAD managed assemblies (`acdbmgd.dll`, `accoremgd.dll`, `AcMgd.dll`, `AcCoreMgd.dll`) and the Civil 3D
  assemblies (`AeccDbMgd.dll`, `AecBaseMgd.dll`) - only where an operation cannot be performed through COM.

This list shrinks as components move off the SDK: Navisworks, Inventor and 3ds Max each have a COM or batch route
recorded in `autodesk-api-languages-table.md`, and AutoCAD and Civil 3D move to `drivers/com/`. When a component no
longer references an assembly, its name comes off this list in the same commit.

What this permission does not do: it does not make any Autodesk assembly free software, does not grant any right to
redistribute one, does not alter the terms of any Autodesk agreement, and does not extend to any file outside the
paths named above. It relaxes our licence only. The rest of the tree remains GPL-3.0-or-later with no exception.
