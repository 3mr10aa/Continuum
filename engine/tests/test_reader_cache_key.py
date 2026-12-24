# SPDX-License-Identifier: GPL-3.0-or-later
"""The cache key is the reader's content, not its timestamps.

The first version keyed on mtimes. Two builds that unpack their files with the same timestamps
share a key, and the older reader answers for the newer one - a fix that looks like it did
nothing. These tests hold the property that replaced it.
"""
from __future__ import annotations

import os

from continuum_mcp import core_geometry


def fake_reader_tree(tmp_path):
    root = tmp_path / "engine"
    reader = root / "reader"
    reader.mkdir(parents=True)
    (reader / "plan.py").write_text("# one\n", encoding="utf-8")
    (reader / "drawing.py").write_text("# decode\n", encoding="utf-8")
    (root / "programs" / "unified").mkdir(parents=True)
    (root / "programs" / "unified" / "dxf_reader.py").write_text("# walk\n", encoding="utf-8")
    (root / "core_geometry.py").write_text("", encoding="utf-8")
    return root, reader


def stamp_of(monkeypatch, root):
    monkeypatch.setattr(core_geometry, "__file__", str(root / "core_geometry.py"))
    monkeypatch.setattr(core_geometry, "_READER_STAMP", None)
    return core_geometry._reader_stamp()


def test_the_stamp_follows_content_not_mtime(tmp_path, monkeypatch):
    root, reader = fake_reader_tree(tmp_path)
    first = stamp_of(monkeypatch, root)
    # A build that gives every file the same timestamp changes nothing about the code.
    os.utime(reader / "plan.py", (1_600_000_000, 1_600_000_000))
    assert stamp_of(monkeypatch, root) == first
    # One line of code changed is a different reader, and it must be a different key.
    (reader / "plan.py").write_text("# two\n", encoding="utf-8")
    assert stamp_of(monkeypatch, root) != first


def test_the_stamp_covers_the_decoder_beside_the_reader(tmp_path, monkeypatch):
    root, _reader = fake_reader_tree(tmp_path)
    first = stamp_of(monkeypatch, root)
    (root / "programs" / "unified" / "dxf_reader.py").write_text("# walk, changed\n", encoding="utf-8")
    assert stamp_of(monkeypatch, root) != first


def test_the_key_of_one_file_changes_when_the_reader_changes(tmp_path, monkeypatch):
    root, reader = fake_reader_tree(tmp_path)
    drawing = tmp_path / "a.dxf"
    drawing.write_text("0\nSECTION\n", encoding="utf-8")
    monkeypatch.setattr(core_geometry, "__file__", str(root / "core_geometry.py"))
    monkeypatch.setattr(core_geometry, "_READER_STAMP", None)
    before = core_geometry._cache_key(str(drawing), 3000.0, False)
    (reader / "plan.py").write_text("# the reader changed\n", encoding="utf-8")
    monkeypatch.setattr(core_geometry, "_READER_STAMP", None)
    after = core_geometry._cache_key(str(drawing), 3000.0, False)
    assert before != after
