# Maya entry point: `readers/maya_ma.py`

Program 1 of 8. The first program in Universal Autodesk that is read in the
language that program is written in, end to end, with a test on a real file.

Maya's own languages are MEL and Python (mayapy, `maya.cmds`, OpenMaya). A
Maya ASCII scene (`.ma`) is a documented MEL subset: Autodesk names exactly
eleven commands as legal in it (`file`, `requires`, `createNode`, `setAttr`,
`addAttr`, `parent`, `connectAttr`, `disconnectAttr`, `select`,
`currentUnit`, `fileInfo`). This reader is Python, parses that MEL subset
directly, and needs no Maya, no licence and no GUI.

## Why Maya was the first program

Maya is the only one of the eight whose native scene format is itself a
documented programming language, so a reader in Maya's own language can be
built and proven here today. Every other program needs the product installed
before a single line of its reader can be tested, which makes the gap the same
size but the work much bigger.

## Contract

`read(path) -> canonical scene document` (`schema: instinct.scene/1`, see
`readers/canonical.py`). Same shape every other program reader must return:
nodes, attributes, connections, DAG, units, file references, counts, and an
`unparsed` list.

No caps: every node, attribute, connection and file reference in the file is
returned. A statement the parser does not understand is recorded with its line
number and its own text. It is never dropped, and it is never silently guessed.

## Run

    python3 -m readers samples/cube.ma                    # print the document
    python3 -m readers samples/cube.ma --json out.json    # write it, print a summary
    python3 -m unittest discover -s tests -v              # 18 tests

Exit code 3 means the scene was read but something in it was not understood;
the count is in `counts.unparsed` and the detail is in `unparsed`.

## What it reaches (measured on real scenes)

| File | Bytes | Nodes | Attributes | Dynamic attrs | Connections | Statements | Unparsed |
|---|---|---|---|---|---|---|---|
| `cube.ma` (Maya 2017) | 54,432 | 19 | 80 | 0 | 4 | 147 | 0 |
| `Table.ma` (Maya 2015) | 146,552 | 37 | 411 | 369 | 34 | 883 | 0 |
| `InstancerDrawTest.ma` (Maya 2016) | 11,794 | 31 | 128 | 7 | 38 | 263 | 0 |

The three scenes are real Autodesk scene files from Autodesk's own public
`maya-usd` repository, saved by Maya, not fixtures written for the test.

Geometry is read, not just names. On `cube.ma` the mesh node `pCubeShape1`
carries its 8 vertices as `.vt[0:7]` (24 floats, first six `-0.5 -0.5 0.5 0.5
-0.5 0.5`), 12 edges as `.ed[0:11]`, 6 faces as `.fc[0:5]` with the polyFaces
token stream, and 14 UVs as `.uvst[0].uvsp[0:13]`.

## What it cannot reach, and says so

* `.mb` (binary scene): refused with a reason. No vendor-published format;
  needs Maya or `mayapy`.
* Nodes that a `.ma` connects to but never writes out, because Maya creates
  them at startup. `cube.ma` connects to `:defaultRenderingList1` and
  `:initialShadingGroup`; both are reported in
  `data.dangling_connection_ends`, not hidden.
* Referenced scenes (`file -rfn`): recorded in `data.file_refs`, not read.
* Deformed/evaluated geometry: the file holds the input mesh, not the
  deformer result.

## Files

    readers/canonical.py      the one output shape every program reader returns
    readers/maya_ma.py        the MEL-subset tokenizer, parser and CLI
    readers/__init__.py       registry: a program without a reader raises
    readers/__main__.py       python3 -m readers <file>
    tests/test_maya_ma.py     18 tests, including an independent regex cross-check
    samples/*.ma              the three real Autodesk scenes
    evidence/                 test log, JSON documents, summaries
