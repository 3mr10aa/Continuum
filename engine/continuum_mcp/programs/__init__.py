"""The application's programs: one folder per program, one registry above them all.

The product owner's instruction on 11 December: the application is one organised tree, and
every program that joins it gets its own folder inside it rather than a second server beside
it. This package is the place those folders live.

A program is a folder that exposes two things:

* `PROGRAM_TOOLS` - the names it puts on the application's one tool surface;
* `register_<program>_tools(mcp, **options)` - the call that puts them there.

Everything else about a program is its own business: its data files, its plugin sources, its
scripts, its tests and its documentation all live inside its folder, named for what they are,
so the folder can be read without knowing this file.

Today there are two programs:

    autodesk/   the Autodesk tool set - AutoCAD, Civil 3D, Revit, APS, the offline DXF path,
                the canonical model and quantities layer, the desktop bridge, the Revit bundle
    unified/    many 2D drawings (one per discipline and level) read into one 3D model, the fixed
                coordination report, IFC4 and BCF out, and a gateway to other programs' MCP servers

Adding the next one is a folder and one line in `PROGRAMS`, not another entry point.
"""
from __future__ import annotations

#: Program name -> the module that registers it. Imported lazily by `register_programs` so a
#: program that cannot import on this machine (a missing optional dependency, a platform-only
#: module) does not take the whole application down with it.
PROGRAMS = {
    "autodesk": "continuum_mcp.programs.autodesk",
    "unified": "continuum_mcp.programs.unified",
}


def register_programs(mcp, *, options: dict | None = None) -> dict:
    """Register every program on one tool surface and return what each one added.

    A program that fails to register is reported as failed rather than silently skipped: a
    program that is not on the surface is a fact the caller has to see, not a detail.
    """
    import importlib

    options = options or {}
    added: dict[str, list] = {}
    for name, module_path in PROGRAMS.items():
        module = importlib.import_module(module_path)
        register = getattr(module, f"register_{name}_tools")
        added[name] = register(mcp, **(options.get(name) or {}))
    return added
