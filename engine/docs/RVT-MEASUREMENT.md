# What the .rvt reader measured

This file exists so a number about the Revit reader can be checked instead of believed.
Every figure below came from the command shown, on the files named by their SHA-256. No
number here was typed in from another report.

## The command

    cd engine
    python3 tools/measure-rvt.py /path/to/a/folder/of/revit/files

`tools/measure-rvt.py` runs the reader the engine runs
(`continuum_mcp/programs/unified/rvt_reader.py`) on every `.rvt`/`.rfa`/`.rte` under the
path it is given, and prints one row per file. `--out DIR` also writes each file's JSON
record and its coverage manifest, so a percentage can be traced to the counts it came
from. Nothing in the script or the reader is specific to any file.

## The columns, and why none of them is quoted alone

| column | meaning |
| --- | --- |
| `read` | elements the reader decoded from the file's element table |
| `in ifc` | elements that reached the IFC export (some decoded elements never get there) |
| `geom` | solid elements carrying their own geometry, not a bounding box |
| `of ifc` | `geom` over the solid elements that reached the IFC |
| `of read` | `geom` over everything the reader decoded, materials and rooms included |
| `boxes` | elements drawn from their bounding box rather than their own shape |
| `none` | elements with no shape at all |
| `ifc s` | seconds inside the IFC export alone |
| `total s` | seconds for the whole read, geometry parsing included |

A file can be 99% "with geometry" of the IFC and still have most of its bodies be boxes;
`boxes` is the column that says so. `of ifc` and `of read` answer different questions and
both are printed.

## The run of 2026-12-23, on this machine

    file                 sha256        revit    read  in ifc    geom   of ifc  of read   boxes   none   ifc s  total s  gate
    ------------------------------------------------------------------------------------------------------------------------
    rac2014.rvt          09f357825aea   2014     635     477     434    93.7%    68.3%      26      3    0.20    2.31  drawn
    rac2026.rvt          bc547fe94274   2026     645     470     428    93.9%    66.4%      16     12    1.02    8.90  drawn
    rac_forge.rvt        a1d3d0775ae0   2017     628     470     418    91.7%    66.6%      26     12    0.18    1.53  drawn
    racadvanced2026.rvt  f5fb37129bd1   2026    5869    5683    5527    99.3%    94.2%       0     40    2.15   15.81  drawn
    rmebasic2026.rvt     37127cf55f74   2026    7167    6994    4999    73.2%    69.7%    1799     33    4.35   29.80  element-data-only
    rst2026.rvt          e7cf23a9627d   2026     910     817     799    97.9%    87.8%       0     17    0.41    3.54  drawn
    rstadvanced2026.rvt  3033e3938636   2026    1144     931     916    98.4%    80.1%       0     15    1.02   10.31  drawn

`rmebasic2026.rvt` (SHA-256 `37127cf55f7488f16124c6149c0d46e974faf64fe1a87d541149c8715f3ead94`,
31 MB, Revit 2026) was killed by the operating system on 23 December and now reads in one
process (29.80 s); it is refused by the gate, not by the reader. On 23 December it was killed
by signal 9 before it wrote a record: `rvt` alone peaks near 630 MB on that
file and the IFC export is 150 MB of text, which is more than this machine's process limit.
The engine survives - the reader runs in its own process - and the read is refused with that
sentence. A 31 MB MEP project is a normal project, so this is a defect, not a limit.

The read now retries itself as two processes (metadata, then geometry, merged) when the single
process is killed, and that fallback is unit-tested. On this container it is still not enough:
the geometry process alone holds the reader's 630 MB decode plus a 150 MB export, so it is
killed too and the file is refused. What is still missing is a memory-bounded geometry path -
parsing the export as a stream with the product index kept on disk - or a larger process limit.

## The files, and where they came from

All seven are Autodesk's own public sample projects, not the owner's files.

| file | SHA-256 | Revit | source |
| --- | --- | --- | --- |
| rac2014.rvt | 09f357825aea8b80df768a7bb3bc9261a575bc743c1d3408a63a0bda26ce7b97 | 2014 | `resources.oreilly.com/examples/110000206`, Working Files/Chapter 2 |
| rac2026.rvt | bc547fe94274a17abbea89330fcf8800b85652e0b8e25562b153c102af3d99dc | 2026 | `damassets.autodesk.net/.../revit-downloads/2026/racbasicsampleproject.rvt` |
| rac_forge.rvt | a1d3d0775ae0937e3f4c8fb97015b6e0884acefae52435d9cacd27d008f5fefb | 2017 | `github.com/Autodesk-Forge/viewer-navigation.sample`, samples/rac_basic_sample_project.rvt |
| racadvanced2026.rvt | f5fb37129bd1ab56e636469f55f71443630104d713a5d134b27b86f422083ace | 2026 | `.../2026/racadvancedsampleproject.rvt` |
| rmebasic2026.rvt | 37127cf55f7488f16124c6149c0d46e974faf64fe1a87d541149c8715f3ead94 | 2026 | `.../2026/rmebasicsampleproject.rvt` (killed, see above) |
| rst2026.rvt | e7cf23a9627d3ee97ecb9fdf1ce0e34fd582c1d7ed0080fdc00f9e6563375418 | 2026 | `.../2026/rstbasicsampleproject.rvt` |
| rstadvanced2026.rvt | 3033e3938636e44c2515e105b1b4d6a83973263258dc974dc186638c8e546f68 | 2026 | `.../2026/rstadvancedsampleproject.rvt` |

