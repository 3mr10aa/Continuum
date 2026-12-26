"""The paper's own unit, and the extract's refusal: the two rows the units table left as "none".

Both were rules that existed and had never been run. A rule nobody can run is a rule nobody has
checked, so each one is exercised here on the smallest input that shows the difference:

- `$PLOTPAPERUNITS 0` means the sheet is drawn in inches, and the reading multiplies paper space by
  25.4; `$PLOTPAPERUNITS 1` means millimetres and multiplies by one. The assumption is declared in
  the payload (`plot_paper_unit_assumed`), not left inside a factor.
- An APS extract that carries no `$INSUNITS` is refused with the reason it was refused, not scaled
  by one and called millimetres.
"""

import pytest

from continuum_mcp.programs.autodesk.tools.pipelines import scale_or_refuse


def _paper_dxf(plot_paper_units: int) -> str:
    """One line in model space and one block on the sheet, with the paper unit stated."""
    return (
        "0\nSECTION\n2\nHEADER\n"
        "9\n$INSUNITS\n70\n4\n"
        f"9\n$PLOTPAPERUNITS\n70\n{plot_paper_units}\n"
        "0\nENDSEC\n"
        "0\nSECTION\n2\nTABLES\n0\nENDSEC\n"
        "0\nSECTION\n2\nBLOCKS\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n"
        "0\nLINE\n8\nA-WALL\n10\n0\n20\n0\n11\n5000\n21\n0\n"
        "0\nENDSEC\n0\nEOF\n")


@pytest.mark.parametrize("paper_units,expected", [(0, 25.4), (1, 1.0)])
def test_the_sheet_is_in_the_unit_the_file_states(tmp_path, paper_units, expected):
    from continuum_mcp.reader import open_drawing

    path = tmp_path / f"paper-{paper_units}.dxf"
    path.write_text(_paper_dxf(paper_units), encoding="utf-8")
    meta = open_drawing(str(path)).meta
    assert meta["plot_paper_units"] == paper_units
    assert meta["paper_scale_mm"] == expected
    # The inch is an assumption, and an assumption a reader can see is not one it has to trust.
    if paper_units == 0:
        assert meta["plot_paper_unit_assumed"] == 25.4
    else:
        assert meta["plot_paper_unit_assumed"] is None


def test_an_extract_with_no_unit_is_refused_not_scaled_by_one():
    with pytest.raises(RuntimeError) as refused:
        scale_or_refuse({"insunits": None, "entities": [{"pts": [[1.0, 2.0]]}]})
    assert "extraction refused" in str(refused.value)
    assert "millimetres are not assumed" in str(refused.value)


@pytest.mark.parametrize("insunits,expected", [(6, 1000.0), (4, 1.0), (1, 25.4)])
def test_a_declared_unit_is_scaled_by_the_table(insunits, expected):
    assert scale_or_refuse({"insunits": insunits}) == expected
