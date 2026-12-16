# bridge/ - the Autodesk-facing zone

Everything here links, or is loaded by, a proprietary Autodesk host. Our source is GPL-3.0-or-later; the section 7
permission in `LICENSE-EXCEPTION.md` is what allows these files to link the named assemblies and to be conveyed as
binaries without ever redistributing them.

The rule for this zone: the bridge carries no product logic. It forwards a command and returns a result. Anything that
can be decided outside the host belongs in the core, not here.

Contents today:

- `mass-report/` - the Design Automation command, its AppBundle manifest and activity definition. Moved here from the
  core in the licensing restructure, because `MassReportCommand.cs` compiles against the AutoCAD managed assemblies.

Still in `native/` and not moved yet: `native/revit/`, `native/navisworks/`, `native/inventor/`, `native/max/`,
`native/autocad/`, `native/civil3d/` and `native/contract/`. They move in stage 2, because their project files
reference each other by relative path and moving them without a .NET build here would be a silent break rather than a
reviewable one.
