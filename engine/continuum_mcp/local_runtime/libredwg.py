# SPDX-License-Identifier: GPL-3.0-or-later
# UNUSED — superseded by ci/drawings/manifest.json. Do not update; do not import.
#
# 28 December 2026: the payload's DWG converter is pinned in ci/drawings/manifest.json
# (`converter`: version, archive, hash of every file) and assembled by step 28 of the build, and
# the reader finds it at `dwg\dwg2dxf.exe` through `dxf_reader._converter()` and
# `reader.drawing.converter()`. Nothing imports this module. It stays for the record - it is the
# downloader that came first - and it says 0.13.4 while the payload ships 0.15.9622, which is
# exactly why it may not be updated and why tools/check-licences.py fails the build if a second
# version is written anywhere without this header.
"""LibreDWG, shipped as three programs and never as a library.

The licence reason is stated here, where the code is, because it decides the shape of
everything in this file. LibreDWG is GPL-3.0-or-later. This product is GPL-3.0-or-later
too, so the two are compatible either way - but the boundary is still a process, not a
link: `dwg2dxf.exe`, `dwgread.exe` and `dwg2SVG.exe` are executed, exactly the way
`llama-server.exe` already is. Nothing here imports `libredwg-0.dll` and nothing may:
one import would turn a question that is settled into a question that is not.

What this fixes, in the person's terms: today a DWG on a machine without LibreDWG on
PATH gets a refusal, because `dxf_reader._dwg_to_dxf` only ever looked at PATH. The
archive below is the reader the product can carry itself, pinned by size and hash like
every other artefact in this runtime.

The archive is the upstream release's own Windows build. Its sha256 was checked against
the hash LibreDWG publishes in the release notes for 0.13.4, and the two agree:
`cb46bce034296e91cb1a982cd53ec1928b11f4f7f70512dd21513a27959688b5`.
"""
from __future__ import annotations

from pathlib import Path

from .fetch import ArtefactError, download, extract

LIBREDWG_VERSION = "0.13.4"
LIBREDWG_RELEASE = "https://github.com/LibreDWG/libredwg/releases/download/{version}/{asset}"

#: One entry per platform the product runs on. Windows is the only one pinned today:
#: the Linux build is not what the product ships, and an unpinned entry would be a
#: download nobody verified.
LIBREDWG_ASSETS: dict[str, dict] = {
    "windows-x86_64": {
        "asset": "libredwg-0.13.4-win64.zip",
        "bytes": 13793676,
        "sha256": "cb46bce034296e91cb1a982cd53ec1928b11f4f7f70512dd21513a27959688b5",
        "programs": {
            "dwg2dxf": "dwg2dxf.exe",
            "dwgread": "dwgread.exe",
            "dwg2svg": "dwg2SVG.exe",
        },
        # The programs need the DLL beside them; extraction keeps the archive's own
        # layout, so the search is by name under the tools directory, never by a
        # hard-coded subdirectory the next release may rename.
        "required": ("dwg2dxf.exe", "libredwg-0.dll"),
    },
}

#: The one program the drawing reader calls today. `dwgread` (JSON output) and
#: `dwg2SVG` (vector 2D) are carried in the same archive and land in the same
#: directory; they are not called by any code path yet.
DEFAULT_PROGRAM = "dwg2dxf"


def platform_key() -> str:
    """The same key `manifest.platform_key` uses, so one platform string serves both."""
    import platform

    system = platform.system().lower()
    machine = platform.machine().lower()
    if machine in ("amd64", "x86_64"):
        machine = "x86_64"
    elif machine in ("arm64", "aarch64"):
        machine = "arm64"
    return f"{system}-{machine}"


def asset_for_this_platform() -> dict | None:
    return LIBREDWG_ASSETS.get(platform_key())


def svg_of(dwg, out, *, base=None, allow_download: bool = False) -> Path:
    """A DWG drawn as SVG by LibreDWG's own dwg2SVG, with no AutoCAD anywhere.

    This is the second way to get a 2D drawing out of a DWG on a machine that has no
    AutoCAD: the first is the model's own SVG export, which needs the drawing read into
    a model first. A refusal here names the missing program and what still works.
    """
    import subprocess

    have = installed(base) if base is not None else {}
    program = have.get("dwg2svg")
    if not program:
        raise ArtefactError("A DWG drawn as SVG needs LibreDWG's dwg2SVG, which is not installed. "
                            "Read the drawing into a model instead and export model.svg, which "
                            "needs nothing.")
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run([program, str(dwg), str(out)], capture_output=True, text=True, timeout=300)
    if done.returncode != 0 or not out.exists() or out.stat().st_size == 0:
        raise ArtefactError(f"dwg2SVG exited {done.returncode} and wrote "
                            f"{'nothing' if not out.exists() else 'an empty file'}: "
                            f"{(done.stderr or '').strip()[:200]}")
    return out


def tools_dir(base) -> Path:
    return Path(base) / "libredwg"


def installed(base) -> dict[str, str]:
    """The programs already on this machine, by role. Empty means nothing is installed."""
    directory = tools_dir(base)
    found: dict[str, str] = {}
    asset = asset_for_this_platform()
    if asset is None or not directory.is_dir():
        return found
    for role, name in asset["programs"].items():
        matches = sorted(directory.rglob(name))
        if matches:
            found[role] = str(matches[0])
    return found


def ensure(base, *, allow_download: bool, progress=None) -> dict[str, str]:
    """Make the three programs available under `tools_dir(base)` and return their paths.

    Refuses by name when the platform has no pinned build, when downloads are off, and
    when the archive does not hash to the pin - the same three refusals the local model
    runtime gives, because it is the same kind of download.
    """
    asset = asset_for_this_platform()
    if asset is None:
        raise ArtefactError(f"No pinned LibreDWG build for this platform ({platform_key()}).")
    have = installed(base)
    if all(role in have for role in asset["programs"]):
        return have
    if not allow_download:
        raise ArtefactError("LibreDWG is not on this machine and downloads are turned off. "
                            "A DWG then needs LibreDWG's dwg2dxf on PATH, or a drawing saved as DXF.")
    url = LIBREDWG_RELEASE.format(version=LIBREDWG_VERSION, asset=asset["asset"])
    directory = tools_dir(base)
    directory.mkdir(parents=True, exist_ok=True)
    archive = directory / asset["asset"]
    download(url, archive, expected_bytes=asset["bytes"], expected_sha256=asset["sha256"],
             progress=progress)
    try:
        extract(archive, directory, binary_name=asset["required"][0])
    finally:
        archive.unlink(missing_ok=True)
    have = installed(base)
    missing = [name for name in asset["required"] if not list(directory.rglob(name))]
    if missing:
        raise ArtefactError(f"{asset['asset']} did not carry {', '.join(missing)}")
    return have
