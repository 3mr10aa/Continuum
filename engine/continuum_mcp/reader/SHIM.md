# What the thin shim has to carry

`programs/unified/dxf_reader.py` is the old reader. New fixes go in `reader/` only, and the old
module becomes a shim over this package. Four fixes were made in `dxf_reader.py` before that rule
was set, and they are real: the shim must carry them, or the callers that still go through it lose
them. They are recorded here so they do not get lost in the move.

| in `dxf_reader.py` | what it does | measured effect | who needs it |
| --- | --- | --- | --- |
| `_lines` | reads the DXF one line at a time instead of building `list(records)` for the whole file | -91.4 MB peak, +4 s on the large files | every caller that reads a big DXF; `programs/unified`, `programs/autodesk` |
| `_layouts` | drops the paper-space layout pass that called `list(records)` a second time | a 119 MB file that raised `MemoryError` now reads in 21.7 s | every caller with a large file; the layout pass alone was the ceiling, not the parse |
| `emit` | an entity guard that reports what it dropped instead of dropping it silently | no number changed; every report now names what it took | every consumer of the unified model that counted entities before |
| `generate_iter` | hands out line slices instead of materialising the shaded line list | -91.4 MB peak, +4 s, same output | `programs/unified` shading, and anything that iterates primitives |

These are the same cause in two places, not double fixes: the package applies the same three
memory behaviours, so the shim keeps the old callers working while the package owns the reading.

## The rule that is still missing: when is a block a wall and when is it a symbol

`_reference_check` decides that geometry arriving with a slash in its handle is "a block's own
drawing, not wall ink" by reading the shape of the handle string. A handle is an identifier, not a
property: that test is a guess that happens to work on this corpus and will break on a file that
numbers its blocks differently.

What it costs when it is wrong: ten drawings came back with walls and no coverage, because every
line on their wall layer was block-expanded and the subtraction removed the whole set. The
fallback in `_report_coverage` covers that case today (`ink_from_blocks`, `coverage_source:
blocks`), but the fallback answers "is there anything left to measure", not "is this a wall".

What would settle it, from the drawing rather than from a string: the block's own layer, whether
one block instance covers the drawing's extent, and how many distinct blocks sit on a wall layer.
Those are properties of the drawing. The handle's punctuation is not.

## The five caps in the parser, and which one costs geometry

`reader/drawing.py` calls `dxf.read_dxf(...)` from `programs/unified/dxf_reader.py`: the old module
is the parser, not a retired copy, so these caps are on the reader's own path and every number the
reader reports is measured on what is left after them.

| cap | value | line | what happens at the cap | does it cost geometry |
| --- | --- | --- | --- | --- |
| `MAX_BYTES` | 200 MB | 1266 | raises `Unreadable`, by name | no, it refuses loudly |
| `MAX_ENTITIES` | 600,000 (`READER_MAX_ENTITIES`) | 28, 591 | `guard.over` set, the read continues | no, it reports |
| `MAX_DEPTH` | 8 | 29, 883 | the insert is left unexpanded, counted in `expansion.inserts_not_expanded_at_the_depth_cap` with up to 20 handles | **yes, and this is the one** |
| `HATCH_LINES_PER_HATCH` | 1,500 | - | `lines_capped_at` on the hatch | lines only |
| `HATCH_LINE_BUDGET` | env, default none | - | `lines_not_generated` | lines only |

Measured on the 54 distinct local drawings: **0 files reach the depth cap**, 0 files cross the
entity guard, the largest file is 289,650 entities. So on this corpus `MAX_DEPTH` costs nothing -
which is a measurement about this corpus, not a reason to keep it: the cap is still the only one
that silently shortens a drawing, and a drawing whose blocks nest past 8 would be measured on what
survived. The 99 large files have not been measured for it yet.

## An attribute is emitted more than once, and 26-3's 80 level marks are the proof

Measured 31 December on `26-3-fb5024a9.dxf` (sha256 `db0053b3e6d0846a4dc224a1d3bd8a2f033585374054bbbb73006071c082dc01`),
by changing one rule at a time and reading `model["elevations"]`:

| the rule | level marks |
| --- | --- |
| as it ships (ATTRIB emitted by the insert **and** walked again; ATTDEF drawn) | **80** |
| ATTRIB emitted once (the second walk removed), ATTDEF still drawn | **64** |
| ATTRIB once, and the ATTDEF not drawn when its tag was filled | **40** |

So the 80 the suite pinned is not the drawing's count: one attribute value was emitted twice, and
the ATTDEF beside it is the template of the field rather than a value the drawing states.

**Decision (Main, 31 December): the count is 40.** The template is scaffolding and a filled field
is counted once. `test_reader.py` now asserts 40, with the three numbers and what produced each
written beside it, and the attribute is emitted once with the placement's own matrix.

## Two defects the plan names that this tip does not reproduce (measured 31 December)

- **`build_model` on a drawing with no walls.** Eight generated drawings with no wall in them -
  text only, twenty parallel lines, a hatch only, block references only, a single line, six arcs,
  four lines on a layer named `WEIRD`, and a rendered dimension - all return a model with
  `walls = 0`, the counts named, and `wall_height = None`. None raises. One of the eight (the
  dimension-only drawing) is refused as `no_entities`, which is a different defect: the file
  opened and carries a DIMENSION, and the reader says it carries nothing.
- **A mirrored INSERT with a 1,970 mm offset.** Six placements of a block whose geometry sits at
  (1000, 0)-(1000, 2000) - plain, mirrored in x, mirrored in x at 30 and 90 degrees, mirrored in
  y at 30 degrees, and both scales negative - match `P + R(theta) * S * q` to the millimetre. The
  offset the plan measured is not in the transform as this tip applies it; it needs the file.

## Correction, 31 December: what the 40 counts

`40` is `sum(row["marks"] for row in model["elevations"])` on 26-3, over 7 values, and it is
reproducible: build the model, sum the marks. It is **not** the attribute count, and reporting it
as "ATTRIB = 40" was wrong. On the same file:

  ATTRIB records read 228 · `blocks.attribs_drawn` 228 · text prims with `attrib_of` 228
  (96 of them empty) · ATTDEF records 108 · `attdefs_not_drawn` 120 · 25 distinct tags

`attribs_drawn` was 228 before the change and after it: that counter never counted the duplicate
emission. What changed is the text prims - the attribute value was emitted by the INSERT and
walked again, and the template was drawn beside it - so each level annotation arrived twice and
the level scan counted both. 80 as it shipped, 64 with the attribute emitted once, 40 with the
template not drawn, measured one rule at a time.

Two numbers are still unexplained and are written down rather than smoothed over:
`attdefs_not_drawn` (120) is larger than the ATTDEF records read (108), and 24 text prims with a
level pattern still carry `attdef: true` - so the template suppression fires in places where the
ATTDEF count does not account for it. Both are for the next pass.
