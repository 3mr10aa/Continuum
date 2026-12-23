# Two counts for one Revit file, reconciled by category

`Technical_school-current_m.rvt` (Revit 2024) gives two different numbers depending on
who is counting, and both are right:

* **the Revit add-in** (`native/revit/Reader.cs`) counts
  `FilteredElementCollector(doc).WhereElementIsNotElementType()` - every non-type element
  in the document. It reports 13,358 in total, split into buckets: **building 7,314**,
  definition 5,800, opening 128, room 116.
* **this reader** counts building elements only: one record per Revit ElementId that
  appears as an IFC product in the export. On the same file it reads **5,819**.

The difference, 7,314 - 5,819 = **1,495**, is not a loss. It closes exactly:

    7,314  the add-in's building bucket, 45 categories from its own building_types
  = 5,657  in 25 categories whose elements the IFC export writes as products
  + 1,657  in 20 categories that have no IFC product at all
  -   162  elements this reader counts that the add-in keeps outside its building
           bucket (rooms written as IfcSpace; the add-in's own `rooms` counter is 91)
  = 5,819  what this reader read

## The 20 categories that have no IFC product: 1,657 elements

| Revit category | add-in | this reader | why it is not an IFC product |
| --- | ---: | ---: | --- |
| <Sketch> | 676 | 0 | sketch geometry that defines an element, not an element of the building |
| Curtain Wall Grids | 363 | 0 | a layout grid on a curtain wall, not a solid |
| <Stair/Ramp Sketch: Riser> | 130 | 0 | a sketch line that defines the stair |
| <Area Boundary> | 127 | 0 | a boundary line that defines an area |
| Legend Components | 111 | 0 | a symbol drawn on a legend view |
| Sun Path | 83 | 0 | a sun study, drawn in a view |
| <Stair/Ramp Sketch: Boundary> | 36 | 0 | a sketch line that defines the stair |
| Lines | 35 | 0 | a model line |
| Curtain Roof Grids | 30 | 0 | a layout grid on a curtain roof |
| Detail Items | 22 | 0 | 2D detail content |
| <Stair/Ramp Sketch: Landing Center> | 11 | 0 | a sketch line that defines the stair |
| <Stair/Ramp Sketch: Run> | 10 | 0 | a sketch line that defines the stair |
| Cameras | 7 | 0 | a view camera |
| <Room Separation> | 6 | 0 | a line that separates rooms, not a wall |
| Mass Floor | 4 | 0 | a floor derived from a mass, not a built element |
| Primary Contours | 2 | 0 | a surface contour line |
| Internal Origin | 1 | 0 | a datum point |
| Property Lines | 1 | 0 | a site boundary line |
| Raster Images | 1 | 0 | an image placed in the model |
| Roofing Detail.dwg | 1 | 0 | an imported drawing |

## The 25 categories that do become products: 5,657 elements, grouped by this reader's category

| this reader's category | elements | Revit categories behind it |
| --- | ---: | --- |
| beam | 3,371 | Curtain Wall Mullions 3,276 · Structural Framing 38 · Balusters 48 · Wall Sweeps 8 · Beam Systems 1 |
| slab | 1,628 | Curtain Panels 1,541 · Ceilings 65 · Floors 16 · Roofs 6 |
| wall | 180 | Walls |
| column | 176 | Structural Columns |
| other | 114 | Generic Models 42 · Planting 30 · Parking 27 · Reveals 8 · Entourage 3 · Slab Edges 2 · Mass 2 |
| furniture | 104 | Furniture |
| light | 41 | Lighting Fixtures |
| railing | 22 | Railings |
| pipe | 12 | Pipe Segments |
| stair | 5 | Stairs |
| site | 3 | Topography |
| foundation | 1 | Pads |
| **total** | **5,657** | |

## What the 162 is, and what is still open

This reader produced 5,819 against 5,657 in the mapped categories - 162 more, not fewer.
Those are elements the add-in keeps outside its building bucket and the IFC still writes:
rooms as `IfcSpace` (the add-in's own counter says 91) and a remainder that needs the
school file's own manifest to itemise. That is the one number here stated as a bound
rather than a list, and it is bounded by the add-in's own counters.

## How to reproduce

    cd engine
    python3 tools/measure-rvt.py <folder-with-the-file> --out /tmp/m
    python3 tools/reconcile-rvt-counts.py --manifest /tmp/m/Technicalschoolcurrentm.manifest.json \
                                            --addin <the add-in's json>

The add-in's record already carries `by_builtin_category`, `building_types` and `by_bucket`,
which is everything this reconciliation needs. No file has to be opened in Revit twice.
