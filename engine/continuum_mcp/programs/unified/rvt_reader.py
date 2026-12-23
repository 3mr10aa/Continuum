# SPDX-License-Identifier: GPL-3.0-or-later
"""The .rvt read route: rvt-rs called as a program, one JSON record and one exit code.

The same boundary as `ifc_reader`: the native reader runs in its own process, so a
crash in it is a number this build can report, not an exception inside the app.

    read_rvt(path) -> the record          (exit_code 0 read, 3 read but partial)
    read_rvt(path) raises RvtReadError    (exit_code 2 refused, 4 not installed,
                                           5 failed, 6 timed out)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

EXIT_READ, EXIT_REFUSED, EXIT_PARTIAL, EXIT_MISSING, EXIT_FAILED, EXIT_TIMEOUT = 0, 2, 3, 4, 5, 6

#: A .rvt of a real project is minutes of work for Revit and seconds here, but a large
#: model on a weak machine is not instant, and the reader has its own work budget.
DEFAULT_TIMEOUT = 600


class RvtReadError(ValueError):
    """A read that did not happen. `exit_code` carries the boundary's number."""

    exit_code = EXIT_REFUSED


def read_rvt(path, phase=None, timeout: int = DEFAULT_TIMEOUT) -> dict:
    path = Path(path)
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "record.json"
        worker = Path(__file__).resolve().with_name("rvt_worker.py")
        env = {**os.environ,
               "PYTHONPATH": str(Path(__file__).resolve().parents[3]) + os.pathsep + os.environ.get("PYTHONPATH", "")}
        try:
            done = subprocess.run([sys.executable, "-m", "continuum_mcp.programs.unified.rvt_worker",
                                   "--file", str(path), "--out", str(out)]
                                  + (["--phase", str(phase)] if phase is not None else []),
                                  capture_output=True, text=True, timeout=timeout, env=env)
        except subprocess.TimeoutExpired as exc:
            raise RvtReadError(f"the .rvt reader did not finish in {timeout} s: {exc}") from exc
        if not out.exists():
            if done.returncode < 0:
                raise RvtReadError(
                    f"the .rvt reader was killed by the operating system (signal {-done.returncode}) "
                    f"before it wrote a record; on a {path.stat().st_size // (1024 * 1024)} MB file that "
                    f"is the process running out of memory, not the file being unreadable. "
                    f"{(done.stderr or '').strip()[:200]}")
            raise RvtReadError(f"the .rvt reader exited {done.returncode} and wrote no record: "
                               f"{(done.stderr or '').strip()[:300]}")
        record = json.loads(out.read_text(encoding="utf-8"))
    code = record.get("exit_code")
    if code in (EXIT_READ, EXIT_PARTIAL):
        return record
    error = RvtReadError(record.get("reason") or f"the .rvt reader exited {code}")
    error.exit_code = code or EXIT_FAILED
    raise error
