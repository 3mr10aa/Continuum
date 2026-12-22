from __future__ import annotations

from pathlib import Path
from typing import Any
import ezdxf
from ezdxf import units


def export_element_outlines(project: dict[str, Any], path: str | Path) -> Path:
    """Export explicit project footprints/axes as millimetre DXF; not a full BIM/DWG exporter."""
    doc = ezdxf.new("R2013")
    doc.units = units.MM
    msp = doc.modelspace()
    for element in project.get("elements", []):
        typ = element.get("type", "unknown").upper()
        layer = typ[:30]
        if layer not in doc.layers:
            doc.layers.new(layer)
        if typ == "WALL" and "axis" in element:
            msp.add_line(element["axis"][0], element["axis"][1], dxfattribs={"layer": layer})
        elif typ in {"FLOOR", "STAGE"} and "polygon" in element:
            pts = element["polygon"]
            msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer})
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(path)
    return path
