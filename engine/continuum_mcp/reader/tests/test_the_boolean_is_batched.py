# SPDX-License-Identifier: GPL-3.0-or-later
"""A boolean that takes many tools takes them ten at a time.

The OCCT numbers behind this are in `continuum_mcp/reader/occt_batch.py`: 500 openings cut one at
a time took 60.5 s and the per-opening cost climbed from 14.5 ms to 296 ms (quadratic, because
each boolean re-processes the accumulated shape); the same 500 in batches of ten took 18.04 s;
one call of 50 did not finish in 110 s.

This test uses a kernel that records what it was asked for, so the rule is checked without OCCT
installed. `occt_batch_experiment.py` beside it is the same experiment on the real kernel, for a
machine that has it.
"""
from __future__ import annotations

import math

import pytest

from continuum_mcp.reader import occt_batch


class _RecordingKernel:
    """A boolean that records the size of every call and costs time like the measured one."""

    def __init__(self):
        self.calls = []

    def cut(self, shape, tools):
        self.calls.append(len(tools))
        # The measured shape of the cost: a boolean re-processes the accumulated body, so the
        # work of one call grows with the number of tools already cut into it.
        return (shape if isinstance(shape, (int, float)) else 0) + \
            sum(1 for _ in tools) * (1 + len(self.calls) * 0.05)


def test_fifty_openings_are_cut_in_five_calls_of_ten():
    kernel = _RecordingKernel()
    tools = [f"O{index:03d}" for index in range(50)]
    shape, report = occt_batch.apply_in_batches("wall", tools, kernel.cut)
    assert kernel.calls == [10, 10, 10, 10, 10]
    assert report["batches"] == 5
    assert report["batch_sizes"] == [10, 10, 10, 10, 10]
    assert report["method"] == "batched"
    assert shape != "wall"


def test_the_last_batch_is_the_remainder_and_never_a_full_one():
    kernel = _RecordingKernel()
    tools = list(range(23))
    _shape, report = occt_batch.apply_in_batches("wall", tools, kernel.cut)
    assert kernel.calls == [10, 10, 3]
    assert sum(report["batch_sizes"]) == 23


@pytest.mark.parametrize("size", [1, 2, 4, 26, 50])
def test_a_batch_outside_the_measured_band_is_refused(size):
    """One at a time is the quadratic path and fifty does not finish: both are refused by name."""
    with pytest.raises(ValueError) as caught:
        occt_batch.batch_sizes(100, size)
    message = str(caught.value)
    assert "60.5" in message and "110" in message


def test_the_batched_run_makes_a_tenth_of_the_kernel_calls():
    """What the wrapper buys is calls, not a simulated clock: 100 tools, 10 booleans.

    The growth of one boolean's cost with the body it is cutting is measured on the real kernel by
    `occt_batch_experiment.py`; a synthetic clock here would only measure the synthetic clock.
    """
    tools = list(range(100))
    one = _RecordingKernel()
    _s, one_report = occt_batch.apply_one_at_a_time("wall", tools, one.cut)
    many = _RecordingKernel()
    _s, many_report = occt_batch.apply_in_batches("wall", tools, many.cut)
    assert one_report["method"] == "one_at_a_time" and len(one.calls) == 100
    assert many_report["method"] == "batched" and len(many.calls) == 10
    assert many_report["measured"]["n500_sequential"]["seconds"] == 60.56, (
        "the report carries the measurement the rule is based on")
    assert many_report["measured"]["kernel"].startswith("OCP"), (
        "the measurement says which kernel it came from")
