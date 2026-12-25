# SPDX-License-Identifier: GPL-3.0-or-later
"""The reader's commit is the reader's, not the tree's.

On 25 December the shell reported `reader_commit` as the repository's HEAD, so the shell and the
reader named two different code bases by one number and nobody could say which reader read the
file. The test builds a repository where the reader's last commit and the tree's HEAD are two
different commits, and requires the reader's own.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from continuum_mcp.reader.model import _reader_commit, _reader_identity


def _git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          cwd=str(folder), capture_output=True, text=True, check=True).stdout.strip()


def test_the_commit_is_the_readers_own_not_the_trees_head(tmp_path):
    repo = tmp_path / "repo"
    reader = repo / "engine" / "reader"
    reader.mkdir(parents=True)
    _git(repo, "init", "-q")
    (reader / "model.py").write_text("VERSION = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "the reader, as it was")
    reader_commit = _git(repo, "rev-parse", "--short", "HEAD")

    # Something that is not the reader changes. The tree moves; the reader does not.
    (repo / "README.md").write_text("unrelated\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "not the reader")
    tree_commit = _git(repo, "rev-parse", "--short", "HEAD")

    assert reader_commit != tree_commit, "the fixture needs the two commits to differ"
    assert _reader_commit(reader) == reader_commit, "the answer is the tree's HEAD, not the reader's"


def test_this_tree_reports_the_commit_that_last_changed_the_reader():
    folder = Path(__file__).resolve().parents[1]
    assert _reader_identity()["reader_commit"] == _reader_commit(folder)
    assert _reader_identity()["reader_commit_source"] in (
        "the last commit that changed the reader's own files",
        "the CONTINUUM_READER_COMMIT environment"), _reader_identity()


@pytest.mark.needs_drawing("26-3")
def test_the_payload_says_which_reader_made_it():
    """The field existed in a helper and never reached the answer: the shell read `reader_commit`
    from `read_drawing` and got None while the function said 01ac685."""
    from continuum_mcp.core_geometry import read_drawing

    payload = read_drawing("/downloads/26-3-fb5024a9.dxf")
    expected = _reader_commit(Path(__file__).resolve().parents[1])
    assert expected, "the reader's own commit could not be read in this tree"
    assert payload.get("reader_commit") == expected, payload.get("reader_commit")
    assert payload["model"]["reader"]["reader_commit"] == expected
    assert payload.get("reader_commit_source"), payload.get("reader_commit_source")


def _copy_reader(tmp_path: Path, name: str) -> Path:
    """The reader's own files in another directory: the same files, no git, no history.

    The reader's files are its import closure, not its folder: since the stamp was widened to
    cover the modules the reader actually runs (`9b4612d`), `programs/unified/dxf_reader.py` is
    part of the reader, and a copy that took only `reader/*.py` was not a copy of the reader. The
    closure is copied with its paths inside the package kept, because that is what the fingerprint
    names.
    """
    from continuum_mcp.reader.model import _reader_files

    source = Path(__file__).resolve().parents[1]
    target = tmp_path / name
    target.mkdir(parents=True)
    package_root = tmp_path / name / "continuum_mcp"
    for file in _reader_files(source):
        parts = Path(file).resolve().parts
        relative = Path(*parts[parts.index("continuum_mcp"):])
        destination = tmp_path / name / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(Path(file).read_bytes())
    return package_root / "reader"


def test_the_same_files_in_another_directory_have_the_same_fingerprint(tmp_path):
    """A commit id is a fact about a repository; the files are the reader."""
    from continuum_mcp.reader.model import _reader_fingerprint

    here = Path(__file__).resolve().parents[1]
    first = _copy_reader(tmp_path, "tree-one")
    second = _copy_reader(tmp_path, "tree-two")
    assert _reader_fingerprint(first) == _reader_fingerprint(second) == _reader_fingerprint(here)


def test_a_different_commit_does_not_change_the_fingerprint(tmp_path):
    from continuum_mcp.reader.model import _reader_fingerprint

    tree = _copy_reader(tmp_path, "committed")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "the reader")
    before = _reader_fingerprint(tree)
    (tmp_path / "unrelated.md").write_text("not the reader\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "not the reader")
    assert _reader_fingerprint(tree) == before


def test_one_changed_line_changes_the_fingerprint(tmp_path):
    from continuum_mcp.reader.model import _reader_fingerprint

    tree = _copy_reader(tmp_path, "edited")
    before = _reader_fingerprint(tree)
    model = tree / "model.py"
    model.write_bytes(model.read_bytes() + b"\n# one more line\n")
    assert _reader_fingerprint(tree) != before


@pytest.mark.needs_drawing("26-3")
def test_the_payload_names_the_reader_by_its_files():
    from continuum_mcp.core_geometry import read_drawing
    from continuum_mcp.reader.model import _reader_fingerprint

    payload = read_drawing("/downloads/26-3-fb5024a9.dxf")
    expected = _reader_fingerprint(Path(__file__).resolve().parents[1])
    assert payload.get("reader_stamp") == expected, payload.get("reader_stamp")
    assert payload["model"]["reader"]["reader_stamp"] == expected
    assert payload.get("reader_stamp_source"), payload.get("reader_stamp_source")
    # The commit stays, as the second question, not the first.
    assert payload.get("reader_commit"), payload.get("reader_commit")
