# The .rvt read, and where its memory goes

Measured on `rmebasic2026.rvt` (Revit 2026, 31 MB file, 157,835,336-byte IFC export),
24 December 2026, peak RSS per stage. The machine this ran on: **MemTotal 2,040,788 kB
(1.95 GB), 1 CPU** - which is why a read that peaks at 1,436 MB is killed on some runs and
not others: it is 74% of the whole machine in one process, and anything else that allocates
decides the outcome. That is the diagnosis behind `signal 9`, and it is a fact about this
container, not about the file.

    python start                     9 MB
    import rvt                      11 MB
    open the file                   43 MB
    decode + diagnostics           468 MB
    + schedule_csv                 604 MB
    + write_ifc                    673 MB     the export string alone is 157 MB
    --- separate process ---
    my STEP parse, filtered      1,138 MB     103,913 of 355,101 entities kept
    my STEP parse, unfiltered    1,316 MB

The reader's own work floors at ~673 MB, which fits a 4 GB machine. The parse adds over a
gigabyte on top of it, and that is the defect: 3,228,467 coordinate tuples - 18,298 loose
`IfcCartesianPoint`s and ~3,210,169 inside 5,615 `IfcCartesianPointList3D/2D`s - each held
as a Python list of floats at roughly 120 bytes a point.

## The bounded parse

Nothing about the STEP text has to be in memory at once. What is written beside it:

| part | contents | size on this file |
| --- | --- | --- |
| entity index | per kept entity: id (u32), type code (u8), offset in the STEP file (u64), length (u32) | 1.6 MB |
| product table | per building element: ElementId (u32) -> representation item ids + placement id, ~7,000 rows | ~0.2 MB |
| point table | every coordinate as 3 x float32 in file order; each point list becomes (offset, count) | 36.9 MB |
| the STEP text | the export, already written, never held as a string again | 157.8 MB |

The index points into the text that is already on disk; the point table is the only derived
data, at 12 bytes a point instead of ~120. Total derived disk: ~39 MB.

The read then takes one element at a time: seek its representation items through the index,
read the coordinates it names out of the mmapped point table, build that element's mesh,
keep the footprint and the bounding box, discard the mesh. What stays in memory for the
whole run is the index plus the element records - the records are what the manifest already
counts.

## The target, and how it is proved

Peak RSS for the whole read of `rmebasic2026.rvt` at **800 MB or less** (673 MB of that is
`rvt`'s own decode, which the index cannot touch), measured with the same per-stage probe
that produced the table above. A result above 900 MB is not done.

What this cannot fix: `rvt`'s decode and schedule. If a file's own decode outgrows a
machine, the answer is a larger process or a different reader, and the manifest names the
stage that did not fit rather than reporting a number without a cause.

## What it will not change

The coverage numbers, the gate, the manifest and the model are untouched by this work: the
same elements come out, with the same geometry, from the same export. The only thing that
changes is how much of the file is in memory while that happens.
