# SPDX-License-Identifier: GPL-3.0-or-later
"""Where the DWG converter is looked for, on the layout it is actually installed in.

The installed build keeps LibreDWG in `<app>/dwg/`, with the program beside it at
`<app>/py/python.exe` and the reader at `<app>/continuum_mcp/reader/drawing.py`. Neither PATH
nor the program's own folder holds the converter there, and a lookup that only asked PATH
refused every DWG on a machine that shipped one - which is the bug this file pins down.

The tree is built on disk in the installed shape, not described, so a lookup that would only
work from a source checkout fails here.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from continuum_mcp.reader.drawing import converter, converter_roots


def installed_app(tmp_path: Path) -> Path:
    """An installed build's folders, and a converter in the one folder the build uses."""
    app = tmp_path / "Continuum"
    (app / "continuum_mcp" / "reader").mkdir(parents=True)
    (app / "py").mkdir()
    (app / "shell").mkdir()
    (app / "dwg").mkdir()
    (app / "continuum_mcp" / "reader" / "drawing.py").write_text("# the reader, installed\n")
    (app / "py" / "python.exe").write_text("")
    found = app / "dwg" / "dwg2dxf.exe"
    found.write_text("")
    return app


def test_the_installed_folder_is_the_first_root(tmp_path):
    app = installed_app(tmp_path)
    roots = converter_roots(str(app / "continuum_mcp" / "reader" / "drawing.py"),
                            executable=str(app / "py" / "python.exe"),
                            cwd=str(tmp_path / "elsewhere"))
    assert app in roots
    assert roots.index(app) == 0, f"the application's folder is not checked first: {roots}"


def test_the_converter_in_the_installed_dwg_folder_is_found(tmp_path, monkeypatch):
    app = installed_app(tmp_path)
    monkeypatch.delenv("DWG2DXF", raising=False)
    monkeypatch.setenv("PATH", "")  # nothing on PATH: the folder is the only way it can be found
    roots = converter_roots(str(app / "continuum_mcp" / "reader" / "drawing.py"),
                            executable=str(app / "py" / "python.exe"), cwd=str(tmp_path))
    found = converter(roots=roots)
    assert found == app / "dwg" / "dwg2dxf.exe", f"looked in {roots}, found {found}"


def test_the_builds_own_copy_wins_over_a_copy_on_path(tmp_path, monkeypatch):
    app = installed_app(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    impostor = other / "dwg2dxf"
    impostor.write_text("#!/bin/sh\n")
    impostor.chmod(0o755)
    monkeypatch.setenv("PATH", str(other))
    # The environment naming a converter beats every other lookup, by design - so a machine
    # with DWG2DXF set (every run on this box) measured the environment variable and not the
    # installed layout this test is about. The variable is removed here, and the test below
    # keeps the case where it is set.
    monkeypatch.delenv("DWG2DXF", raising=False)
    roots = converter_roots(str(app / "continuum_mcp" / "reader" / "drawing.py"),
                            executable=str(app / "py" / "python.exe"), cwd=str(tmp_path))
    assert converter(roots=roots) == app / "dwg" / "dwg2dxf.exe"


def test_the_environment_can_name_the_converter(tmp_path, monkeypatch):
    named = tmp_path / "libredwg" / "dwg2dxf"
    named.parent.mkdir()
    named.write_text("")
    monkeypatch.setenv("DWG2DXF", str(named))
    assert converter() == named


def test_a_machine_without_the_converter_returns_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv("DWG2DXF", raising=False)
    monkeypatch.setenv("PATH", "")
    empty = tmp_path / "empty"
    (empty / "continuum_mcp" / "reader").mkdir(parents=True)
    roots = converter_roots(str(empty / "continuum_mcp" / "reader" / "drawing.py"),
                            executable=str(empty / "py" / "python.exe"), cwd=str(tmp_path))
    assert converter(roots=roots) is None
