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
