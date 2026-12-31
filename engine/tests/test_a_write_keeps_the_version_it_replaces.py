# SPDX-License-Identifier: GPL-3.0-or-later
"""The key store's save copies the file it replaces, once per distinct content.

The keys on disk are the only copy of the keys. A save that replaces that file is the moment the
previous content would be gone, so it is copied first - and a save of content that is already
kept does not keep it twice, or a day of saves would fill the folder with the same file.

Nothing in the folder is deleted, which is the rule the backups keep too.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from continuum_mcp import backup
from continuum_mcp.security.keystore import ProviderKeyStore


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def store(tmp_path):
    return ProviderKeyStore(tmp_path / "data" / "secrets", allow_plaintext=True,
                             data_dir=tmp_path / "data")


def test_the_first_write_has_nothing_to_keep_and_says_so(store):
    assert backup.copy_before_write(store.path, store.data_dir) is None


def test_a_save_keeps_the_file_it_replaces(store):
    store.save("openai", "sk-" + "a" * 40)
    first = _sha(store.path)
    store.save("openai", "sk-" + "b" * 40)
    second = _sha(store.path)
    assert first != second

    kept = sorted((store.data_dir / "backups" / "before-write").iterdir())
    assert len(kept) == 1, [p.name for p in kept]
    assert _sha(kept[0]) == first, "the copy is not the version the save replaced"
    assert json.loads(kept[0].read_text(encoding="utf-8"))["openai"]["fp"] != \
        json.loads(store.path.read_text(encoding="utf-8"))["openai"]["fp"]


def test_the_same_content_is_kept_once(store):
    store.save("openai", "sk-" + "a" * 40)
    store.save("openai", "sk-" + "b" * 40)
    folder = store.data_dir / "backups" / "before-write"
    after_two = len(list(folder.iterdir()))
    store.save("openai", "sk-" + "b" * 40)  # the same content again
    assert len(list(folder.iterdir())) == after_two, "a repeated save kept a second copy"


def test_a_copy_that_cannot_be_made_stops_the_save(store, monkeypatch):
    store.save("openai", "sk-" + "a" * 40)
    before = _sha(store.path)

    def refuse(path, data_dir):
        raise backup.BackupError("the disk said no")

    monkeypatch.setattr(backup, "copy_before_write", refuse)
    with pytest.raises(backup.BackupError):
        store.save("openai", "sk-" + "b" * 40)
    assert _sha(store.path) == before, "the file was replaced even though the copy failed"
