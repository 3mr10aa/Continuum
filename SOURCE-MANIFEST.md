# Continuum — full source, 2026-12-22

Version: 0.8.0
Collected: 2026-12-22 19:55 EET
Branch: `full-source-2026-12-22` at `12db7f614`

This is source, for reading. It is **not a build**, not an installer and not a release:
nothing here is compiled, signed or installed.

## Branches in this archive

| branch | tip | what it carries |
|---|---|---|
| integrate/one-build | 0cbe1eb49 | the shell that ships (`shell-slint/`), the engine (`engine/`), the MCP server, the installer scripts, the CI workflows |
| feat/reader-2d-rebuild | bc2e69717 | the reader: sheet attribution, axes, levels, one units path |
| delivery/core-5da0ffc4 (the sidebar line) | 5da0ffc44 | the palette, the command line in both forms, the status strip, the two themes, the panels after the canvas, the zoom slider, the sheet strip, lib/bin split |

Merged in that order. Conflicts, and how each was settled:

- `BUILD.md` — both sides kept. Two sets of additions, neither replacing the other.
- `shell-slint/src/main.rs` — the sidebar line's version. This branch had moved the level strip
  and added the canvas clip in the same region, so its block had no place of its own.
- `shell-slint/src/core/raster.rs` — the sidebar line's number rules and its hidden-label
  counter. This branch's sheet-dimension number is kept and now goes into the page's own label
  list.
- `shell-slint/src/core/mod.rs` — the sidebar line's refusal rule (it names every key a file may
  state a sheet with) with the Arabic sentence kept, because every message the person reads is
  Arabic.
- `engine/continuum_mcp/reader/plan.py` — the reader's block for the sheet's axes, with the
  primitives counted from the sheet itself (see below).

## Commits that came in

Reader, newest first: `bc2e69717` (one source for levels, paper axes that are the same axis
twice) · `3cc6c1204` (axes, levels and sheet items: every number says what it is and what it is
not) · `a31a8ee72` · `cf91f4318` · `f0f27ec91` · `32126da69` · `673225593` · `ac68dd962` ·
`5efea2786`.

Sidebar, newest first: `5da0ffc44` · `ec2c9081d` · `aea56fe12` · `0889ae909` · `1d5959b50` ·
`bc68872cd` · `b43fa650a` · `2a2549a80` · `94892dc7f` · `0797d38f1` · `550b14bde` · `e83192b86`.

**Two of those are not verified visually: `ec2c9081` (the canvas takes the size of its own box)
and `5da0ffc4` (the number rules and the hidden-label count).** They compile and they are in
this archive for reading; nobody has photographed them running. Treat them as unproven.

## The axis numbers, and what each one counts

Measured on the same drawing the whole day was measured on (`26-3`), after the merge:

```
grid_lines_model              = 50
grid_axes_distinct_model      = 33
grid_axes_on_paper            = 200
grid_axes_on_paper_distinct   = 100
grid_axes_on_paper_duplicated = 100
```

- `grid_lines_model` — axis primitives in model space that carry a straight run. An axis drawn
  with its bubble tail on the same polyline is read as the line of its longest straight run.
- `grid_axes_distinct_model` — axes in the model counted once per (direction, offset). 50 lines
  make 33 axes because 13 offsets are drawn on both axis layers.
- `grid_axes_on_paper` — axis primitives on the printed sheet. The model is recognised from
  model space, so the sheet's grid is counted from the sheet's own primitives.
- `grid_axes_on_paper_distinct` — the distinct drawings those make once vertex-identical copies
  are folded together, the reader's own rule.
- `grid_axes_on_paper_duplicated` — the primitives minus the distinct drawings: the copies the
  sheet repeats across its layouts.

The other counts on the same drawing, for a reader who wants to check them: sheet items
A01 485 · B01 485 · C01 0 · D01 462 · AA4-F04_200 484 · (no sheet) 29 · dimensions 560 ·
rooms_total 3 (measured 0, derived 3) · level annotations 48 in the model and 48 marks on the
sheet (44 texts, four of them stating two elevations) · storeys 6 · storeys on the sheet 4.

## What is not in this archive, and why

| what | why |
|---|---|
| any Windows build, installer or release | this is source. The Windows build runs on GitHub Actions (`build-windows.yml`) on a real Windows runner; nothing is cross-compiled from Linux. |
| the two sidebar commits `ec2c9081`, `5da0ffc4` as verified work | they are in the tree, but nobody has photographed them running. Unproven, not missing. |
| the engine's 3D solid kernel build, the voice model | both are downloaded and hashed at build time, not kept in the tree. |
| build output, caches, `.git` | this is an export. |

## Compile status

`cargo check --features frames` on `shell-slint`: **green**, 13.7 s incremental on the machine
that assembled this archive. No test run was made on this exact merge; the last full test run
before it was 88/88 on `a574042a6`.
