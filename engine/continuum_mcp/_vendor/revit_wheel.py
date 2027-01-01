# SPDX-License-Identifier: GPL-3.0-or-later
"""The `rvt` wheel that ships inside the package: verified, unpacked once, imported.

A compiled reader cannot be installed on the machine it has to read on: that needs a network
and a wheel cache, and the machine this app runs on may have neither. So the wheel travels in
`wheels/`, `WHEELS.json` records its bytes, and this module does three things in order:

1. pick the wheel for this platform from the manifest (`win_amd64` or `manylinux_x86_64`);
2. check its SHA-256 against the manifest before a single byte of it is used, and unpack it
   into a cache directory keyed by that hash - a second read reuses it, a changed wheel
   cannot be mistaken for the old one;
3. import it from the unpacked directory. A wheel is a zip and CPython cannot import an
   extension module from inside a zip, so unpacking is not a convenience, it is the
   mechanism.

What is refused, by name:

    RvtWheelMissing   no wheel ships for this platform, or the manifest is not in the tree
    RvtWheelCorrupt   the wheel's bytes are not the bytes the manifest recorded

Both are states the caller names in its own record. Neither is a traceback, and neither is a
silent fall back to whatever `rvt` happens to be installed on the machine: `load()` returns
where the module came from, so a read says whether it used the bundled wheel or an installed
package.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import platform
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

WHEEL_DIR = Path(__file__).resolve().with_name("wheels")
MANIFEST = WHEEL_DIR / "WHEELS.json"

#: The platforms this package carries a wheel for, and the platform field in the wheel
#: filename each one means. A platform that is not here is refused by name. The package ships
#: to Windows; on Linux (CI, APS) `rvt` is installed from `requirements-optional.txt`, and
#: `load()` falls back to it and says so in the record.
PLATFORM_TAGS = {
    "win_amd64": "win_amd64",
}


class RvtWheelMissing(RuntimeError):
    """No usable `rvt` wheel for this platform, or none in the tree. A state, not a crash."""

    code = "rvt_wheel_missing"


class RvtWheelCorrupt(RuntimeError):
    """The wheel on disk is not the wheel the manifest recorded."""

    code = "rvt_wheel_corrupt"


def manifest() -> dict:
    """`WHEELS.json`, read from the package. Missing is a named state, not an empty dict."""
    try:
        return json.loads(MANIFEST.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RvtWheelMissing(f"the package carries no wheel manifest at {MANIFEST.name}: the "
                              f".rvt reader cannot be imported on a machine with no network") from exc
    except (OSError, ValueError) as exc:
        raise RvtWheelCorrupt(f"{MANIFEST.name} is not readable as a wheel manifest: "
                              f"{type(exc).__name__}: {exc}") from exc


def platform_key(system: str | None = None, machine: str | None = None) -> str:
    """This platform's key in `PLATFORM_TAGS`, or a refusal that names what it is."""
    system = (system or sys.platform).lower()
    machine = (machine or platform.machine()).lower()
    key = None
    if system == "win32" and machine in ("amd64", "x86_64"):
        key = "win_amd64"
    elif system.startswith("linux") and machine in ("x86_64", "amd64"):
        # The platform is known and the package deliberately does not carry it: PLATFORM_TAGS
        # is the only thing that decides what ships.
        #
        # Why there is no Linux wheel, measured rather than assumed (1 January 2027, a 1,992 MB
        # Linux x86_64 machine, Rust 1.101.0): rvt-rs 0.31.0 is published as a Cargo source
        # archive, and building the `rvt` crate from it was killed by the kernel at every
        # profile tried - release with LTO off and 4 codegen units, release with 2, and the
        # dev profile with -j1 and 16 codegen units (33 s in, `signal: 9, SIGKILL`, on
        # `rustc --crate-name rvt`). The crate does not fit in this machine's memory, so
        # "build it from source" is not a route on a box like this one, and the refusal below
        # is the honest answer: the wheel that ships is win_amd64, and a Linux install needs
        # either a machine with more memory to build on or a prebuilt manylinux wheel.
        key = "manylinux_x86_64"
    if key is not None and key in PLATFORM_TAGS:
        return key
    raise RvtWheelMissing(
        f"no rvt wheel ships for {system} {machine}: this package carries "
        f"{', '.join(sorted(PLATFORM_TAGS))} only, because that is the platform the app ships "
        f"to. On a Linux machine the reader is installed from requirements-optional.txt, and "
        f"`load()` uses it when it is there. Building it from source was tried and the `rvt` "
        f"crate was killed by the kernel on a 1,992 MB machine at every profile, so a Linux "
        f"install needs a machine with more memory to build on or a prebuilt wheel")


