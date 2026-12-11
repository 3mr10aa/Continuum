"""Regenerates examples/sample_plan.dxf (two units, 200 mm walls, doors, windows, columns)."""
import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
from autodesk_mcp import dxf

W = lambda i, a, b: {"id": f"W{i}", "level": "L1", "start": a, "end": b, "thickness": 200.0, "height": 3000.0}
walls = [W(1, [0, 0], [12000, 0]), W(2, [12000, 0], [12000, 8000]), W(3, [12000, 8000], [0, 8000]),
         W(4, [0, 8000], [0, 0]), W(5, [6000, 200], [6000, 7800])]
model = {"schema": "canonical-bim/1", "units": "mm", "levels": [{"id": "L1", "name": "Ground", "elevation": 0}],
         "walls": walls,
         "openings": [{"id": "O1", "kind": "door", "host": "W1", "offset": 3000, "width": 900, "height": 2100, "sill": 0},
                      {"id": "O2", "kind": "door", "host": "W1", "offset": 9000, "width": 900, "height": 2100, "sill": 0},
                      {"id": "O3", "kind": "window", "host": "W3", "offset": 3000, "width": 1350, "height": 1200, "sill": 900},
                      {"id": "O4", "kind": "window", "host": "W3", "offset": 9000, "width": 1350, "height": 1200, "sill": 900}],
         "columns": [{"id": f"C{i+1}", "level": "L1", "center": c, "width": 300, "depth": 300, "height": 3000}
                     for i, c in enumerate([[400, 400], [11600, 400], [11600, 7600], [400, 7600]])]}
dxf.write_dxf(model, str(ROOT / "examples/sample_plan.dxf"))
(ROOT / "examples/sample_model.json").write_text(json.dumps(model, indent=2), encoding="utf-8")
print("ok")
