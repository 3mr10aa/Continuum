"""Compatibility entry point: the Autodesk tool set, now a program inside the application.

`autodesk_mcp` used to be a standalone MCP server with its own tree. It is now
`continuum_mcp.programs.autodesk`, and this package exists so that anything that imports
`autodesk_mcp` - or runs `python -m autodesk_mcp` - keeps working against one copy of the
code. The submodules below are the *same module objects* the application uses, aliased into
this namespace; nothing is imported twice, so there is one tool table and one `mcp` instance,
not two that drift.

Dropped when nothing outside this tree imports `autodesk_mcp` any more.
"""
from __future__ import annotations

import importlib
import sys

_IMPLEMENTATION = "continuum_mcp.programs.autodesk.tools"
_SUBMODULES = ("adapters", "aps", "csi", "dxf", "lessons", "local", "model",
               "pipelines", "protocol", "server")

for _name in _SUBMODULES:
    _module = importlib.import_module(f"{_IMPLEMENTATION}.{_name}")
    sys.modules[f"{__name__}.{_name}"] = _module
    globals()[_name] = _module

__version__ = server.__version__
__all__ = list(_SUBMODULES)