def wheel_for(key: str | None = None) -> dict:
    """The manifest entry for this platform, checked for existence on disk."""
    key = key or platform_key()
    for wheel in manifest().get("wheels") or []:
        if wheel.get("platform") == key:
            path = WHEEL_DIR / wheel["filename"]
            if not path.exists():
                raise RvtWheelMissing(f"the manifest lists {wheel['filename']} for {key} but the "
                                      f"file is not in the package ({WHEEL_DIR.name}/)")
            return wheel
    raise RvtWheelMissing(f"the manifest lists no wheel for {key}; it lists "
                          f"{', '.join(w.get('platform', '?') for w in manifest().get('wheels') or [])}")


def verify(wheel: dict) -> Path:
    """The wheel's path, after its bytes match the manifest. Raises `RvtWheelCorrupt`."""
    path = WHEEL_DIR / wheel["filename"]
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != wheel["sha256"] or len(data) != wheel["bytes"]:
        raise RvtWheelCorrupt(f"{wheel['filename']}: the manifest records {wheel['bytes']} bytes "
                              f"sha256 {wheel['sha256'][:16]}, the file is {len(data)} bytes "
                              f"sha256 {digest[:16]}")
    return path


def cache_root() -> Path:
    """Where an unpacked wheel lives between runs: the user's cache, never the package tree.

    A program installed under Program Files cannot write beside itself, and the engine is
    run as the user, so the unpacked extension goes where that user can write.
    """
    override = os.environ.get("CONTINUUM_VENDOR_CACHE")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "Continuum" / "vendor"
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "continuum" / "vendor"


def extract(wheel: dict) -> Path:
    """Unpack a verified wheel once, into `<cache>/rvt/<version>-<hash>`, and return the dir.

    The directory is built under a temporary name and renamed into place, so a process that
    dies mid-unpack leaves no half-populated import path; a completed directory carries a
    `.complete` file naming the hash it was built from, so a wheel that changes under the same
    version (a rebuild) gets a new directory instead of a mix of old and new files.
    """
    path = verify(wheel)
    target = cache_root() / manifest()["package"] / f"{manifest()['version']}-{wheel['sha256'][:12]}"
    marker = target / ".complete"
    if marker.exists() and marker.read_text(encoding="utf-8").strip() == wheel["sha256"]:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=target.name + ".", dir=str(target.parent)))
    try:
        with zipfile.ZipFile(path) as archive:
            archive.extractall(staging)
        (staging / ".complete").write_text(wheel["sha256"] + "\n", encoding="utf-8")
        try:
            os.replace(staging, target)
        except OSError:
            # Another process finished first, or the directory is there but incomplete.
            if not (target / ".complete").exists():
                shutil.rmtree(target, ignore_errors=True)
                os.replace(staging, target)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    return target


def installed_version() -> str | None:
    """The version of an `rvt` already importable on this machine, or None.

    Only asked when the bundled wheel cannot be used, so a build that ships the wheel never
    depends on what else is installed.
    """
    import importlib.util
    try:
        spec = importlib.util.find_spec("rvt")
    except (ImportError, ValueError):
        return None
    if spec is None:
        return None
    module = importlib.import_module("rvt")
    return str(getattr(module, "__version__", "") or "")


def load() -> tuple[object, dict]:
    """The `rvt` module and where it came from: `(module, {"source": ..., ...})`.

    The bundled wheel is the route. An installed package is used only when the wheel for this
    platform is missing or its bytes are wrong, and the record says which happened and why, so
    a machine running the wrong reader is a fact in the manifest rather than a mystery.
    """
    if "rvt" in sys.modules:
        module = sys.modules["rvt"]
        return module, {"source": "already imported",
                        "version": str(getattr(module, "__version__", "") or "")}
    problem = None
    try:
        wheel = wheel_for()
        root = extract(wheel)
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        module = importlib.import_module("rvt")
        version = str(getattr(module, "__version__", "") or "")
        if version != manifest()["version"]:
            raise RvtWheelCorrupt(f"the unpacked wheel reports rvt {version!r}, the manifest "
                                  f"records {manifest()['version']!r}")
        return module, {"source": "bundled wheel", "filename": wheel["filename"],
                        "sha256": wheel["sha256"], "version": version,
                        "unpacked_to": str(root)}
    except (RvtWheelMissing, RvtWheelCorrupt) as exc:
        problem = exc
    version = installed_version()
    if version:
        return importlib.import_module("rvt"), {
            "source": f"installed package (the bundled wheel was not usable: {problem})",
            "version": version}
    raise RvtWheelMissing(f"{problem}; and no rvt package is installed on this machine")
