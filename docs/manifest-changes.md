# The manifest gap, written down before it was closed

Regenerated at `62954a34` (working tree) with `python3 native/tools/make-manifest.py --manifest`,
from 1575 entries to **1615**.

The list below was computed against `MANIFEST.json` at `895730dd` **before** the
regeneration, so it is the record of what changed and not a restatement of the new file.
After the regeneration the manifest and the tree agree: nothing new, nothing re-hashed.

## What the regeneration carried in

| | count |
| --- | --- |
| paths added to the manifest | 43 |
| entries re-hashed (bytes or length changed) | 44 |
| entries dropped because the path is gone from the tree | 3 |
| total entries after | 1615 |

## The three paths that are in the old manifest and not in the tree

Deleted at some point before this regeneration, and the manifest was the last place that
still named them. Nothing in this work removed them; they are listed so the deletion is
seen rather than absorbed.

- `engine/continuum_mcp/reader/tests/data/README.md`
- `engine/continuum_mcp/reader/tests/test_ledger_buckets_partition.py`
- `engine/continuum_mcp/reader/tests/test_one_id_names_one_body.py`

## Added and re-hashed, file by file, with the commit that last touched each

| file | last commit |
| --- | --- |
| new `.gitignore` | 3dd9fed6 2026-12-25 Merge shell/layers-and-sheet (d9eff17) onto integrate/candidate |
| new `ci/drawings/suite-results.json` | 00237070 2026-12-24 الجدول على الشجرة المدموجة de5922c43: نفس أرقام البرييميتيف غير المقروء |
| new `civil3d-reader/SHA256SUMS.json` | 9a50b0f7 2026-12-09 Civil 3D entry point: LandXML export reader built to the 420-class ledger |
| new `civil3d-reader/SHA256SUMS.txt` | 9a50b0f7 2026-12-09 Civil 3D entry point: LandXML export reader built to the 420-class ledger |
| new `docs/measurements/transport-caps.md` | 6a79246a 2026-12-25 the transport caps are written down, so the next round measures them no more |
| new `engine/.gitignore` | f67253a8 2026-12-11 engine: the three package-data files the engine's own .gitignore kept out |
| new `engine/continuum_mcp/reader/handles.py` | 38636ab0 2026-12-25 handles: the one generator lives where both readers can reach it |
| new `engine/continuum_mcp/reader/tests/corpus.py` | a17db654 2026-12-25 tests read the declared corpus, not a path on the machine that wrote them |
| new `engine/continuum_mcp/reader/tests/test_coverage_split.py` | a979e672 2026-12-26 the reader's 0d36791 merged in: its hatch and opening work, my wall lengths and handles |
| new `engine/continuum_mcp/reader/tests/test_reader_commit.py` | a979e672 2026-12-26 the reader's 0d36791 merged in: its hatch and opening work, my wall lengths and handles |
| new `engine/continuum_mcp/reader/tests/test_wall_lengths_add_up.py` | d3f31a6e 2026-12-25 an unmeasured opening width is not a zero: the wall is named short of measure |
| new `engine/five_answers.txt` | 513e1d20 2026-12-25 local model: the context steps down to what this machine starts with, then the smallest tier |
| new `engine/tests/fixtures/solid_button_request.json` | 721e32d6 2026-12-25 agree on a drawing solid contract and show missing wall heights |
| new `engine/tests/test_draw_items_closure.py` | 7b324ad5 2026-12-25 report curved wall exclusions and preserve space provenance |
| new `engine/tests/test_provider_stream_stall.py` | 895730dd 2026-12-26 engine: the stream ceiling is the provider's, not the request's - 20s hosted, 180s local |
| new `engine/tests/test_solid_button_contract.py` | 721e32d6 2026-12-25 agree on a drawing solid contract and show missing wall heights |
| new `engine/tests/test_tool_call_from_text.py` | 0fc30daa 2026-12-25 chat: a reply that is only a tool's name is a call to it |
| new `engine/tools/ask_five.py` | 9a80ef88 2026-12-25 local model: wait for it to start, say it is starting, and write the address on every failure |
| new `maya-reader/SHA256SUMS.json` | b4106d94 2026-12-20 HANDOVER.md is not part of this tree: it is an internal document and is kept outside the public repository. |
| new `maya-reader/SHA256SUMS.txt` | b4106d94 2026-12-20 HANDOVER.md is not part of this tree: it is an internal document and is kept outside the public repository. |
| new `shell-slint/.cargo/config.toml` | 713f70d9 2026-12-26 the build finds fontconfig from the tree, not from a shell that was open once |
| new `shell-slint/scripts/no-invented-numbers.sh` | 1d4afdd1 2026-12-25 core page: a gate that refuses a geometric number written by hand in the drawing path |
| new `shell-slint/scripts/shot-slab.sh` | 3130c385 2026-12-25 the shot guards run on every Core frame, the record's counters close, and the wall's length is the length of its faces |
| new `shell-slint/src/core/page/aids.rs` | a072b135 2026-12-25 core page: the sheet's own shapes say paper, the page's own say page, and where the paper lands |
| new `shell-slint/src/core/page/annotate.rs` | a072b135 2026-12-25 core page: the sheet's own shapes say paper, the page's own say page, and where the paper lands |
| new `shell-slint/src/core/page/controller.rs` | aa13d386 2026-12-26 the page is the model: plan shapes, one axis, two rails, and the table on demand |
| new `shell-slint/src/core/page/history.rs` | 093b6f3c 2026-12-25 core page: the tab is always reachable, the gate chooses the page, and the patch compiles |
| new `shell-slint/src/core/page/layers.rs` | abff5421 2026-12-25 shell: unknown is not helper - only a named helper role waits behind the button |
| new `shell-slint/src/core/page/measure.rs` | a072b135 2026-12-25 core page: the sheet's own shapes say paper, the page's own say page, and where the paper lands |
| new `shell-slint/src/core/page/mod.rs` | 093b6f3c 2026-12-25 core page: the tab is always reachable, the gate chooses the page, and the patch compiles |
| new `shell-slint/src/core/page/overlay.rs` | a072b135 2026-12-25 core page: the sheet's own shapes say paper, the page's own say page, and where the paper lands |
| new `shell-slint/src/core/page/palette/exec.rs` | 3f470504 2026-12-25 core page: the page's own tests build and pass again after the merge, and the hand-written number test runs |
| new `shell-slint/src/core/page/palette/keys.rs` | 093b6f3c 2026-12-25 core page: the tab is always reachable, the gate chooses the page, and the patch compiles |
| new `shell-slint/src/core/page/palette/mod.rs` | 093b6f3c 2026-12-25 core page: the tab is always reachable, the gate chooses the page, and the patch compiles |
| new `shell-slint/src/core/page/pen.rs` | a072b135 2026-12-25 core page: the sheet's own shapes say paper, the page's own say page, and where the paper lands |
| new `shell-slint/src/core/page/record.rs` | f3d72ad0 2026-12-25 shell: the table's row shows the sizes, not the program's bookkeeping |
| new `shell-slint/src/core/page/sheet.rs` | 2f4907d2 2026-12-26 solid or edges reaches the plan, and the floor's outline is measured before it is drawn |
| new `shell-slint/src/core/page/snap.rs` | 3f470504 2026-12-25 core page: the page's own tests build and pass again after the merge, and the hand-written number test runs |
| new `shell-slint/src/core/page/state.rs` | 4799a3b5 2026-12-26 one row of controls, the drawing's own name, and the axes back on by default |
| new `shell-slint/src/core/page/view2d.rs` | aa13d386 2026-12-26 the page is the model: plan shapes, one axis, two rails, and the table on demand |
| new `shell-slint/src/core/page/view3d.rs` | f736b4b1 2026-12-25 the shell's own tests compile again, and the two that measured the old numbers move with them |
| new `shell-slint/tests/baseline-source/src/core/mod.rs` | 093b6f3c 2026-12-25 core page: the tab is always reachable, the gate chooses the page, and the patch compiles |
| new `shell-slint/tests/baseline-source/src/core/page/mod.rs` | 093b6f3c 2026-12-25 core page: the tab is always reachable, the gate chooses the page, and the patch compiles |
| new `shell-slint/tests/baseline-source/src/core/page/palette/exec.rs` | 093b6f3c 2026-12-25 core page: the tab is always reachable, the gate chooses the page, and the patch compiles |
| new `shell-slint/tests/baseline-source/src/core/page/palette/mod.rs` | 093b6f3c 2026-12-25 core page: the tab is always reachable, the gate chooses the page, and the patch compiles |
| new `shell-slint/tests/baseline-source/src/lib.rs` | 093b6f3c 2026-12-25 core page: the tab is always reachable, the gate chooses the page, and the patch compiles |
| new `shell-slint/tests/core_integration_source_check.py` | 093b6f3c 2026-12-25 core page: the tab is always reachable, the gate chooses the page, and the patch compiles |
| new `shell-slint/tools/pkgconfig/fontconfig.pc` | 713f70d9 2026-12-26 the build finds fontconfig from the tree, not from a shell that was open once |
| new `shell-slint/tools/pkgconfig/lib/libfontconfig.so` | 713f70d9 2026-12-26 the build finds fontconfig from the tree, not from a shell that was open once |
| new `shell/.gitignore` | 7a30481d 2026-12-12 shell: round ledger, logs page reads itself, engine state in settings, honest voice row, projects list from disk |
| changed `ci/install-engine-deps.sh` | ee854bca 2026-12-26 the engine's dependencies are installed from inside the engine, as the other job installs them |
| changed `engine/continuum_mcp/app_surface.py` | 77c928f7 2026-12-25 selfcheck: the chosen tier is the one named, not the first downloaded row |
| changed `engine/continuum_mcp/config.py` | 14d0ce9a 2026-12-25 local model: one context, from the manifest - the settings default no longer overrides it |
| changed `engine/continuum_mcp/core_geometry.py` | 7b324ad5 2026-12-25 report curved wall exclusions and preserve space provenance |
| changed `engine/continuum_mcp/drawing/legacy/defect_support.py` | cf079aaf 2026-12-25 make legacy drawing inspect launch and write declarations match its routes |
| changed `engine/continuum_mcp/drawing/legacy/server.py` | cf079aaf 2026-12-25 make legacy drawing inspect launch and write declarations match its routes |
| changed `engine/continuum_mcp/drawing/legacy/test_declared_writes.py` | cf079aaf 2026-12-25 make legacy drawing inspect launch and write declarations match its routes |
| changed `engine/continuum_mcp/drawing/legacy/test_plan_gate.py` | cf079aaf 2026-12-25 make legacy drawing inspect launch and write declarations match its routes |
| changed `engine/continuum_mcp/http_api.py` | 19ccdf66 2026-12-26 a turn that raises after its headers says so in the stream instead of going quiet |
| changed `engine/continuum_mcp/local_runtime/manifest.py` | b46f596b 2026-12-25 chat: cut the tool result to what the window leaves; the local 1.7B gets 8192 not 2048 |
| changed `engine/continuum_mcp/local_runtime/server.py` | 513e1d20 2026-12-25 local model: the context steps down to what this machine starts with, then the smallest tier |
| changed `engine/continuum_mcp/programs/autodesk/tools/dxf.py` | 3ac62ddc 2026-12-25 analyzer: every entity keeps the handle the file wrote, so the two readers can be compared by name |
| changed `engine/continuum_mcp/programs/autodesk/tools/model.py` | 9296c390 2026-12-25 a candidate may be shown and may not be built on |
| changed `engine/continuum_mcp/programs/unified/dxf_reader.py` | 38636ab0 2026-12-25 handles: the one generator lives where both readers can reach it |
| changed `engine/continuum_mcp/programs/unified/tests/test_all.py` | 263042b4 2026-12-25 handles: one generator for every composite name, and the missing block named |
| changed `engine/continuum_mcp/reader/drawing.py` | a979e672 2026-12-26 the reader's 0d36791 merged in: its hatch and opening work, my wall lengths and handles |
| changed `engine/continuum_mcp/reader/hatch.py` | a979e672 2026-12-26 the reader's 0d36791 merged in: its hatch and opening work, my wall lengths and handles |
| changed `engine/continuum_mcp/reader/identity.py` | 0ac79e65 2026-12-25 the coverage verdict splits into geometry and ink, and a sheet with two scales names both |
| changed `engine/continuum_mcp/reader/model.py` | 6722ccea 2026-12-26 the interior row says how many openings it is not counting |
| changed `engine/continuum_mcp/reader/plan.py` | a979e672 2026-12-26 the reader's 0d36791 merged in: its hatch and opening work, my wall lengths and handles |
| changed `engine/continuum_mcp/reader/solid.py` | a979e672 2026-12-26 the reader's 0d36791 merged in: its hatch and opening work, my wall lengths and handles |
| changed `engine/continuum_mcp/reader/tests/conftest.py` | a979e672 2026-12-26 the reader's 0d36791 merged in: its hatch and opening work, my wall lengths and handles |
| changed `engine/continuum_mcp/reader/tests/test_converter_lookup.py` | a979e672 2026-12-26 the reader's 0d36791 merged in: its hatch and opening work, my wall lengths and handles |
| changed `engine/continuum_mcp/reader/tests/test_holdout.py` | a979e672 2026-12-26 the reader's 0d36791 merged in: its hatch and opening work, my wall lengths and handles |
| changed `engine/continuum_mcp/reader/tests/test_opening_station.py` | a979e672 2026-12-26 the reader's 0d36791 merged in: its hatch and opening work, my wall lengths and handles |
| changed `engine/continuum_mcp/reader/tests/test_reader.py` | a979e672 2026-12-26 the reader's 0d36791 merged in: its hatch and opening work, my wall lengths and handles |
| changed `engine/continuum_mcp/reader/tests/test_refusal_without_openings.py` | a979e672 2026-12-26 the reader's 0d36791 merged in: its hatch and opening work, my wall lengths and handles |
| changed `engine/continuum_mcp/reader/tests/test_sheets.py` | a979e672 2026-12-26 the reader's 0d36791 merged in: its hatch and opening work, my wall lengths and handles |
| changed `engine/continuum_mcp/reader/tests/test_thickness_band.py` | a979e672 2026-12-26 the reader's 0d36791 merged in: its hatch and opening work, my wall lengths and handles |
| changed `engine/continuum_mcp/reader/tests/test_wall_span.py` | a979e672 2026-12-26 the reader's 0d36791 merged in: its hatch and opening work, my wall lengths and handles |
| changed `engine/continuum_mcp/reader/tests/test_zero_is_named.py` | a979e672 2026-12-26 the reader's 0d36791 merged in: its hatch and opening work, my wall lengths and handles |
| changed `engine/continuum_mcp/security/model_call.py` | 895730dd 2026-12-26 engine: the stream ceiling is the provider's, not the request's - 20s hosted, 180s local |
| changed `engine/tests/test_app_surface.py` | 77c928f7 2026-12-25 selfcheck: the chosen tier is the one named, not the first downloaded row |
| changed `engine/tests/test_block_placement.py` | 3ac62ddc 2026-12-25 analyzer: every entity keeps the handle the file wrote, so the two readers can be compared by name |
| changed `engine/tests/test_callable_through_chat.py` | 895730dd 2026-12-26 engine: the stream ceiling is the provider's, not the request's - 20s hosted, 180s local |
| changed `engine/tests/test_local_dirs.py` | 513e1d20 2026-12-25 local model: the context steps down to what this machine starts with, then the smallest tier |
| changed `shell-slint/README.md` | 713f70d9 2026-12-26 the build finds fontconfig from the tree, not from a shell that was open once |
| changed `shell-slint/build.rs` | 1acd85b7 2026-12-25 the strip names the commit the binary was built from, not the last one the build script saw |
| changed `shell-slint/src/core/geom.rs` | 2f4907d2 2026-12-26 solid or edges reaches the plan, and the floor's outline is measured before it is drawn |
| changed `shell-slint/src/core/mod.rs` | aa13d386 2026-12-26 the page is the model: plan shapes, one axis, two rails, and the table on demand |
| changed `shell-slint/src/core/model_json.rs` | 6722ccea 2026-12-26 the interior row says how many openings it is not counting |
| changed `shell-slint/src/core/raster.rs` | 8af6f556 2026-12-26 the sheet is the anchor, and the tools are windows over it |
| changed `shell-slint/src/lib.rs` | 8af6f556 2026-12-26 the sheet is the anchor, and the tools are windows over it |
| changed `shell/src/geom.rs` | 197b1a7a 2026-12-26 the two geometry modules describe the same record again |
