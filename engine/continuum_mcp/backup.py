# SPDX-License-Identifier: GPL-3.0-or-later
"""A copy of everything the app holds, and a restore that proves the copy came back.

What is in the app and nowhere else: the settings, the conversations, the model list, the
provider keys, and the files the person brought in. None of it has a second copy today, so a
file lost to a bad write, a failed update or a broken disk is lost for good.

Three rules this module keeps, and each of them is a rule because the opposite happened to
someone:

* **A backup that cannot be checked is a folder of hope.** Every file is written with its size
  and its sha256 in the manifest, and `verify` recomputes them. A restore runs `verify` first,
  so a damaged backup refuses before it touches the live folder.
* **A write is preceded by a copy.** `restore` snapshots the data folder before it writes a
  single byte, so the state that was there is still there if the restore itself is the mistake.
* **Nothing is deleted, ever.** A backup folder is never overwritten, never pruned and never
  removed by this module: a second backup with the same timestamp gets a suffix, and a restore
  writes the files the backup holds and leaves every other file where it is.

The provider keys are the one thing that must not sit in the clear inside a backup: they go
into one AES-GCM container (`secrets.enc`), and the key that opens it is written **outside**
the backup folder (`continuum-backup-key/backup.key` next to it). Losing that key loses the
keys, not the rest of the backup - and the manifest says so, in the file, rather than in a
person's memory.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import time
import zipfile
from pathlib import Path

SCHEMA = "continuum-backup/1"
KIND = "continuum-backup"
MANIFEST = "manifest.json"
FILES = "files"
SECRETS = "secrets.enc"
BEFORE_WRITE_DIR = "before-write"
KEY_DIRNAME = "continuum-backup-key"
KEY_FILENAME = "backup.key"

#: The parts of the data folder that hold secrets. They are never copied into a backup in the
#: clear; they go into the encrypted container instead.
SECRET_PARTS = ("secrets", "keys", "keys.bin")

#: Folders that are never part of a backup: a cache rebuilds itself, and a copy of a copy is
#: how a backup folder doubles on every run.
SKIP_PARTS = ("cache", "backup", "backups", KEY_DIRNAME)


class BackupError(RuntimeError):
    """A backup or a restore that could not be done, with the reason it could not."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_secret(rel: str) -> bool:
    return rel.split("/")[0] in SECRET_PARTS


def _skip(rel: str) -> bool:
    return any(part in SKIP_PARTS for part in rel.split("/")[:-1])