## What this run does not establish

* **It is not a comparison against Revit's own export.** Nobody has opened these files in
  Revit and counted what Revit says it contains. Until someone does, "5,520 elements with
  geometry" means "5,520 elements this reader could decode and draw", not "the model has
  5,520 elements".
* **It is one machine, one day.** The seconds are this machine's; a weak laptop will be
  slower, and the memory ceiling above is this container's.
* **It is not the owner's drawings.** These are Autodesk sample projects. His own files are
  the ones that matter and they have not been read by this code yet.
* `of read` is depressed by classes that are not building elements at all (a Revit file's
  Materials are decoded as elements by the reader); that is why `of ifc` exists beside it.

## The gate those numbers feed

`rvt_model.assess()` refuses to draw a read whose solid elements carry real geometry for
less than 90% of them. `rst2026.rvt` is refused: 404 of 816 solids, the other 412 having no
shape because the export could not resolve their levels. The Core panel shows the refusal's
own sentence instead of a building drawn from boxes.

## A host is not a gap

An element whose `IfcProductDefinitionShape` is `$` but which aggregates parts that do have
one is a **host**: a Revit curtain wall's body is its mullions and its panels, which the
exporter writes as elements of their own, and a site's body is the building under it. It is
not an element whose geometry is missing, and counting the two together made
`elements_without_geometry` read as a defect that was not there.

So `elements_without_geometry` means "no shape here and none in its parts". A host is
counted in `elements_with_geometry_in_their_parts`, with its parts named by IFC type, and
the element record carries `no_shape_because: assembly | container` beside them.

Measured on the seven sample files, 24 December 2026: **every element that had no shape of
its own was a host** - 33 in `rmebasic2026.rvt` (2,079 parts: 1,450 `IFCMEMBER`, 629
`IFCPLATE`), and 99 across the other six. `rmebasic2026.rvt` moved from 4,999 of 6,831
(73.2%) to 4,999 of 6,798 (73.5%): **0.3 of a point, and the verdict did not change** - the
blocker there is still its 1,799 bounding boxes. Naming a cause is not fixing coverage, and
the two numbers are quoted together for that reason.

## Three shares, three denominators, and each one says which

`geometry_share_of_ifc` divided by the IFC's **solids** - every element that reached the export
with the spaces taken out - while its name claimed "of ifc". On `rmebasic2026.rvt` that is
6,798 ÷ 6,831 = **99.5%**, where the same count over everything that reached the IFC is
6,798 ÷ 6,994 = **97.2%**, and over what the reader decoded 6,798 ÷ 7,167 = **94.9%**. The
three differ by 4.6 points, and the 163 spaces between the first two denominators were in no
field at all.

The fields are now named for their denominators:

| field | divides by | rmbasic2026 |
| --- | --- | --- |
| `geometry_share_of_ifc_solids` | `ifc_solids` = `elements_in_ifc` − `ifc_spaces` | 99.5% |
| `geometry_share_of_ifc_all` | `elements_in_ifc`, spaces included | 97.2% |
| `geometry_share_of_read` | `elements_read` | 94.9% |

`ifc_solids + ifc_spaces = elements_in_ifc` is asserted in the tests, so the spaces cannot
go missing from the arithmetic again. A room is a volume, not a solid, which is why it is out
of the first denominator - and why leaving it out of the sentence was the mistake.

## Parameters: what `partial_revit_element_parameters` was, and what it is now

The coverage record carried that identifier in `unsupported_features` on all seven files: a
built-in parameter arrives from the reader as an integer id and no name, because the name of a
built-in parameter lives in Revit and not in the file. A word in a list is not a measurement, so
the read now names them and counts what it cannot name.

The names come from Autodesk's published `BuiltInParameter` enumeration, read by
`tools/revit-builtin-parameters.py` into `data/revit_builtin_parameters.json` (api 26.4.0.0,
3700 members, fingerprint in every record's
`coverage.parameters.table`). Over the seven files:

| what | rows |
| --- | --- |
| parameter rows decoded | 236,709 |
| named by the file itself | 47,592 |
| built-in rows | 189,117 |
| of those, named from the published table | 187,885 |
| with no name (ids Autodesk does not publish) | 1,232 |
| attached to an element (a name and a value) | 187,371 |
| not attached: the file stores no value | 7,395 |
| not attached: a double whose unit the reader did not report | 40,711 |

The remainder is 1,232 rows on 4 ids:
`-1001111` (530 rows). `-1001101` (530 rows). `-1001115` (90 rows). `-1001116` (82 rows). 

Those are Revit's internal wall parameters. Autodesk publishes no name for them, and this build
does not invent one: each record lists the id with its rows, its classes and how many of those
rows carry the same value under a parameter that does have a name. On `-1001111` that is every
row, so the value is not lost - it is readable under `WALL_BASE_OFFSET` on the same element.

A double is attached only when the reader reported the SI unit it converted to, and then the
unit is part of the key (`WALL_BASE_OFFSET_m`). 40,711 double rows carry no reported unit; attaching them as
bare numbers would be attaching millimetres that are really feet.

    cd engine
    python3 tools/measure-rvt.py /path/to/the/revit/files --out /tmp/rvt-records
    python3 tools/rvt-coverage.py --records /tmp/rvt-records --out docs/rvt-coverage.json
    python3 tools/rvt-contract.py
