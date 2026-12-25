"""$MEASUREMENT says which system the drawing was drawn in, and who said so.

A DWG carries no $MEASUREMENT of its own and dwg2dxf writes one into the DXF it produces, so a
value that came from the converter is a record of the converter, not of the drawing. Judging a
drawing by a variable the converter wrote is judging the converter. The three cases are kept
apart by name: `dxf_header` is the drawing, `converter` is the converter, `absent` is neither -
and absent is `null` with a reason, because 0 and 1 are both judgements.
"""
from pathlib import Path

import pytest

from continuum_mcp.programs.unified import dxf_reader

FIXTURE = Path(__file__).parent / "fixtures" / "measurement_metric.dxf"
FIXTURE_CONVERTED = Path(__file__).parent / "fixtures" / "measurement_from_converter.dxf"
FIXTURE_MARK_CONFLICT = Path(__file__).parent / "fixtures" / "converter_mark_and_conflicting_units.dxf"
FIXTURE_NO_MARK_CONFLICT = Path(__file__).parent / "fixtures" / "no_mark_and_conflicting_units.dxf"


def test_a_native_dxf_states_its_own_system():
    read = dxf_reader.read_dxf(str(FIXTURE))
    assert read["measurement"] == 1
    assert read["measurement_source"] == "dxf_header", read["measurement_source"]
    # No $INSUNITS, and the file itself says metric: the fallback is millimetres.
    assert read["insunits"] == 0
    assert read["scale_mm"] == 1.0, read["scale_mm"]


def test_a_converter_written_value_is_not_the_drawings(monkeypatch, tmp_path):
    """The same bytes, read as if they had come out of the converter, do not decide the unit."""
    dwg = tmp_path / "pretend.dwg"
    dwg.write_bytes(FIXTURE.read_bytes())
    monkeypatch.setattr(dxf_reader, "_dwg_to_dxf", lambda path: FIXTURE.read_bytes())
    read = dxf_reader.read_dxf(str(dwg), unitless_mm=25.4)
    assert read["measurement"] == 1, read["measurement"]
    assert read["measurement_source"] == "converter", read["measurement_source"]
    # The converter's 1 did not make it millimetres: with nothing else to go on the file stays
    # unitless and takes the caller's unit, which is what "unknown" means here.
    assert read["scale_mm"] == 25.4, read["scale_mm"]


def test_a_file_that_says_nothing_is_null_with_a_reason():
    read = dxf_reader.read_dxf(str(Path(__file__).parent / "fixtures" / "coincident_faces.dxf"))
    assert read["measurement"] is None
    assert read["measurement_source"] == "absent", read["measurement_source"]


def test_a_dxf_written_by_the_converter_is_the_converters_whatever_it_is_called():
    """The suffix says what the file is; the header says who wrote what is in it.

    26-3-fb5024a9.dxf is dwg2dxf's own output with a .dxf name, and it was read as `dxf_header`:
    the reader asked the file's name which program wrote it. This file carries LibreDWG's 999
    comment, $MEASUREMENT 1 and no $INSUNITS, so the converter's 1 must not become millimetres.
    """
    read = dxf_reader.read_dxf(str(FIXTURE_CONVERTED), unitless_mm=25.4)
    assert read["measurement"] == 1, read["measurement"]
    assert read["measurement_source"] == "converter", read["measurement_source"]
    assert read["scale_mm"] == 25.4, read["scale_mm"]
    assert "LibreDWG" in (read.get("converter_mark") or ""), read.get("converter_mark")


def test_the_mark_decides_who_wrote_it_and_insunits_decides_the_scale():
    """Two files, the same contradictory header, one difference: who wrote it.

    $INSUNITS 1 (inch) beside $MEASUREMENT 1 (metric) is a header that argues with itself. The
    scale must be the declared inch in both files - a stated unit wins - and the only thing the
    converter's mark changes is whether the metric statement is the drawing's or the converter's.
    That is what the verifier can run without LibreDWG: the mark, not the conversion, is the
    evidence.
    """
    marked = dxf_reader.read_dxf(str(FIXTURE_MARK_CONFLICT))
    plain = dxf_reader.read_dxf(str(FIXTURE_NO_MARK_CONFLICT))
    assert marked["insunits"] == 1 and marked["measurement"] == 1
    assert marked["scale_mm"] == 25.4, marked["scale_mm"]
    assert plain["scale_mm"] == 25.4, plain["scale_mm"]
    assert marked["measurement_source"] == "converter", marked["measurement_source"]
    assert plain["measurement_source"] == "dxf_header", plain["measurement_source"]
