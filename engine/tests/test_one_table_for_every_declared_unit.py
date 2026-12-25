"""One table for a declared unit, one function, and no default in either.

Three modules kept their own copy of the DXF unit table, and two of them answered an absent
$INSUNITS with a number: the Autodesk tool path read "no declaration" as 4, which is millimetres,
and one table listed 0 (unitless) as 1.0 mm. A number with three sources is three numbers, and a
default inside a table is a judgement nobody can find: a file that declares nothing has not
declared millimetres.
"""
import re
from pathlib import Path

from continuum_mcp import units
from continuum_mcp.programs.autodesk.tools import dxf as autodesk_dxf
from continuum_mcp.programs.autodesk.tools import server
from continuum_mcp.programs.unified import dxf_reader, ezdxf_worker

ROOT = Path(__file__).resolve().parents[1] / "continuum_mcp"


def test_the_tree_holds_one_table():
    found = []
    for path in ROOT.rglob("*.py"):
        text = path.read_text(encoding="utf-8", errors="replace")
        if re.search(r"^INSUNITS_TO_MM = \{", text, re.M):
            found.append(path.relative_to(ROOT).as_posix())
    assert found == ["units.py"], found


def test_a_file_that_declares_nothing_gets_no_number():
    assert units.mm_per_unit(None) is None
    assert units.mm_per_unit(0) is None
    assert units.mm_per_unit("") is None
    assert units.mm_per_unit(3) is None
    assert units.mm_per_unit(1) == 25.4
    assert units.mm_per_unit(4) == 1.0
    assert units.mm_per_unit(6) == 1000.0


def test_the_refusal_names_the_number_it_refused():
    refused = units.declared_or_refused(None)
    assert refused["declared"] is False and refused["mm_per_unit"] is None
    assert "millimetres are not assumed" in refused["reason"], refused
    stated = units.declared_or_refused(6)
    assert stated["declared"] is True and stated["mm_per_unit"] == 1000.0
    assert stated["name"] == "metres", stated


def test_every_path_reads_the_same_table():
    assert dxf_reader.INSUNITS_TO_MM is units.INSUNITS_TO_MM
    assert ezdxf_worker.INSUNITS_TO_MM is units.INSUNITS_TO_MM
    assert autodesk_dxf.INSUNITS_TO_MM is units.INSUNITS_TO_MM


def test_the_worker_still_says_when_it_assumed():
    assert ezdxf_worker._mm_scale(0, 1.0) == (1.0, True)
    assert ezdxf_worker._mm_scale(None, 25.4) == (25.4, True)
    assert ezdxf_worker._mm_scale(6, 1.0) == (1000.0, False)


def test_the_local_extract_refuses_a_drawing_that_declares_no_unit(monkeypatch):
    """The old line read an absent $INSUNITS as 4 - millimetres - and every length came back
    as a measurement nobody had declared."""
    monkeypatch.setattr(server._local, "call",
                        lambda path: {"insunits": None, "entities": [{"pts": [[1.0, 2.0]]}]})
    out = server.local_extract(include_entities=False)
    assert out["scale_to_mm"] is None, out
    assert out["refused"] == "no_declared_unit", out
    assert "millimetres are not assumed" in out["reason"], out


def test_the_local_extract_still_scales_a_declared_unit(monkeypatch):
    monkeypatch.setattr(server._local, "call",
                        lambda path: {"insunits": 6, "entities": [{"pts": [[1.0, 2.0]]}]})
    out = server.local_extract(include_entities=True)
    assert out["scale_to_mm"] == 1000.0, out
    assert out["entities"][0]["pts"] == [[1000.0, 2000.0]], out


def test_the_ifc_row_does_not_write_mm_by_hand():
    """IFC carries an IfcUnitAssignment and it is not always millimetres; a row that wrote "mm"
    by hand contradicted the reader that reads the same file."""
    text = (ROOT / "programs" / "unified" / "contract.py").read_text(encoding="utf-8")
    assert '"unit_declared": "mm"' not in text
    assert "IFC is millimetres by the schema" not in text
