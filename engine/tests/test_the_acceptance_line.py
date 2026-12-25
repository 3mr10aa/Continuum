"""One acceptance number, and what it must refuse to say.

The two repositories each count their own half, so a number from one is not a number from the
product. The script that prints the total is guarded here: a skip must print its reason, one
failing file must make the command exit 1, and a repository that is not on this machine must be
reported as not here rather than as passing.
"""
from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "accept_two.py"


def _repo(tmp_path: Path, files: dict) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "tests").mkdir()
    for name, body in files.items():
        (repo / "tests" / name).write_text(textwrap.dedent(body))
    return repo


def _run(repo: Path, *extra):
    return subprocess.run([sys.executable, str(SCRIPT), "--autodesk", str(repo), *extra],
                          capture_output=True, text=True, timeout=300)


def test_a_skip_prints_its_reason_and_a_failure_makes_it_exit_one(tmp_path):
    repo = _repo(tmp_path, {
        "test_good.py": """
            def test_it_passes():
                assert True
        """,
        "test_skipped.py": """
            import pytest

            @pytest.mark.skip(reason="the converter is not installed on this machine")
            def test_it_cannot_run():
                assert False
        """,
        "test_bad.py": """
            def test_it_fails():
                assert 1 == 2
        """,
    })
    done = _run(repo)
    assert done.returncode == 1, done.stdout + done.stderr
    out = done.stdout
    # The skip is on the page with the reason it skipped, not folded into a total.
    assert "SKIP" in out and "the converter is not installed on this machine" in out, out
    # The failure is named, and the line says how many failed.
    assert "FAIL" in out and "test_bad.py" in out, out
    assert "1 failed" in out, out
    # One line for the repository and one TOTAL, both present.
    assert "REPO 1" in out and "TOTAL" in out, out


def test_a_clean_repository_exits_zero_and_still_prints_a_total(tmp_path):
    repo = _repo(tmp_path, {
        "test_good.py": """
            def test_it_passes():
                assert True
        """,
    })
    done = _run(repo)
    assert done.returncode == 0, done.stdout + done.stderr
    out = done.stdout
    assert "1 passed" in out and "0 failed" in out, out
    assert "TOTAL" in out, out


def test_a_repository_that_is_not_here_is_not_a_passing_one(tmp_path):
    done = _run(tmp_path / "nowhere")
    assert done.returncode == 1, done.stdout + done.stderr
    out = done.stdout
    assert "NOT HERE" in out, out
    assert "TOTAL" in out, out
