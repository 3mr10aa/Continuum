"""The budget is a share of what the machine has, and its failure says the three numbers."""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from continuum_mcp.reader import memory_budget  # noqa: E402


def test_the_budget_is_a_share_of_the_available_memory(monkeypatch):
    monkeypatch.setenv("CONTINUUM_MEMORY_FRACTION", "0.45")
    assert memory_budget.budget_mb(available=8000.0) == pytest.approx(3600.0)
    monkeypatch.setenv("CONTINUUM_MEMORY_FRACTION", "0.25")
    assert memory_budget.budget_mb(available=8000.0) == pytest.approx(2000.0)


def test_a_machine_with_an_unknown_amount_gets_no_invented_budget(monkeypatch):
    # A machine whose memory cannot be read: budget None, and no refusal on a budget nobody has.
    monkeypatch.setattr(memory_budget, "available_mb", lambda: None)
    assert memory_budget.budget_mb() is None
    assert memory_budget.check(1e9) is None


def test_the_failure_carries_the_three_numbers(monkeypatch):
    monkeypatch.setenv("CONTINUUM_MEMORY_FRACTION", "0.45")
    with pytest.raises(memory_budget.MemoryBudgetExceeded) as raised:
        memory_budget.check(5000.0, where="a drawing.dxf", available=8000.0)
    error = raised.value
    assert error.needed_mb == 5000.0
    assert error.available_mb == 8000.0
    assert error.budget_mb == pytest.approx(3600.0)
    text = str(error)
    assert "5,000 MB" in text and "8,000 MB" in text and "3,600 MB" in text
    assert "a drawing.dxf" in text


def test_this_machine_can_be_read():
    available = memory_budget.available_mb()
    if available is None:
        pytest.skip("/proc/meminfo is not readable here")
    assert available > 0
    budget = memory_budget.budget_mb()
    assert budget is not None and budget < available


def test_the_budget_can_be_put_on_the_process_and_a_read_past_it_fails_here():
    """A subprocess, because a limit set here would apply to the test runner itself."""
    import subprocess
    import sys

    code = (
        "import sys; sys.path.insert(0, %r)\n"
        "from continuum_mcp.reader import memory_budget\n"
        "info = memory_budget.apply_to_this_process(budget=200)\n"
        "print('applied', info['applied'], round(info['limit_mb']))\n"
        "try:\n"
        "    blocks = []\n"
        "    for _ in range(10 ** 6):\n"
        "        blocks.append(bytearray(1024 * 1024))\n"
        "except MemoryError:\n"
        "    print('MemoryError inside the process, not an oom kill')\n"
    ) % str(Path(__file__).resolve().parents[3])
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert "applied True 200" in done.stdout, done.stdout + done.stderr
    assert "MemoryError inside the process" in done.stdout, done.stdout + done.stderr


def test_the_enforcement_is_on_by_default_and_can_be_switched_off(monkeypatch):
    """Off by default would leave a machine nobody measured with no guard at all."""
    monkeypatch.delenv("CONTINUUM_MEMORY_ENFORCE", raising=False)
    monkeypatch.setattr(memory_budget, "available_mb", lambda: 8000.0)
    report = memory_budget.enforce_or_report("a drawing.dxf")
    assert report["applied"] is True
    assert report["summary"] == "budget: 3,600 MB of 8,000 MB available (0.45)"
    monkeypatch.setenv("CONTINUUM_MEMORY_ENFORCE", "0")
    off = memory_budget.enforce_or_report("a drawing.dxf")
    assert off["applied"] is False
    assert "not enforced" in off["reason"]
    assert off["summary"] == "budget: 3,600 MB of 8,000 MB available (0.45)"


def test_a_read_past_an_enforced_budget_fails_with_the_numbers(monkeypatch, tmp_path):
    """Two halves, because each alone is a half-truth.

    The limit really is put on the process (tested in a subprocess above: an allocation past it
    raises MemoryError inside the process, not an oom kill). This asserts the other half: when the
    read raises MemoryError, what comes out of open_drawing is a named failure carrying the budget,
    the available memory and the file - never a bare MemoryError and never silence.
    """
    from continuum_mcp.reader import drawing as drawing_module
    from continuum_mcp.reader import memory_budget as budget_module

    sample = tmp_path / "tiny.dxf"
    sample.write_text("0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n")
    monkeypatch.setenv("CONTINUUM_MEMORY_ENFORCE", "1")
    monkeypatch.setenv("CONTINUUM_MEMORY_FRACTION", "0.5")
    monkeypatch.setattr(budget_module, "available_mb", lambda: 4000.0)

    def out_of_memory(path):
        raise MemoryError("allocator said no")

    monkeypatch.setattr(drawing_module, "_from_dxf", out_of_memory)
    with pytest.raises(budget_module.MemoryBudgetExceeded) as raised:
        drawing_module.open_drawing(sample)
    text = str(raised.value)
    assert "2,000 MB" in text          # the budget: half of the 4,000 MB this machine is told it has
    assert "4,000 MB" in text          # what was available
    assert str(sample) in text         # and which file it was
