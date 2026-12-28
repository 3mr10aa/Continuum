"""The licence scan counts what this tree carries, not what this build made.

On 28 December the step that assembles the payload ran `tools/check-licences.py` over a working
tree that also held `build-mel-port/` (CMake's own output, 281 files) and the downloaded
`py-embed.zip`, and it reported 283 files with no licence - not one of them ours to license, and
every one of them in `.gitignore`. The scan reads the files git tracks now, and these two tests
hold it to both halves of that: a file git does not track is not demanded, and a file it does
track still is.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools" / "check-licences.py"


def git(repo, *args):
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout


def tree(tmp_path, extra):
    """A small repository whose files all declare a licence, plus whatever `extra` adds."""
    repo = tmp_path / "tree"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "REUSE.toml").write_text(
        '[[annotations]]\npath = "src/*.py"\nSPDX-License-Identifier = "MIT"\n', encoding="utf-8")
    (repo / "LICENSES").mkdir()
    (repo / "LICENSES" / "MIT.txt").write_text("MIT\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("print('hi')\n", encoding="utf-8")
    (repo / "notes.txt").write_text("# SPDX-License-Identifier: MIT\n", encoding="utf-8")
    extra(repo)
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "tree")
    return repo


def scan(repo):
    done = subprocess.run([sys.executable, str(TOOL), "--root", str(repo)],
                          capture_output=True, text=True)
    return done.returncode, done.stdout + done.stderr


def test_what_the_build_made_is_not_a_file_the_scan_demands(tmp_path):
    def nothing(repo):
        return None

    repo = tree(tmp_path, nothing)
    # What the build makes in the working tree and git never sees.
    (repo / "build-mel-port").mkdir()
    (repo / "build-mel-port" / "CMakeCache.txt").write_text("cache\n", encoding="utf-8")
    (repo / "py-embed.zip").write_bytes(b"PK")

    code, out = scan(repo)
    assert "build-mel-port" not in out, out
    assert "py-embed.zip" not in out, out
    assert "git tracks" in out, out
    assert code == 0, out


def test_a_tracked_file_with_no_licence_is_still_named(tmp_path):
    def loose(repo):
        (repo / "loose.txt").write_text("no licence anywhere in this file\n", encoding="utf-8")

    repo = tree(tmp_path, loose)
    code, out = scan(repo)
    assert code == 1, out
    assert "NO LICENCE: loose.txt" in out, out
