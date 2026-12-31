# SPDX-License-Identifier: GPL-3.0-or-later
"""A backup is only worth what its restore brings back, so the restore is what is tested here.

The data folder in this test carries real files from this repository - two real DXF drawings and
the repository's own provider record - because a backup of three-byte stubs proves nothing about a
restore. Every one of them is tracked by git: a file this repository does not carry passes on the
machine that has it and fails on the machine that does not, which is how the first version of this
test failed the gate. The conversation journal and the settings file are written here, since
a conversation journal is not something this repository holds. The drill is the one a person
would do: take a backup, destroy what is live (a file truncated to nothing, a file removed
outright), restore, and compare every file's sha256 with the fingerprint the backup recorded.

What the tests hold:
  * every file comes back byte for byte, including the ones the live folder had lost;
  * the restore copies the live folder before it writes, so the state it replaced is still there;
  * a backup that has been damaged refuses to restore, and the live folder is not touched;
  * the key that opens the encrypted keys is not inside the backup;
  * a second backup never overwrites or removes the first.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from continuum_mcp import backup

REPO = Path(__file__).resolve().parents[1]
REAL_DXF = REPO / "continuum_mcp/reader/tests/data/glued-cells.dxf"
REAL_DXF_SMALL = REPO / "continuum_mcp/reader/tests/data/room-no-openings.dxf"
REAL_RECORD = REPO / "continuum_mcp/data/providers.json"


def _tracked(path: Path) -> bool:
    """Whether git carries this file. A file the repository does not carry passes on the machine
    that has it and fails on the machine that does not, which is how this test first failed."""
    import subprocess
    try:
        done = subprocess.run(["git", "ls-files", "--error-unmatch", str(path)],
                              cwd=REPO, capture_output=True, text=True)
    except FileNotFoundError:
        return True  # no git here: the check cannot answer, and a test must not fail on that
    return done.returncode == 0


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def data_dir(tmp_path):
    """A data folder made of real files from this repository."""
    root = tmp_path / "Continuum/data"
    (root / "attachments").mkdir(parents=True)
    (root / "conversations").mkdir()
    (root / "secrets").mkdir()
    shutil.copy2(REAL_DXF, root / "attachments" / "glued-cells.dxf")
    shutil.copy2(REAL_DXF_SMALL, root / "attachments" / "room-no-openings.dxf")
    (root / "conversations" / "2026-12-31.jsonl").write_text(
        json.dumps({"role": "user", "text": "افتح رسمة 26-3 وقوللي الحوائط كام"}, ensure_ascii=False)
        + "\n" + json.dumps({"role": "assistant", "text": "الحوائط 108"}, ensure_ascii=False) + "\n",
        encoding="utf-8")
    shutil.copy2(REAL_RECORD, root / "providers.json")
    (root / "settings.json").write_text(json.dumps({"language": "ar", "reader_max_mb": 12}),
                                        encoding="utf-8")
    (root / "secrets" / "providers.json").write_text(
        json.dumps({"providers": {"openai": "sk-" + "0" * 40}}), encoding="utf-8")
    return root


def _live_fingerprints(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): _sha(p) for p in sorted(root.rglob("*")) if p.is_file()}


def test_the_files_this_drill_copies_are_files_the_repository_carries():
    for path in (REAL_DXF, REAL_DXF_SMALL, REAL_RECORD):
        assert path.is_file(), path
        assert _tracked(path), f"{path} is not tracked by git, so this test passes here and fails in CI"


def test_a_backup_records_every_file_with_its_fingerprint(data_dir, tmp_path):
    out = tmp_path / "backups"
    manifest = backup.create(data_dir, out)
    live = _live_fingerprints(data_dir)
    recorded = {row["path"]: row["sha256"] for row in manifest["files"]}
    # the secrets are in the container, not among the plain files
    assert set(recorded) == {rel for rel in live if not rel.startswith("secrets/")}
    for rel, digest in recorded.items():
        assert digest == live[rel], rel
    assert manifest["file_count"] == len(recorded)
    assert manifest["secrets"]["count"] == 1
    assert manifest["file_bytes"] > 50_000, manifest["file_bytes"]  # a real drawing, not a stub
    assert backup.verify(out / manifest["folder"])["ok"] is True


def test_a_destroyed_file_comes_back_with_the_fingerprint_the_backup_recorded(data_dir, tmp_path):
    out = tmp_path / "backups"
    manifest = backup.create(data_dir, out)
    before = _live_fingerprints(data_dir)

    # the drill: one file truncated to nothing, one removed outright
    (data_dir / "attachments" / "glued-cells.dxf").write_bytes(b"")
    (data_dir / "conversations" / "2026-12-31.jsonl").unlink()
    assert _live_fingerprints(data_dir)["attachments/glued-cells.dxf"] != \
        before["attachments/glued-cells.dxf"]

    report = backup.restore(out / manifest["folder"], data_dir)
    after = _live_fingerprints(data_dir)
    for rel, digest in before.items():
        assert after[rel] == digest, f"{rel} did not come back"
    assert report["restored"] == manifest["file_count"]
    assert report["secrets"] == 1
    assert (data_dir / "secrets" / "providers.json").read_text(encoding="utf-8") == \
        json.dumps({"providers": {"openai": "sk-" + "0" * 40}})


def test_the_restore_copies_the_live_folder_before_it_writes(data_dir, tmp_path):
    out = tmp_path / "backups"
    manifest = backup.create(data_dir, out)
    (data_dir / "settings.json").write_text("{}", encoding="utf-8")
    damaged = _sha(data_dir / "settings.json")

    report = backup.restore(out / manifest["folder"], data_dir)
    pre = data_dir.parent / "pre-restore-backups" / report["before"]
    assert (pre / "manifest.json").is_file()
    kept = pre / "files" / "settings.json"
    assert kept.is_file() and _sha(kept) == damaged
    # and the live file is the backup's version again
    assert _sha(data_dir / "settings.json") != damaged


def test_a_damaged_backup_refuses_and_leaves_the_live_folder_alone(data_dir, tmp_path):
    out = tmp_path / "backups"
    manifest = backup.create(data_dir, out)
    folder = out / manifest["folder"]
    victim = folder / "files" / "providers.json"
    victim.write_bytes(victim.read_bytes() + b"x")
    live_before = _live_fingerprints(data_dir)

    assert backup.verify(folder)["ok"] is False
    with pytest.raises(backup.BackupError):
        backup.restore(folder, data_dir)
    assert _live_fingerprints(data_dir) == live_before


def test_the_key_that_opens_the_secrets_is_not_inside_the_backup(data_dir, tmp_path):
    out = tmp_path / "backups"
    manifest = backup.create(data_dir, out)
    folder = out / manifest["folder"]
    key_file = Path(manifest["secrets"]["key_file"])
    assert key_file.is_file()
    assert folder not in key_file.parents, "the key is inside the backup it opens"
    key = key_file.read_bytes()
    for path in folder.rglob("*"):
        if path.is_file():
            assert key not in path.read_bytes(), f"{path} carries the key itself"
    container = folder / manifest["secrets"]["container"]
    assert b"sk-" not in container.read_bytes(), "a provider key is readable in the container"


def test_a_second_backup_never_overwrites_or_removes_the_first(data_dir, tmp_path):
    out = tmp_path / "backups"
    first = backup.create(data_dir, out)
    first_manifest = (out / first["folder"] / "manifest.json").read_bytes()
    second = backup.create(data_dir, out)  # same second: the name is taken, so it is suffixed
    assert first["folder"] != second["folder"]
    assert (out / first["folder"] / "manifest.json").read_bytes() == first_manifest
    assert sorted(p.name for p in out.iterdir()) == sorted([first["folder"], second["folder"]])
    assert backup.verify(out / first["folder"])["ok"] is True
    assert backup.verify(out / second["folder"])["ok"] is True
