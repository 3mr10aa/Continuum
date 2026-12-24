# Test drawings in the tree

Every file here is named here with what it is, where it came from and its licence, so no
drawing in this repository is anonymous. A file with no line here does not belong in the tree.

| file | bytes | sha256 | what it is | source | licence |
| --- | --- | --- | --- | --- | --- |
| `example-r13.dxf` | 1,393,351 | `17f6f1371bb17df4f9e6834462d43ca540fad51e9a5f4730a7b94ebb5a5cf514` | LibreDWG's `example_r13.dwg` converted with `dwg2dxf` 0.15.9622. It is a drawing of a table: parallel slats on layers `TAVOLO_2`/`TAVOLO_3`, no walls, no openings. The tests use it to prove that a lattice is refused by name (`walls_without_a_single_opening`, `walls_without_a_dimension_anywhere`) instead of being read as 603 walls. | LibreDWG `test/test-data/example_r13.dwg` at commit `af2831cc41de5ebc83aa2c20e42cde53a9697ccb`, converted locally | GPL-3.0-or-later, as LibreDWG and as this repository (`engine/pyproject.toml`) |
| `glued-cells.dxf` | | | | | |
| `museum-1-ascii.xz` | | | | | |
| `museum-walls-sample.dxf` | | | | | |
| `room-no-openings.dxf` | | | | | |

The other files in this folder were here before this note and are not yet described; filling
their rows is owed, and an empty row is a question, not a pass.
