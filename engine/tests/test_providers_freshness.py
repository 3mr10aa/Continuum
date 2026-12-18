"""What the provider list is made of: the shipped catalogue with the person's own copy over it.

Neither may shadow the other. A provider the build ships is always listed, so a stale copy an
install left behind cannot hide it; a provider the person added stays; and where both name the
same id the person's row wins, because it is theirs. Nothing is deleted and nothing is written.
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


def _ids(rows):
    return [r["id"] for r in rows]


def test_an_old_copy_cannot_hide_a_shipped_provider(tmp_path):
    packaged = default_providers_path()
    shipped = set(_ids(load_providers(packaged)))
    assert shipped, "the packaged catalogue is empty"
    user = tmp_path / "providers.json"
    _write(user, ["only-in-the-old-copy"], packaged.stat().st_mtime - 86400)
    ids = set(_ids(load_providers(user)))
    assert shipped <= ids, "a stale copy hid providers the build ships"
    assert "only-in-the-old-copy" in ids, "a provider the person has stays listed"


def test_the_persons_row_wins_for_the_same_id(tmp_path):
    packaged = default_providers_path()
    first = _ids(load_providers(packaged))[0]
    user = tmp_path / "providers.json"
    user.write_text(json.dumps({"verified_key_link": [
        {"id": first, "display_name": "renamed by the person"}]}), encoding="utf-8")
    rows = load_providers(user)
    hit = [r for r in rows if r["id"] == first]
    assert len(hit) == 1, "the same provider was listed twice"
    assert hit[0]["name"] == "renamed by the person", "the person's own row was overruled"


def test_a_missing_or_broken_copy_leaves_the_shipped_list_whole(tmp_path):
    packaged = default_providers_path()
    shipped = _ids(load_providers(packaged))
    assert _ids(load_providers(tmp_path / "absent.json")) == shipped
    broken = tmp_path / "providers.json"
    broken.write_text("{not json", encoding="utf-8")
    assert _ids(load_providers(broken)) == shipped
