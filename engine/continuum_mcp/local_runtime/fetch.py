"""Downloading and unpacking, with the only two checks that matter: size and sha256.

The failure this prevents: a download that half-succeeds, is resumed at the wrong
offset, or is replaced upstream, and then gets loaded as a model. Every artefact is
written to a `.part` file, hashed as it is written, and only takes its real name
when the hash is the one the manifest pinned. A mismatch deletes the partial file
and refuses - it never "retries with whatever arrived".
"""
from __future__ import annotations

import hashlib
import os
import shutil
import tarfile
import zipfile
from pathlib import Path

CHUNK = 1 << 20


class ArtefactError(RuntimeError):
    """A download or an unpack that cannot be trusted, with the sentence that says why."""


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def download(url: str, dest: Path, *, expected_bytes: int, expected_sha256: str,
             progress=None, timeout: float = 60.0) -> Path:
    """Fetch one file to `dest`, resuming a `.part`, and refuse anything not pinned.

    `progress` is called as progress(received_bytes, total_bytes) often enough to
    drive a line of text: at most once per MiB, which is a line that moves on any
    connection the row can still be said to be alive on. It used to be every 8 MiB,
    and on a slow line that is minutes of silence - a screen watching the counter
    cannot tell that from a download that died.
    """
    import httpx

    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        if dest.stat().st_size == expected_bytes and sha256_of(dest) == expected_sha256:
            return dest
        # An existing file that is not the pinned one is not reused and not silently
        # kept: it is moved aside so a half-download from an interrupted run cannot
        # pass for the real thing later.
        dest.replace(dest.with_suffix(dest.suffix + ".rejected"))
    part = dest.with_suffix(dest.suffix + ".part")
    have = part.stat().st_size if part.exists() else 0
    if have > expected_bytes:
        part.unlink()
        have = 0
    headers = {"Range": f"bytes={have}-"} if have else {}
    reported = -1
    with httpx.Client(follow_redirects=True, timeout=timeout) as client:
        with client.stream("GET", url, headers=headers) as response:
            if response.status_code == 416 and have:
                # The server thinks we already have it all; the hash below decides.
                pass
            elif response.status_code >= 400:
                raise ArtefactError(f"download failed: HTTP {response.status_code} from {url}")
            else:
                if have and response.status_code != 206:
                    have = 0  # the server ignored the range: start clean rather than append twice
                total = expected_bytes
                with open(part, "ab" if have else "wb") as handle:
                    received = have
                    for block in response.iter_bytes(CHUNK):
                        handle.write(block)
                        received += len(block)
                        if progress is not None and (received - reported >= CHUNK or received >= total):
                            reported = received
                            progress(received, total)
    size = part.stat().st_size
    if size != expected_bytes:
        part.unlink(missing_ok=True)
        raise ArtefactError(f"{dest.name}: got {size} bytes, the manifest pins {expected_bytes}")
    actual = sha256_of(part)
    if actual != expected_sha256:
        part.unlink(missing_ok=True)
        raise ArtefactError(f"{dest.name}: sha256 {actual} is not the pinned {expected_sha256}")
    os.replace(part, dest)
    return dest


def _safe_members(archive: zipfile.ZipFile | tarfile.TarFile) -> list:
    """Members with no absolute path and no `..`: an archive may not write outside its folder."""
    out = []
    for member in archive.getmembers() if isinstance(archive, tarfile.TarFile) else archive.infolist():
        name = (getattr(member, "name", None) or getattr(member, "filename", "")).replace("\\", "/")
        if name.startswith("/") or ".." in Path(name).parts:
            raise ArtefactError(f"archive member escapes the target directory: {name}")
        out.append(member)
    return out


def extract(archive_path: Path, dest_dir: Path, *, binary_name: str) -> Path:
    """Unpack `archive_path` into `dest_dir` and return the path of `binary_name` inside it."""
    archive_path, dest_dir = Path(archive_path), Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    if archive_path.suffix.lower() == ".zip":
        with zipfile.ZipFile(archive_path) as archive:
            for member in _safe_members(archive):
                archive.extract(member, dest_dir)
    elif archive_path.name.endswith(".tar.gz") or archive_path.suffix.lower() in (".tgz", ".tar"):
        with tarfile.open(archive_path) as archive:
            for member in _safe_members(archive):
                if member.isdir() or member.isfile() or member.issym() or member.islnk():
                    try:
                        archive.extract(member, dest_dir, filter="data")
                    except TypeError:
                        # A Python older than the backported filter parameter. The members were
                        # already checked for absolute paths and "..", so the extraction is still
                        # confined to dest_dir; this only drops tarfile's extra filter.
                        archive.extract(member, dest_dir)
    else:
        raise ArtefactError(f"unknown archive type: {archive_path.name}")
    found = sorted(dest_dir.rglob(binary_name))
    if not found:
        raise ArtefactError(f"{archive_path.name} carries no {binary_name}")
    binary = found[0]
    if os.name == "posix":
        binary.chmod(binary.stat().st_mode | 0o111)
    return binary


def remove_tree(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
