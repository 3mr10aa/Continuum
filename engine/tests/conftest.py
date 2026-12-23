"""Guard the import: every suite must run against the code in its own tree.

A suite that does `from continuum_mcp import ...` binds to whatever `continuum_mcp` is
importable. With an editable install of another tree, that is the other tree - which is how a
run can report failures (or passes) that mean nothing about the code beside the test.

This is the same module-identity defect we found in the drawing bridge, one level up, so it is
checked the same way: by path, not by name.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# The app counts the keyless chain once at start, and a suite must not reach the network to
# do it: the probe is off unless a test turns it on and stubs the answer.
import os
os.environ.setdefault("CONTINUUM_NO_KEYLESS_PROBE", "1")


@pytest.fixture(scope="session", autouse=True)
def imported_package_lives_in_this_tree():
    import continuum_mcp
    loaded = Path(continuum_mcp.__file__).resolve()
    assert ROOT in loaded.parents, (
        f"continuum_mcp was imported from {loaded}, which is outside {ROOT}. "
        "Run with PYTHONPATH=. or `pip install -e .` in this tree; otherwise the suite is "
        "testing different code from the one it sits beside.")


@pytest.fixture(autouse=True)
def isolated_data_dirs(tmp_path, monkeypatch):
    """Give every test its own data directories.

    Without this, suites share one `data/` tree: a test that leaves a vector store, a run log
    or a catalogue behind changes what the next test sees. That is how a suite passes alone and
    fails in order - a number that depends on ordering is not a number.
    """
    try:
        from continuum_mcp.config import settings
    except Exception:
        return
    for name, value in {
        "data_dir": tmp_path / "data",
        "run_log_dir": tmp_path / "data" / "run_log",
        "key_store_dir": tmp_path / "data" / "secrets",
        "runs_dir": tmp_path / "data" / "runs",
        "grants_path": tmp_path / "data" / "grants.json",
        "api_session_path": tmp_path / "data" / "session.json",
        "chroma_path": tmp_path / "data" / "vectorstore" / "chroma",
        "lancedb_path": tmp_path / "data" / "vectorstore" / "lancedb",
        "model_cache": tmp_path / "data" / "models",
    }.items():
        if hasattr(settings, name):
            monkeypatch.setattr(settings, name, value, raising=False)
    for name in ("data_dir", "run_log_dir", "key_store_dir", "runs_dir"):
        path = getattr(settings, name, None)
        if path is not None:
            Path(path).mkdir(parents=True, exist_ok=True)


@pytest.fixture(autouse=True)
def restore_settings_between_tests():
    """Any test may change a setting; none may leave it changed for the next one.

    The failing test in full-suite order depends on a setting another suite left behind - the
    retrieval mode changes how many progress events an ingest reports. Snapshotting every field
    and restoring it afterwards makes the order irrelevant, which is the only way the number
    means anything.
    """
    try:
        from continuum_mcp.config import settings
    except Exception:
        return
    snapshot = {name: getattr(settings, name) for name in settings.model_fields}
    yield
    for name, value in snapshot.items():
        try:
            setattr(settings, name, value)
        except Exception:
            pass
