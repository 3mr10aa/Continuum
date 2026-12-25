#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Put the `rvt` wheel inside the package, and write down what was put there.

    cd engine
    python3 tools/vendor-rvt-wheel.py                 # the pinned version, the shipped platforms
    python3 tools/vendor-rvt-wheel.py --check         # verify what is there, download nothing

Why a wheel in the tree and not a line in the lock: a lock line is an instruction to pip, and
pip needs a network. A clean machine with no network has to read a Revit file, so the wheel
travels inside the package and `continuum_mcp/_vendor/revit_wheel.py` imports it.

One platform only - `win_amd64`. The package ships to Windows; Linux runs the engine in CI,
where pip can fetch the same version from `requirements-optional.txt`.

Two hashes are written for every wheel, and they are not the same number:

    sha256        computed here from the bytes that were saved
    pypi_sha256   what PyPI published for that file

The tool fails when they disagree, so the file in the tree is the file PyPI published and not
a truncated download. `tests/test_vendored_rvt.py` recomputes the first one from the bytes on
disk, so a wheel edited in the tree is a failing test and not a surprise at a customer's desk.

`--check` is what the build and the test both call: it downloads nothing and only re-hashes
what is there against WHEELS.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "continuum_mcp" / "_vendor" / "wheels"
MANIFEST = OUT / "WHEELS.json"

#: The package, the version, and the one platform the package ships for: the app is Windows
#: x64. Linux is not a shipping platform for the engine payload - CI has a network and
#: installs `rvt` from `requirements-optional.txt`, and the APS engines are Windows - so a
#: Linux wheel in the package would be 7,981,206 bytes for no user.
PACKAGE = "rvt"
VERSION = "0.30.0"
PLATFORMS = {
    "win_amd64": "win_amd64",
}
API = "https://pypi.org/pypi/{package}/{version}/json"


def _get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=120) as response:
        return response.read()


def _select(files: list, tag: str) -> dict:
    """The one wheel for a platform tag, by the wheel filename's own platform field."""
    matches = [f for f in files
               if f["filename"].endswith(".whl") and f["filename"].split("-")[-1].startswith(tag)]
    if len(matches) != 1:
        raise SystemExit(f"expected exactly one wheel for {tag!r}, found {len(matches)}: "
                         f"{[m['filename'] for m in matches]}")
    return matches[0]


def write(version: str = VERSION) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    payload = json.loads(_get(API.format(package=PACKAGE, version=version)).decode("utf-8"))
    wheels = []
    for platform, tag in PLATFORMS.items():
        file = _select(payload["urls"], tag)
        target = OUT / file["filename"]
        if not target.exists() or hashlib.sha256(target.read_bytes()).hexdigest() != file["digests"]["sha256"]:
            target.write_bytes(_get(file["url"]))
        data = target.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest != file["digests"]["sha256"]:
            raise SystemExit(f"{file['filename']}: PyPI published {file['digests']['sha256']}, "
                             f"these bytes are {digest}")
        wheels.append({"platform": platform, "filename": file["filename"], "bytes": len(data),
                       "sha256": digest, "pypi_sha256": file["digests"]["sha256"],
                       "url": file["url"], "upload_time": file["upload_time_iso_8601"]})
        print(f"{platform:20} {file['filename']}  {len(data):,} bytes  {digest[:16]}")
    manifest = {"package": PACKAGE, "version": version, "wheel_count": len(wheels),
                "licence": "Apache-2.0", "project": "https://github.com/DrunkOnJava/rvt-rs",
                "source": API.format(package=PACKAGE, version=version),
                "recorded_by": "tools/vendor-rvt-wheel.py", "wheels": wheels}
    MANIFEST.write_text(json.dumps(manifest, indent=1, sort_keys=False) + "\n", encoding="utf-8")
    print(f"wheel_count {len(wheels)}, total {sum(w['bytes'] for w in wheels):,} bytes -> "
          f"{MANIFEST.relative_to(ROOT)}")
    return manifest


def check() -> int:
    """Re-hash every wheel named in the manifest. Exit 1 on a missing file or a changed byte."""
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    bad = 0
    for wheel in manifest["wheels"]:
        path = OUT / wheel["filename"]
        if not path.exists():
            print(f"MISSING {wheel['filename']}")
            bad += 1
            continue
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        ok = digest == wheel["sha256"] and len(data) == wheel["bytes"]
        print(f"{'ok' if ok else 'CHANGED'} {wheel['platform']:20} {wheel['filename']} "
              f"{len(data):,} bytes {digest[:16]}")
        bad += 0 if ok else 1
    if manifest.get("wheel_count") != len(manifest["wheels"]):
        print(f"wheel_count says {manifest.get('wheel_count')}, the list has {len(manifest['wheels'])}")
        bad += 1
    return 1 if bad else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default=VERSION)
    parser.add_argument("--check", action="store_true", help="verify the wheels already in the tree")
    args = parser.parse_args()
    if args.check:
        return check()
    write(args.version)
    return check()


if __name__ == "__main__":
    sys.exit(main())
