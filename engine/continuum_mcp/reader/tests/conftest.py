# SPDX-License-Identifier: GPL-3.0-or-later
"""A skipped test is a green tick over a test that never ran.

The reader's tests that need a real drawing skip when the drawing is not on the machine, which
is right for a runner that has none - but it is how 38 kernel tests skipped while the suite read
clean. A full local run sets CONTINUUM_DRAWINGS_REQUIRED=1 and every skip is reported as a
failure, so a green run means every test ran.
"""
from __future__ import annotations

import os


def pytest_runtest_logreport(report):
    if not os.environ.get("CONTINUUM_DRAWINGS_REQUIRED"):
        return
    if report.skipped:
        report.outcome = "failed"
        report.longrepr = (
            f"{report.nodeid}: CONTINUUM_DRAWINGS_REQUIRED=1 and this test did not run "
            f"({getattr(report, 'wasxfail', '') or 'skipped'})"
        )
