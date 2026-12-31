"""A file is refused for the memory it needs, not for a number written in the code.

The reader carried a 12 MB DXF ceiling and a 5.2 MB DWG one. They refused four of Amr's own
project drawings - مشروع فيلا على طراز قصر, مشروع قرية سياحية, Cores CAD, المساقط الافقية -
before the reader had opened them, and Amr's rule is that nothing in this code carries a ceiling.
What replaces a ceiling is an estimate with its basis, and a message that carries both numbers:
what the file is expected to need and what the machine says it has.
"""

import pytest


def test_a_file_that_fits_is_not_refused_for_its_size():
    from continuum_mcp.reader import limits

    # 200 MB of DXF on a machine with 8 GB: no ceiling, so no refusal.
    assert limits.memory_estimate("big.dxf", 200 * 1024 * 1024, available_mb=8000) is None


def test_a_file_that_does_not_fit_says_both_numbers():
    from continuum_mcp.reader import limits

    refusal = limits.memory_estimate("big.dxf", 60 * 1024 * 1024, available_mb=1000)
    assert refusal is not None
    needed, available, message = refusal
    assert needed > available
    assert "60.0 MB of DXF" in message
    assert f"{needed:.0f} MB" in message
    assert "available" in message
    assert "Nothing is wrong with the file" in message


def test_the_estimate_names_its_basis():
    from continuum_mcp.reader import limits

    assert limits.PEAK_MB_PER_DXF_MB > 0
    # The basis travels with the number: MB of peak memory per MB of DXF, measured on two files.
    assert limits.PEAK_MB_PER_DXF_MB == pytest.approx(24.0)
    assert 0 < limits.USABLE_FRACTION <= 1
