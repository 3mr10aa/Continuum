# SPDX-License-Identifier: GPL-3.0-or-later
"""Importing the package hands out names; it does not read a drawing first.

`import continuum_mcp.reader` used to import drawing, classify, plan, render and model - 89
modules and 17 ms - so a tool that wanted one function paid for the whole reader on every start.
The names are the same and they arrive on first use; this test keeps it that way, because the
regression is invisible: the import still works, it is just the whole package again.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def _import_report():
    # The child runs in the tests directory, so the package has to be put on its path: without
    # that the child fails on the import and the test reads as a broken package rather than a
    # broken path.
    root = str(Path(__file__).resolve().parents[3])
    code = (
        "import json, sys\n"
        f"sys.path.insert(0, {root!r})\n"
        "import continuum_mcp.reader as reader\n"
        "loaded = sorted(m for m in sys.modules if m.startswith('continuum_mcp.reader'))\n"
        "print(json.dumps({'modules': len(sys.modules), 'reader_modules': loaded}))\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_importing_the_package_does_not_import_the_reader():
    report = _import_report()
    assert "continuum_mcp.reader.plan" not in report["reader_modules"], report["reader_modules"]
    assert "continuum_mcp.reader.model" not in report["reader_modules"]
    assert "continuum_mcp.reader.render" not in report["reader_modules"]
    assert report["modules"] < 70, f"{report['modules']} modules for an import of names"


def test_every_exported_name_still_resolves():
    import continuum_mcp.reader as reader

    missing = [name for name in reader.__all__ if getattr(reader, name, None) is None]
    assert missing == []
    assert set(reader.__all__) == set(reader._LAZY)

def test_the_name_classify_is_the_function_not_the_module_that_holds_it():
    # `continuum_mcp.reader.classify` was at once the function the package hands out and the file
    # name of the module holding it. Python binds an imported submodule onto the package attribute
    # of the same name, so any import of the module replaced the function with the module and
    # `classify(drawing, plan)` raised `TypeError: 'module' object is not callable` - for every
    # caller in the process, not only the one that imported the module. The module is now
    # `classify_plan`; this asserts the shape that keeps it that way.
    root = str(Path(__file__).resolve().parents[3])
    code = (
        "import sys\n"
        f"sys.path.insert(0, {root!r})\n"
        "import continuum_mcp.reader.classify_plan\n"
        "from continuum_mcp.reader import classify\n"
        "print(type(classify).__name__, callable(classify))\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "function True", out.stdout + out.stderr
