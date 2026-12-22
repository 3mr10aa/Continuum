"""Optional COBie workbook extraction via the IfcOpenShell IfcFM tooling."""
from __future__ import annotations
from pathlib import Path


def export_cobie_workbook(ifc_path, output_path, *, preset="cobie24"):
    """Extract COBie 2.4/3 FM worksheets from an IFC model using IfcFM."""
    source=Path(ifc_path); target=Path(output_path)
    if not source.is_file(): raise FileNotFoundError(source)
    if preset not in {"cobie24","cobie3"}:
        raise ValueError("COBie preset must be 'cobie24' or 'cobie3'")
    try:
        import ifcopenshell
        import ifcfm
    except ImportError as exc:
        raise RuntimeError("COBie export requires optional dependencies 'ifcopenshell' and 'ifcfm'") from exc
    target.parent.mkdir(parents=True,exist_ok=True)
    model=ifcopenshell.open(str(source))
    parser=ifcfm.Parser(preset=preset)
    parser.parse(model)
    writer=ifcfm.Writer(parser)
    writer.write_xlsx(str(target))
    if not target.is_file() or target.stat().st_size==0:
        raise RuntimeError("IfcFM did not create a non-empty COBie workbook")
    return {"path":str(target),"preset":preset,"bytes":target.stat().st_size,
            "source_ifc":str(source),"semantic_completeness_validated":False}
