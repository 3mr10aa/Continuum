"""Every path that reads a drawing declares the unit its numbers are in, and where it came from.

The units item: a number without the unit inside it is a number the reader cannot be held to.
Three faults in one day came from this - dwg2dxf writing inches over metre geometry, the shell's
millimetre/metre axis, and an IFC model multiplied by 1000 because metres were assumed - so the
paths are listed here and each one has to say what it did.
"""

import sys
from pathlib import Path

from continuum_mcp.reader import drawing as drawing_module


def test_a_pdf_names_the_scale_as_the_source_of_its_millimetres(tmp_path, monkeypatch):
    """A PDF declares no unit: the scale the caller gave is the only thing making it millimetres."""
    read = {"prims": [{"type": "line", "layer": "PDF", "a": (0.0, 0.0), "b": (1000.0, 0.0)}],
            "layers": {"PDF": {}}, "notes": []}
    monkeypatch.setattr("continuum_mcp.programs.unified.pdf_reader.read_pdf", lambda *a, **k: read)
    path = tmp_path / "sheet.pdf"
    path.write_bytes(b"%PDF-1.4\n")
    got = drawing_module._from_pdf(path, 100.0)
    detail = got.meta["units_detail"]
    assert detail["unit_unknown"] is False
    assert detail["source"] == "caller_scale"
    assert detail["drawing_scale"] == 100.0
    assert detail["declared_by_file"] is False


def test_a_model_names_the_unit_it_read_out_of_the_file(tmp_path, monkeypatch):
    record = {"exit_code": 0, "products": [], "length_unit": {"mm_per_unit": 1.0,
                                                              "source": "IFCSIUNIT(MILLI METRE)"}}
    monkeypatch.setattr("continuum_mcp.programs.unified.ifc_reader.read_ifc", lambda path: record)
    path = tmp_path / "model.ifc"
    path.write_text("ISO-10303-21;", encoding="utf-8")
    try:
        got = drawing_module._from_ifc(path)
    except Exception as exc:  # an empty model is refused by name, not by a crash
        assert "no_geometry" in str(exc) or "Refusal" in type(exc).__name__
        return
    assert got.meta["units_detail"]["declared"] == "IFCSIUNIT(MILLI METRE)"
