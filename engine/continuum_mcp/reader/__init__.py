# SPDX-License-Identifier: GPL-3.0-or-later
"""One reader for every drawing the product accepts, and one model out of it.

The Core page and the MCP tools both come through here, so a drawing has one reading
and one set of numbers. What this package does, in order:

1. `drawing.open_drawing` turns a file of any supported type into primitives with their
   layer, or refuses with a code and a sentence that names what is missing.
2. `classify.classify` says what the drawing *is* before anything is drawn from it:
   an architectural plan, a slab/foundation plan, a section, a detail, or unknown with
   the evidence that made it unknown.
3. `plan.recognise` reads a plan into wall bodies, openings, columns, stairs, curved
   walls, plates and rooms - every number measured from the same primitives the page
   draws, and every primitive either read or named in the ledger.
4. `render.plan_svg` draws the plan the reader understood, with the counts printed on
   the frame, so the drawing can be checked against a reference by eye.
"""
# Nothing is imported here until it is asked for. `import continuum_mcp.reader` used to pull in
# drawing, classify, plan, render and model - 89 modules, 17 ms - for a caller that wanted one of
# them, and a package that loads its whole self to hand out a name is a package whose import cost
# is paid by every tool that touches it. The names are the same; they arrive on first use.
_LAZY = {
    "Drawing": ".drawing", "Refusal": ".drawing", "open_drawing": ".drawing",
    "SUPPORTED_SUFFIXES": ".drawing", "REFUSED_SUFFIXES": ".drawing",
    "classify": ".classify",
    "recognise": ".plan",
    "plan_svg": ".render",
    "build_model": ".model", "SCHEMA": ".model",
}

__all__ = list(_LAZY)


def __getattr__(name):
    """Load the module that owns `name` the first time it is asked for."""
    import importlib

    module = _LAZY.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(module, __name__), name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(__all__)
