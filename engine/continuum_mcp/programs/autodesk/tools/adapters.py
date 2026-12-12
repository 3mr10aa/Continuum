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

# One map, one owner: this is a view of continuum_mcp.products, not a second table. The table that
# used to live here listed "local" for products with no local call path and called it planned in a
# docstring, which is the same defect in a different place: a flag that reads as a capability.
def _view() -> dict:
    from ....products import PRODUCTS as declared
    view = {}
    for key, product in declared.items():
        view[key] = {"engine_prefix": product.engine_prefix,
                     "channels": list(product.channels),
                     "inputs": ["." + one for one in product.formats],
                     "console": product.console,
                     "notes": product.cannot}
    return view


PRODUCTS = _view()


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
