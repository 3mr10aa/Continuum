"""Product adapters: one place that knows how each Autodesk product is reached.

Channels:
  cloud  - Automation API (headless engine in Autodesk cloud): AutoCAD, Revit, Inventor, 3ds Max, Fusion
  data   - Model Derivative / OSS (read any format APS can translate, incl. Civil 3D DWG, NWD, IFC)
  local  - desktop add-in bridge (planned): needed for Civil 3D, Navisworks, Robot, Plant 3D,
           which have no Automation engine. Declared honestly so agents don't assume otherwise.
"""
from __future__ import annotations

import re

# Known engine id per release; anything else is resolved from the live engine list.
AUTOCAD_YEAR_TO_ENGINE = {2024: "24_3", 2025: "25_0", 2026: "25_1"}

PRODUCTS = {
    "autocad":  {"engine_prefix": "Autodesk.AutoCAD", "channels": ["cloud", "data"],
                 "inputs": [".dwg", ".dxf"], "console": "accoreconsole.exe",
                 "notes": "Scripts (.scr/AutoLISP) run without an appbundle; .NET via appbundle."},
    "revit":    {"engine_prefix": "Autodesk.Revit", "channels": ["cloud", "data"],
                 "inputs": [".rvt", ".rfa", ".rte", ".json"], "console": "revitcoreconsole.exe",
                 "notes": "Requires a DB-only appbundle (no UI, no ActiveView)."},
    "inventor": {"engine_prefix": "Autodesk.Inventor", "channels": ["cloud", "data"],
                 "inputs": [".ipt", ".iam", ".idw"], "console": "InventorCoreConsole.exe",
                 "notes": "One appbundle per activity."},
    "3dsmax":   {"engine_prefix": "Autodesk.3dsMax", "channels": ["cloud", "data"],
                 "inputs": [".max"], "console": "3dsmaxbatch.exe", "notes": "MAXScript/Python."},
    "fusion":   {"engine_prefix": "Autodesk.Fusion", "channels": ["cloud", "data"],
                 "inputs": [], "console": None, "notes": "TypeScript scripts; needs 3LO token."},
    "civil3d":  {"engine_prefix": None, "channels": ["data", "local"], "inputs": [".dwg"],
                 "notes": "No Automation engine. Geometry readable via AutoCAD engine/Model Derivative; "
                          "corridors/alignments need the local add-in bridge."},
    "navisworks": {"engine_prefix": None, "channels": ["data", "local"], "inputs": [".nwd", ".nwc"],
                   "notes": "Read via Model Derivative; clash detective needs local bridge."},
    "robot":    {"engine_prefix": None, "channels": ["local"], "inputs": [".rtd"],
                 "notes": "Structural analysis via Robot API on desktop only."},
}


def resolve_engine(product: str, year: int | None, available: list[str]) -> str:
    p = PRODUCTS.get(product.lower())
    if not p or not p["engine_prefix"]:
        raise ValueError(f"{product} has no Automation engine; channels={p and p['channels']}")
    prefix = p["engine_prefix"] + "+"
    cands = [e for e in available if e.startswith(prefix)]
    if not cands:
        raise ValueError(f"No engines for {product} in live list")
    if year:
        if product.lower() == "autocad" and year in AUTOCAD_YEAR_TO_ENGINE:
            want = prefix + AUTOCAD_YEAR_TO_ENGINE[year]
            if want in cands:
                return want
        for e in cands:
            if str(year) in e:
                return e
        raise ValueError(f"No {product} {year} engine; available: {cands}")
    return max(cands, key=lambda e: [int(x) for x in re.findall(r"\d+", e)] or [0])
