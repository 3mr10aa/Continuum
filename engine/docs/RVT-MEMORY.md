# The .rvt read, and where its memory goes

Measured on `rmebasic2026.rvt` (Revit 2026, 31 MB file, 157,835,336-byte IFC export),
24 December 2026. The machine this ran on: **MemTotal 2,040,788 kB (1.95 GB), 1 CPU** -
which is why a read that peaked at 1,436 MB was killed on some runs and not others: it was
74% of the whole machine in one process, and anything else that allocated decided the
outcome. That was the diagnosis behind `signal 9`, and it was a fact about this container,
not about the file.

## Where the memory went, before

Peak RSS per stage, one process, measured with a probe that reads the process's own peak
after each stage:

    python start                     9 MB
    import rvt                      11 MB
    open the file                   43 MB
    decode + diagnostics           468 MB
    + schedule_csv                 604 MB
    + write_ifc                    673 MB     the export string alone is 157 MB
    --- separate process ---
    my STEP parse, filtered      1,138 MB     103,913 of 355,101 entities kept
    my STEP parse, unfiltered    1,316 MB

`rvt`'s own decode and export floor at ~673 MB and cannot be reduced from here. The parse
added over a gigabyte on top: 3,228,467 coordinate tuples - 18,298 loose `IfcCartesianPoint`s
and ~3,210,169 inside 5,615 `IfcCartesianPointList3D/2D`s - each held as a Python list of
floats at roughly 120 bytes a point, all of them at once.

## The bounded parse, as built

`step_geometry.EntityIndex` streams the export once and keeps, per kept entity, a 14-byte
record (type code, byte offset, byte length) in one bytearray plus a sorted table of ids at
4 bytes each. On this file that is **103,913 entities and a 1.78 MB index**, against the
1.6 MB the design predicted. Nothing else is held: `Reader(bounded=True)` parses an entity
when geometry asks for it, and `reset_element_caches()` drops what one element's read left
behind before the next one starts. The placement cache is kept, because a placement is
small and every element on a level shares it.

The design also called for a 36.9 MB point table on disk. **It was not built, because the
measurement showed it is not needed**: a coordinate list belongs to exactly one element, so
parsing it when that element is read and dropping it with the mesh bounds it at one
element's coordinates. The index alone is the whole derived artefact.

Measured, same file, same probe, three consecutive runs:

    run   read   in ifc   geom   of ifc  of read   boxes   none   ifc s  total s  gate
    1     7167    6994    4999   73.2%   69.8%     1799     33    4.35   27.22  element-data-only
    2     7167    6994    4999   73.2%   69.8%     1799     33    4.04   27.28  element-data-only
    3     7167    6994    4999   73.2%   69.8%     1799     33    4.40   27.98  element-data-only

    run   export_peak   read_peak   rss at parse start   rss peak   parse increment
    1        662.2         662.2            363.3            387.4        24.1
    2        705.0         705.0            406.2            430.3        24.1
    3        702.7         702.7            403.9            428.0        24.1

Every count is identical across the three runs. The parse's own working set is 24.1 MB in
all three - it was 1,316 MB. The seconds move by under a second, and the export peak moves
by 43 MB between runs: that is `rvt`'s own decode, which this work does not touch and cannot
predict. The read that was killed at 1,436 MB now finishes at 662-705 MB.

## The cap, and why it is 400

`MEMORY_BOUND_MB = 400` in `rvt_worker.py`. It bounds **the geometry parse's own working
set above where the parse started**, checked every 64 elements, measured as resident memory
now rather than the process high-water mark - a high-water mark cannot show growth that
stays under the export's own peak, which is how a 600 MB parse could hide behind a 672 MB
export.

Why 400 and not another number: `rvt`'s decode and export are 673 MB and are not ours to
reduce, so 673 + 400 = 1,073 MB is the worst case this bounds. That leaves ~950 MB of the
2 GB container it was measured in, and ~2.9 GB of the 4 GB machine the app runs on. 800 MB
would put a read back at 1.47 GB, 75% of this container, which is exactly the state that
gets killed. 200 MB leaves too little room for one large element's coordinates beside the
index. The measured read uses 24.1 MB, so the cap is a guard with 16x headroom, not a
target; when it does fire, the read stops and says `memory_bound_reached` rather than being
killed without a word.

## `memory_bound_reached` is a state, not a percentage

When the cap fires the record comes back as `exit_code 3` with `state: memory_bound_reached`,
`elements: []`, and a reason naming the cap and the counts it stopped at. The gate treats it
as its own state: `rvt_model.assess` returns `memory_bound_reached` with no
`geometry_fraction`, and `core_geometry` raises `GeometryRefused("rvt_memory_bound_reached")`.
A share of the part that fit is a number about the machine, and a plan drawn from that part
would look right and be wrong.

The state was added with its own tests in the same commit, including the coverage tool
printing a bound row instead of crashing on it.

## What this cannot fix

`rvt`'s decode and schedule: 468 MB at diagnostics and 673 MB after the export, on this
file. If a file's own decode outgrows a machine, the answer is a larger process or a
different reader, and the manifest names the stage that did not fit rather than reporting a
number without a cause.

## What it did not change

The coverage numbers, the gate, the manifest and the model are untouched: all six other
files in the sample set come out identical on every count before and after this work, and
`rmebasic2026.rvt` now gets a real verdict (73.2% of its IFC, 1,799 bounding boxes) where
before it had none.
