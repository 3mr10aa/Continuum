# SPDX-License-Identifier: GPL-3.0-or-later
"""The IFC read route: IfcOpenShell called as a program, one JSON record and one exit code."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

EXIT_READ, EXIT_REFUSED, EXIT_PARTIAL, EXIT_MISSING, EXIT_FAILED, EXIT_TIMEOUT = 0, 2, 3, 4, 5, 6


class IfcReadError(ValueError):
    exit_code = EXIT_REFUSED


def read_ifc(path) -> dict:
    path = Path(path)
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "record.json"
        try:
            worker = Path(__file__).resolve().with_name("ifc_worker.py")
            env = {**os.environ, "PYTHONPATH": str(worker.parent.parent) + os.pathsep +
                   os.environ.get("PYTHONPATH", "")}
            done = subprocess.run([sys.executable, str(worker), "--file", str(path), "--out", str(out)],
                                  capture_output=True, text=True, timeout=300, env=env)
        except subprocess.TimeoutExpired as exc:
            raise IfcReadError(f"the IFC reader did not finish in 300 s: {exc}") from exc
        if not out.exists():
            raise IfcReadError(f"the IFC reader exited {done.returncode} and wrote no record: "
                               f"{(done.stderr or '').strip()[:300]}")
        record = json.loads(out.read_text(encoding="utf-8"))
    if record.get("exit_code") != EXIT_READ:
        raise IfcReadError(record.get("reason") or f"the IFC reader exited {record.get('exit_code')}")
    return record
