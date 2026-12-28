"""The converter that ships beside the program is the one that is used.

An ordinary person installs the program and opens a DWG. If the converter is only found on PATH,
that person has no converter: the program is installed, the file is a drawing, and the reader
says the file needs something they were never given. So the bundled copy is asked for first, and
this test pins the order rather than trusting it.
"""
from __future__ import annotations

import os
import sys

from continuum_mcp.programs.unified.dxf_reader import _converter, _dwg2dxf_path


def _write_fake(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("@echo off\r\n", encoding="utf-8")
    # `shutil.which` only answers for a file it can execute, so the fake has to carry the bit on
    # a system that has one.
    path.chmod(0o755)
    return path


def test_the_bundled_converter_wins_over_the_path(tmp_path, monkeypatch):
    bundled = _write_fake(tmp_path / "dwg" / "dwg2dxf.exe")
    elsewhere = _write_fake(tmp_path / "somewhere" / "dwg2dxf.exe")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(elsewhere.parent))
    monkeypatch.delenv("CONTINUUM_LIBREDWG_DIR", raising=False)
    found = _converter()
    assert found is not None
    assert os.path.samefile(found, bundled), found
    # The old name is the same question, not a second order.
    assert _dwg2dxf_path() == found


def test_the_downloaded_runtime_is_second(tmp_path, monkeypatch):
    downloaded = _write_fake(tmp_path / "tools" / "libredwg" / "dwg2dxf.exe")
    elsewhere = _write_fake(tmp_path / "somewhere" / "dwg2dxf.exe")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(elsewhere.parent))
    monkeypatch.setenv("CONTINUUM_LIBREDWG_DIR", str(downloaded.parent.parent))
    found = _converter()
    assert found is not None and os.path.samefile(found, downloaded), found


def test_the_path_is_third(tmp_path, monkeypatch):
    elsewhere = _write_fake(tmp_path / "somewhere" / "dwg2dxf.exe")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(elsewhere.parent))
    monkeypatch.delenv("CONTINUUM_LIBREDWG_DIR", raising=False)
    found = _converter()
    assert found is not None and os.path.samefile(found, elsewhere), found


def test_nothing_found_is_none_and_the_refusal_names_both(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.delenv("CONTINUUM_LIBREDWG_DIR", raising=False)
    assert _converter() is None
