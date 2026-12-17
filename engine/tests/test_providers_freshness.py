"""Which providers.json wins: the shipped catalogue, or a copy an install left behind.

The rule the app needs is by time, not by name. A copy at <data>/providers.json that predates
the catalogue packaged in this build must lose, so a stale file cannot shadow a shipped list;
a copy a person edited after the install must win, because it is theirs. Nothing is deleted and
nothing is written, so both cases are proved by mtime alone.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.http_api import load_providers, default_providers_path  # noqa: E402


def _catalogue(ids):
    return {"verified_key_link": [{"id": i, "display_name": i} for i in ids]}


def _write(path: Path, ids, mtime: float):
    path.write_text(json.dumps(_catalogue(ids)), encoding="utf-8")
    os.utime(path, (mtime, mtime))


def test_an_older_user_copy_loses_to_the_packaged_catalogue(tmp_path):
    packaged = default_providers_path()
    user = tmp_path / "providers.json"
    _write(user, ["only-in-the-old-copy"], packaged.stat().st_mtime - 86400)
    rows = load_providers(user)
    ids = {r["id"] for r in rows}
    assert "only-in-the-old-copy" not in ids, "a stale copy shadowed the shipped catalogue"
    assert ids == {r["id"] for r in load_providers(packaged)}


def test_a_newer_user_copy_wins(tmp_path):
    packaged = default_providers_path()
    user = tmp_path / "providers.json"
    _write(user, ["edited-by-the-person"], packaged.stat().st_mtime + 86400)
    ids = {r["id"] for r in load_providers(user)}
    assert ids == {"edited-by-the-person"}, "a copy the person edited was overruled"


def test_the_same_file_is_not_compared_with_itself(tmp_path):
    packaged = default_providers_path()
    ids = {r["id"] for r in load_providers(packaged)}
    assert ids and ids == {r["id"] for r in load_providers()}
