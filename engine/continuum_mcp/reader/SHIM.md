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