def _walk(root: Path):
    """Every regular file under `root`, as a posix path relative to it, in a stable order."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in ("__pycache__", ".git"))
        for name in sorted(filenames):
            full = Path(dirpath) / name
            if full.is_symlink() or not full.is_file():
                continue
            rel = full.relative_to(root).as_posix()
            if _skip(rel):
                continue
            yield rel


def default_key_path(out_root) -> Path:
    """Where the container key lives: beside the backups folder, never inside a backup."""
    return Path(out_root).parent / KEY_DIRNAME / KEY_FILENAME


def _load_or_create_key(key_file: Path) -> bytes:
    key_file = Path(key_file)
    if key_file.is_file():
        key = key_file.read_bytes()
        if len(key) != 32:
            raise BackupError(
                f"the key at {key_file} is {len(key)} bytes and a key is 32; the encrypted keys "
                f"in the backup cannot be opened with it.")
        return key
    key_file.parent.mkdir(parents=True, exist_ok=True)
    key = os.urandom(32)
    key_file.write_bytes(key)
    try:
        os.chmod(key_file, 0o600)
    except OSError:
        pass
    return key


def _seal(key: bytes, plaintext: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = os.urandom(12)
    return b"CAE1" + nonce + AESGCM(key).encrypt(nonce, plaintext, b"continuum-backup")


def _unseal(key: bytes, blob: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not blob.startswith(b"CAE1") or len(blob) < 4 + 12:
        raise BackupError("the encrypted container is not in this module's format")
    nonce = blob[4:16]
    try:
        return AESGCM(key).decrypt(nonce, blob[16:], b"continuum-backup")
    except Exception as why:  # noqa: BLE001 - any failure here is "this key does not open it"
        raise BackupError(f"the key does not open the encrypted container: {why}") from why


def _stamp(now) -> str:
    moment = time.time() if now is None else now
    return time.strftime("%Y%m%d-%H%M%S", time.gmtime(moment))


def _fresh_dir(out_root: Path, stamp: str) -> Path:
    """A backup folder that does not exist yet. A taken name is suffixed, never reused."""
    out_root.mkdir(parents=True, exist_ok=True)
    dest = out_root / f"continuum-backup-{stamp}"
    suffix = 2
    while dest.exists():
        dest = out_root / f"continuum-backup-{stamp}-{suffix}"
        suffix += 1
    dest.mkdir()
    return dest


def create(data_dir, out_root, key_file=None, now=None, note: str = "") -> dict:
    """Write one backup of `data_dir` under `out_root`, and return its manifest."""
    data_dir, out_root = Path(data_dir), Path(out_root)
    if not data_dir.is_dir():
        raise BackupError(f"there is no data folder at {data_dir}")
    key_file = Path(key_file) if key_file else default_key_path(out_root)
    started = time.time()
    dest = _fresh_dir(out_root, _stamp(now))
    rows, secret_rows = [], []
    for rel in _walk(data_dir):
        source = data_dir / rel
        if _is_secret(rel):
            secret_rows.append((rel, source))
            continue
        target = dest / FILES / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        rows.append({"path": rel, "bytes": target.stat().st_size, "sha256": _sha256(target)})

    secrets_row = {"container": None, "count": 0, "bytes": 0, "key_file": str(key_file),
                   "note": ("the key that opens the container is not in this backup; without "
                            "it the keys cannot be restored and everything else still can")}
    if secret_rows:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
            for rel, source in secret_rows:
                bundle.write(source, rel)
        plaintext = buffer.getvalue()
        sealed = _seal(_load_or_create_key(key_file), plaintext)
        (dest / SECRETS).write_bytes(sealed)
        secrets_row.update({"container": SECRETS, "count": len(secret_rows),
                            "bytes": len(plaintext), "sealed_bytes": len(sealed)})

    manifest = {
        "schema": SCHEMA, "kind": KIND, "note": note,
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() if now is None else now)),
        "data_dir": str(data_dir),
        "folder": dest.name,
        "files": rows,
        "file_count": len(rows),
        "file_bytes": sum(row["bytes"] for row in rows),
        "secrets": secrets_row,
        "seconds": round(time.time() - started, 3),
    }
    (dest / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n",
                                 encoding="utf-8")
    return manifest


def before_write_root(data_dir) -> Path:
    """Where the copy of a file about to be replaced goes, under the root it is given.

    It is not inside a backup: a full backup skips any folder called `backups`, so the copy of a
    single write never travels in the copy of everything, and neither one grows by the other.
    """
    return Path(data_dir) / "backups" / BEFORE_WRITE_DIR


def copy_before_write(path, data_dir) -> dict | None:
    """Copy a file that is about to be replaced, once per distinct content.

    A write over a file is the moment the content it held is gone. This copies that content,
    before the write, into `backups/before-write/` named with the moment and the content's own
    sha256 - and skips the copy when that exact content is already there, so a setting saved ten
    times in a day is kept once. Nothing in this folder is ever deleted, which is the same rule
    the backups themselves keep.

    A file that does not exist yet has nothing to keep, and returns None: a first write is not a
    replacement.
    """
    path = Path(path)
    if not path.is_file():
        return None
    digest = _sha256(path)
    short = digest[:8]
    folder = before_write_root(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    for existing in sorted(folder.iterdir()):
        if existing.is_file() and f"-{short}-" in existing.name and _sha256(existing) == digest:
            return {"kept": existing.name, "copied": False, "sha256": digest}
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    target = folder / f"{stamp}-{short}-{path.name}.bak"
    suffix = 2
    while target.exists():
        target = folder / f"{stamp}-{short}-{suffix}-{path.name}.bak"
        suffix += 1
    shutil.copy2(path, target)
    if _sha256(target) != digest:
        raise BackupError(f"the copy of {path.name} does not match the file it copied")
    return {"kept": target.name, "copied": True, "sha256": digest,
            "bytes": target.stat().st_size}


def read_manifest(backup_dir) -> dict:
    path = Path(backup_dir) / MANIFEST
    if not path.is_file():
        raise BackupError(f"there is no {MANIFEST} in {backup_dir}; this folder is not a backup")
    return json.loads(path.read_text(encoding="utf-8"))


def verify(backup_dir, key_file=None) -> dict:
    """Recompute every fingerprint in the manifest. A backup that fails this is not restorable."""
    backup_dir = Path(backup_dir)
    manifest = read_manifest(backup_dir)
    missing, mismatched, rows = [], [], 0
    for row in manifest.get("files") or []:
        target = backup_dir / FILES / row["path"]
        rows += 1
        if not target.is_file():
            missing.append(row["path"])
            continue
        size = target.stat().st_size
        digest = _sha256(target)
        if size != row["bytes"] or digest != row["sha256"]:
            mismatched.append({"path": row["path"], "expected_bytes": row["bytes"],
                               "bytes": size, "expected_sha256": row["sha256"], "sha256": digest})
    secrets_state = {"container": None, "readable": None, "count": 0}
    secrets_row = manifest.get("secrets") or {}
    if secrets_row.get("container"):
        container = backup_dir / secrets_row["container"]
        secrets_state.update({"container": secrets_row["container"],
                              "count": secrets_row.get("count", 0)})
        if not container.is_file():
            secrets_state["readable"] = False
            missing.append(secrets_row["container"])
        else:
            key_path = Path(key_file) if key_file else Path(secrets_row.get("key_file") or "")
            if not key_path or not key_path.is_file():
                secrets_state["readable"] = None  # the key is elsewhere: not measured, not a pass
            else:
                try:
                    with zipfile.ZipFile(io.BytesIO(_unseal(key_path.read_bytes(),
                                                           container.read_bytes()))) as bundle:
                        names = bundle.namelist()
                    secrets_state["readable"] = len(names) == secrets_state["count"]
                except (BackupError, zipfile.BadZipFile):
                    secrets_state["readable"] = False
    ok = not missing and not mismatched and secrets_state["readable"] is not False
    return {"ok": ok, "folder": backup_dir.name, "files": rows, "missing": missing,
            "mismatched": mismatched, "secrets": secrets_state,
            "file_bytes": manifest.get("file_bytes", 0)}


def restore(backup_dir, data_dir, key_file=None, now=None, pre_root=None) -> dict:
    """Put a backup back, after copying what is there now, and prove every file's fingerprint."""
    backup_dir, data_dir = Path(backup_dir), Path(data_dir)
    check = verify(backup_dir, key_file=key_file)
    if not check["ok"]:
        raise BackupError(
            "the backup did not verify, so nothing was written: "
            f"{len(check['missing'])} missing and {len(check['mismatched'])} changed")
    data_dir.mkdir(parents=True, exist_ok=True)
    # A write is preceded by a copy: the state being replaced is itself worth keeping.
    pre_root = Path(pre_root) if pre_root else data_dir.parent / "pre-restore-backups"
    before = create(data_dir, pre_root, key_file=key_file, now=now,
                    note=f"the data folder as it was before restoring {backup_dir.name}")

    manifest = read_manifest(backup_dir)
    written, bad = [], []
    for row in manifest.get("files") or []:
        source = backup_dir / FILES / row["path"]
        target = data_dir / row["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        digest = _sha256(target)
        if digest != row["sha256"]:
            bad.append({"path": row["path"], "expected_sha256": row["sha256"], "sha256": digest})
        else:
            written.append(row["path"])
    restored_secrets = 0
    secrets_row = manifest.get("secrets") or {}
    if secrets_row.get("container"):
        key_path = Path(key_file) if key_file else Path(secrets_row.get("key_file") or "")
        if not key_path.is_file():
            raise BackupError(
                f"the backup holds {secrets_row.get('count')} secret file(s) and the key that "
                f"opens them is not at {key_path}; the files were restored and the keys were not")
        with zipfile.ZipFile(io.BytesIO(_unseal(key_path.read_bytes(),
                                                (backup_dir / secrets_row["container"]).read_bytes()))) as bundle:
            for name in bundle.namelist():
                target = data_dir / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(bundle.read(name))
                restored_secrets += 1
    if bad:
        raise BackupError(f"{len(bad)} file(s) did not come back with the fingerprint the backup "
                          f"recorded: {bad[:3]}")
    return {"restored": len(written), "secrets": restored_secrets, "before": before["folder"],
            "folder": backup_dir.name, "file_bytes": manifest.get("file_bytes", 0)}


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="continuum_mcp.backup",
                                     description="Copy the app's data, check the copy, put it back.")
    sub = parser.add_subparsers(dest="command", required=True)
    make = sub.add_parser("create", help="write one backup")
    make.add_argument("--data", required=True)
    make.add_argument("--out", required=True)
    make.add_argument("--key-file")
    check = sub.add_parser("verify", help="recompute every fingerprint in a backup")
    check.add_argument("--backup", required=True)
    check.add_argument("--key-file")
    put = sub.add_parser("restore", help="put a backup back, after copying what is there")
    put.add_argument("--backup", required=True)
    put.add_argument("--data", required=True)
    put.add_argument("--key-file")
    args = parser.parse_args(argv)
    if args.command == "create":
        report = create(args.data, args.out, key_file=args.key_file)
        print(json.dumps({k: report[k] for k in ("folder", "file_count", "file_bytes", "seconds")},
                         ensure_ascii=False))
    elif args.command == "verify":
        report = verify(args.backup, key_file=args.key_file)
        print(json.dumps(report, ensure_ascii=False)[:2000])
    else:
        report = restore(args.backup, args.data, key_file=args.key_file)
        print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
