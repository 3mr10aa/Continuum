# How the Autodesk tools came inside the application

This folder is the Autodesk program of the application. It was `autodesk-mcp` 0.3.0 - a
standalone MCP server with its own tree, its own entry point and its own tool surface. It is
now a folder the application loads, on the application's one tool surface.

Base: `continuum-merged-2026-12-11-846637de.zip` (397,029 B, sha256
`76f5ec8a72e24745cbb185bddc5f0f3d46c7ca8eb6318a2fa98bd0b774198dab`, 243 tests passing from a
fresh extraction).
Program: `autodesk-mcp` 0.3.0 (93,378 B, sha256
`af628c5a799685d542fa289bd7287de5cb8c9b7d0d79c3575ccba6a2fb42d896`, 48 files, 55 tests).

## What the tree looks like now

```
continuum_mcp/
  programs/
    __init__.py          the program registry: one folder per program
    autodesk/
      __init__.py        the seam: register_autodesk_tools, the classification, this note's code
      gate.py            the questions, the dispatch, the collector, read/write classification
      surface.py         one typed wrapper per tool - generated from the program's own table
      build_surface.py   regenerates surface.py; --check fails when it is stale
      tools/             the program itself: 11 modules, CSI data, the LISP resource
      desktop_bridge/    the C# bridge for a live AutoCAD / Civil 3D
      revit_appbundle/   the Revit add-in bundle the cloud ACT step needs
      scripts/           csi_import.py, demo.py, make_sample.py, verify_bridge.py
      tests/             test_all.py and test_csi.py (55 tests)
      examples/          demo outputs, sample plan, sample model, bridge evidence
      docs/              CSI_REPORT.md, the standalone CI workflow, the old packaging metadata
      README.md          the program's own README (Arabic), unchanged except for tree paths
      RUNBOOK.md         the program's own runbook, unchanged except for tree paths
autodesk_mcp/            compatibility package at the tree root (see below)
```

## One surface, not two servers

`create_mcp_server()` registers the platform's 30 tools, then the drawing server's 20, then
this program's 40 - 90 names on one FastMCP instance, one question gate, one collector. A
client that connects sees one `tools/list`.

The program keeps its own `mcp` object and its own `handle()`; the application calls it
through `gate.dispatch()`, so the program's audit journal, its `ToolError` handling and its
lesson recorder stay intact. Nothing was reimplemented and nothing was bypassed.

The program's tools take **named arguments** (`csi_lookup(number="03 30 00")`), because the
MCP SDK derives the schema a client reads from the function signature and the program already
carries a precise schema per tool. The drawing server's tools take a single payload object
(`map.set({"layer": ...})`). Both are schema-driven on the wire; the difference is only in
how a Python caller writes the call.

## Which tools ask before they act

18 of the 40 ask. The list is taken from the program's own audit table
(`tools/server.py`: `mcp.audit_tools`, the 17 tools it writes to its own journal) plus
`md_translate`, which starts a translation job in the APS account and is not in that table.
The other 22 are reads. `tests/test_autodesk_program.py` fails if a tool is unclassified or
if the program's audit table stops being a subset of the asking set.

A write returns `{status: "needs_answers", ticket, questions}` on its first call and acts only
when called again with the ticket and the answers. The questions carry the values that will
run, so the person confirms the call instead of re-typing it.

## The compatibility shims, and why they exist

`autodesk_mcp/` at the tree root aliases the program's modules into the old name space - the
same module objects, not a second import. `python -m autodesk_mcp` still serves the 40 tools
over stdio from the same code. Both exist because something outside this tree may invoke that
name today. They can be dropped when nothing does.

## Changes made to the program's own files

Three, each recorded here rather than buried in a diff:

1. `tools/pipelines.py` line 52: `resources.files("autodesk_mcp")` -> `resources.files(__package__)`.
   The hardcoded package name pointed at the compatibility shim, which has no `resources/`.
2. `tools/aps.py` line 72: the fake token in `FakeTransport` was `"fake-token"`; it is now
   `"fake-token-for-tests-only"`, the value the application's security scan requires of any
   `access_token` literal in the tree. The value is a test double either way; no behaviour
   changed.
3. `README.md` and `RUNBOOK.md`: tree paths `autodesk_mcp/<file>` -> `tools/<file>`, and the
   program's own tests follow the same paths. Runtime paths (`~/.autodesk_mcp/...`) and the
   `python -m autodesk_mcp` entry point are unchanged, because both are still true.

## What is still not wired, stated plainly

- `desktop_bridge/` has never been built and never been run. The process-identity check is a
  Windows-only P/Invoke (`PluginClient.cs:115-116`), so it cannot be built here at all. Every
  `local_*` and `civil_*` tool is therefore reachable and untested against a live product.
- `revit_appbundle/` has never been packaged or uploaded to Design Automation.
- The APS tools (`oss_*`, `md_*`, `da_*`, `autocad_run_script`, `model_to_revit`,
  `pipeline_dwg_to_revit`) need live APS credentials and a real cloud run. Registered and
  unexercised.
- The CSI tree ships with 0 sections loaded: `csi_verify` answers `incomplete`, 38 of 38
  non-reserved divisions with no sections. That is the data, not the code; it waits for the
  official MasterFormat file.
- The program's own `scripts/` and `examples/` are carried, not wired into the application.

## Regenerating the surface

```
python -m continuum_mcp.programs.autodesk.build_surface          # rewrite surface.py
python -m continuum_mcp.programs.autodesk.build_surface --check  # exit 1 when stale
```

The surface is generated rather than built at run time because the application's security
tests read each offered tool's source (`inspect.getsource`) to prove that no tool writes the
approval record, the automation setting or a provider key. A function built from a string has
no source to read.
