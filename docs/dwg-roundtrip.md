# The DWG round trip, as a CI step

> **UNUSED — superseded by ci/drawings/manifest.json. Do not update; do not import.**
>
> Written and measured against the 0.13.4 archive that `local_runtime/libredwg.py` pinned. The
> payload now pins 0.15.9622 in `ci/drawings/manifest.json` and step 28 of the build assembles it.
> The numbers below are the ones that were measured, not numbers for the pinned archive: measure
> them again against it before this step is used. Kept for the record, dated 28 December 2026.

`dxf2dwg` from the LibreDWG build this product already pins can write a DWG from the DXF
the exporter writes. That is 671,710 bytes on disk and no new download: the two programs
sit inside `libredwg-0.13.4-win64.zip`, which `local_runtime/libredwg.py` pins by size and
hash.

Nothing in the product may call it until this step passes. The step is:

```yaml
- name: DWG round trip (dxf2dwg must return the same drawing)
  if: runner.os == 'Windows'
  shell: pwsh
  run: ./ci/dwg-roundtrip.ps1
```

What it does, in order:

1. reads the LibreDWG pin from `engine/continuum_mcp/local_runtime/libredwg.py` - version,
   asset, byte size and sha256 - so the workflow cannot drift from the code it tests;
2. downloads that archive, checks the size, checks the hash, and refuses on either;
3. exports the sample project with the product's own exporter and takes `model.dxf`;
4. `dxf2dwg model.dxf model.dwg`, then reads the result twice: `dwgread -O JSON` (the
   file as LibreDWG sees it) and `dwg2dxf` -> the product's own DXF reader;
5. compares four numbers between the DXF it wrote and the drawing that came back:
   objects, object types, layers, and drawn area in mm2;
6. prints the DWG's `ACADVER`, because the person who receives the file needs to know
   which AutoCAD opens it.

It fails, with the differing number named, when any of the four disagrees, or when
`dwgread`'s entity count disagrees with the reader's. A failure means the writer stays out
of the product and the answer is "not ready", with the reason - never "works" with a
quiet caveat.

## What is expected on the sample project

The sample the repository ships exports to **92 objects across 20 layers**; that count is
already asserted in `programs/unified/tests/test_export_svg.py`, which pins the SVG sheet
to the DXF's own count. So the passing line should read:

```
source    : 92 objects, 20 layers, <area> mm2
returned  : 92 objects, 20 layers, <area> mm2
OK: objects, types, layers and drawn area agree through a full DWG round trip.
```

`<area>` is the hatch boundary the sample carries; the number is printed rather than
asserted in the workflow, because a hatch area that moves is exactly the kind of silent
loss this step exists to catch, and it should be read once before it is frozen.
