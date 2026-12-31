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
from .drawing import Drawing, Refusal, open_drawing, SUPPORTED_SUFFIXES, REFUSED_SUFFIXES
from .classify import classify
from .plan import recognise
from .render import plan_svg
from .model import build_model, SCHEMA

__all__ = ["Drawing", "Refusal", "open_drawing", "SUPPORTED_SUFFIXES", "REFUSED_SUFFIXES", "classify",
           "recognise", "plan_svg", "build_model", "SCHEMA"]
