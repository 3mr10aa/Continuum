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
