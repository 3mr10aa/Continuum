# Civil 3D entry point: `readers/civil3d_landxml.py`

**Scope, before anything else.** LandXML is the format Civil 3D *exports*. It is
not Civil 3D's own API, and this reader does not open a Civil 3D drawing. The
native entry point (C#/.NET over `AeccDbMgd`, loaded by
`accoreconsole.exe /product C3D`) still needs the product installed. What is
proven here is that a Civil 3D export is read completely, element by element,
with every element either read or refused by name.

## Built to the 420-class ledger

`samples/civil3d/READER-LEDGER-10dd02da.csv` lists 420 `AeccDb*` classes: 14 are
read, 8 are refused by name, 2 are refused by name unverified, and 396 have no
LandXML element at all. The element-to-ledger-row mapping lives in
`ELEMENT_LEDGER` in the reader, and a test re-reads the CSV and fails if the two
ever disagree.

Every element instance in a file lands in exactly one bucket: **read**,
**refused by its LandXML element name**, or **container**. The three counts add
up to the element total. A refused element takes its whole subtree with it, and
the children are counted and named rather than skipped.

## Measured on three real exports

| File | Bytes | Elements | Read | Refused | Container | Read content |
|---|---|---|---|---|---|---|
| `GSG_features_profiles-9982655d.xml` | 625,220 | 10,570 | 10,057 | 496 | 17 | 2,588 cgpoints, 7 alignments, 1 profile, 1 surface (2,405 pts, 4,727 faces) |
| `GSG_features_corridors-b0fd192a.xml` | 1,908,919 | 34,892 | 31,189 | 3,691 | 12 | 1 alignment, 1 profile, 2 surfaces (10,578 pts, 20,565 faces) |
| `GSG_features_pipe_networks-f20ab1e5.xml` | 413,264 | 7,680 | 7,516 | 148 | 16 | 18 cgpoints, 7 alignments, 2 profiles, 1 network (5 pipes, 7 structures) |

Refusals, named as the ledger names them:

| Element | Instances (profiles / corridors / pipes) | Ledger rows |
|---|---|---|
| `CrossSect` | 117 / 68 / 1 | 14 `AeccDbSection`, 15 `AeccDbSampleLine`, 16 `AeccDbSectionCorridor`, 17 `AeccDbGraphCrossSection`, 20 `AeccDbSampleLineGroup`, 417 `AeccDbCorridor` |
| `Parcel` | 5 / - / 5 | 18 `AeccDbAlignmentParcelNode`, 19 `AeccDbParcelNode` |
| `Roadway` | - / 1 / - | no ledger row: outside the 420 |
| `PointFiles` | - / 1 / - | no ledger row: points at an external binary `.tin` |

Two findings kept in the record: the corridors export **does** contain a
`Roadway` (`name="Basic Road Corridor"`, line 4640), and its surface source data
points at `C:\Program Files\Autodesk Civil 3D 2005\...\Corridor surface.tin`, an
external binary no LandXML reader can open.

## What it cannot reach

Anything inside a refused subtree (cross sections, parcels, roadways, gradings);
external point files; and the Civil 3D drawing model itself, which needs the
product.

## Run

    python3 -m readers.civil3d_landxml samples/civil3d/GSG_features_profiles-9982655d.xml --json out.json
    python3 -m unittest discover -s tests -v        # 23 tests

Exit code 3 means the file was read but produced refusals; the count is in
`counts.unparsed` and the detail is in `unparsed`, each entry carrying the
element name, the ledger rows and every instance path.

## Proof standard

Element counts are recomputed three ways that share no code with the parser:

1. `expat` streams the file and counts start tags by name (a second XML parser);
2. a raw-text regex counts `<Tag` openings with no parser at all;
3. the figures the Civil line's fetching step reported are asserted as given
   (profiles: Alignments 1, Profile 1, Parcels 5, CgPoints 5, CrossSects 117;
   corridors: Surface 2, CrossSects 68; pipes: Pipe 5, Struct 7, Parcels 5,
   CrossSects 1).

No caps: every surface point and face is kept (20,565 faces in the corridors
file). No silent drop. No test number quoted that was not run.

## Fixtures

The three exports are the GSG feature files from the LandXML sample set
published for Autodesk Civil 3D 2007 on landxml.org, downloaded once and never
re-saved; their headers say `date="2006-03-11"`, `version="1.1"`. They are the
vendor's own sample exports, **not** files from Amr's machine.

## Layout

    readers/canonical.py           the one output shape (copy shared with maya-reader/)
    readers/civil3d_landxml.py     the LandXML reader
    readers/__init__.py            registry: a program without a reader raises
    tests/test_civil3d_landxml.py  23 tests
    samples/civil3d/               the three exports + the 420-class ledger
    evidence/                      the test log and one summary per file
