#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Write `docs/RVT-VENDOR-PROOF.md` from a proof run and from `WHEELS.json`.

    cd engine
    sh tools/prove-vendored-rvt.sh /path/to/a/real/file.rvt > /tmp/proof-run.txt
    python3 tools/write-vendor-proof.py /tmp/proof-run.txt

Every number in the page is parsed out of the run's own output or out of `WHEELS.json`: the
wheel sizes and hashes, the built package's size, the share of it the reader is, the unpacked
extension's size, the read's seconds. Nothing is typed, so a re-run that changes a number
changes the page, and `tests/test_vendored_rvt.py` fails if the page and the manifest disagree.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "continuum_mcp" / "_vendor" / "wheels" / "WHEELS.json"
OUT = ROOT / "docs" / "RVT-VENDOR-PROOF.md"


def _one(pattern: str, text: str, what: str) -> str:
    found = re.search(pattern, text, re.M)
    if not found:
        raise SystemExit(f"the run's output has no {what}: the proof did not get that far, and a "
                         f"page written from it would state a number nobody measured")
    return found.group(1)


def main(argv: list) -> int:
    if len(argv) != 2:
        raise SystemExit("usage: write-vendor-proof.py <the proof run's output>")
    run = Path(argv[1]).read_text(encoding="utf-8")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    wheels = manifest["wheels"]
    total = sum(w["bytes"] for w in wheels)

    commit = _one(r"\n(\w{40})\n", run, "commit")
    built = int(_one(r"built package\s+([\d,]+) bytes", run, "built package size").replace(",", ""))
    share = _one(r"share of the build\s+([\d.]+)%", run, "reader share")
    seconds = _one(r"seconds\s+([\d.]+)", run, "read time")
    counts = _one(r"counts\s+(\{[^\n]+\})", run, "counts")
    gate = _one(r"gate\s+(\w+)", run, "gate")
    headline = _one(r"headline\s+(.+)", run, "headline")
    sample = _one(r"sample: (\S+)", run, "sample path")
    sample_sha = _one(r"^([0-9a-f]{64})  \S*\n?\$ stat", run, "sample sha256")
    unpacked = re.findall(r"unpacked runtime\s+(\S+)\s+([\d,]+) bytes\s+\(from (\S+)\)", run)
    platform_line = _one(r"^platform: (.+?)  \(the package ships win_amd64\)$", run, "platform line")
    reader = json.loads(_one(r"reader\s+(\{.*\})", run, "reader block"))
    windows_run = platform_line.lower().startswith("windows")

    lines = []
    w = lines.append
    w("# The .rvt reader travels inside the package")
    w("")
    w("The `.rvt` reader is `rvt` 0.30.0, a compiled extension (Rust, Apache-2.0,")
    w("https://github.com/DrunkOnJava/rvt-rs). A compiled extension cannot be installed on the")
    w("machine that has to read the file: that needs a network and a package index. So the wheel")
    w("ships inside the engine, in `continuum_mcp/_vendor/wheels/`, and")
    w("`continuum_mcp/_vendor/revit_wheel.py` verifies it, unpacks it once into the user's cache")
    w("and imports it from there. Nothing is pip-installed at run time, and no read depends on a")
    w("network.")
    w("")
    w("**One platform: `win_amd64`.** That is the platform the app ships to. Linux runs the same")
    w("engine (CI, APS Design Automation) but has a network, so it installs the same version from")
    w("`requirements-optional.txt` instead of carrying a wheel no shipping user would load.")
    w("")
    w("`tools/vendor-rvt-wheel.py` is the command that puts the wheels there and writes")
    w("`WHEELS.json`; it records two hashes per wheel, the one computed from the saved bytes and")
    w("the one PyPI published, and fails when they disagree.")
    w("")
    w("## What is in the tree")
    w("")
    w("| platform | wheel | bytes | sha256 |")
    w("|---|---|---|---|")
    for wheel in wheels:
        w(f"| {wheel['platform']} | `{wheel['filename']}` | {wheel['bytes']:,} | `{wheel['sha256']}` |")
    w("")
    w(f"`wheel_count` {manifest['wheel_count']}. `tests/test_vendored_rvt.py` re-hashes the file from")
    w("disk and fails if either byte count or hash differs from this table.")
    w("")
    w("## What it costs")
    w("")
    w(f"- **{total:,} bytes** ({total / 1048576:.2f} MiB) of wheels in the repository and in the")
    w("  installer payload.")
    w(f"- The built engine wheel is {built:,} bytes, of which {share}% is the reader: everything")
    w("  else the engine contains compresses to about "
      f"{(built - total) / 1024:.0f} KB.")
    w("- At run time exactly one wheel is unpacked, once, into")
    w("  `%LOCALAPPDATA%\\Continuum\\vendor\\rvt\\0.30.0-<hash>` on Windows (or")
    w("  `$XDG_CACHE_HOME/continuum/vendor/...` elsewhere) and reused by every later read:")
    for name, size, source in unpacked:
        w(f"  `{name}` {size} bytes (from `{source}`).")
    w("- A Linux machine installs the same version from `requirements-optional.txt` instead of")
    w("  carrying a second wheel: that is what CI does, and it is why the payload is one wheel.")
    w("")
    w("## How the proof runs")
    w("")
    w("    cd engine")
    w("    sh tools/prove-vendored-rvt.sh /path/to/a/real/file.rvt")
    w("")
    w("It builds the engine the way it ships, installs that build into a fresh virtual environment")
    w("with `--no-index`, proves `import rvt` fails there, proves the network is unreachable from")
    w("inside `unshare -rn`, and then reads a real Revit file through `read_drawing()`.")
    w("")
    w("## The run recorded here")
    w("")
    w(f"- platform `{platform_line}`")
    w(f"- reader `{reader.get('source')}`" + (f" (`{reader.get('wheel')}`)" if reader.get("wheel") else ""))
    w(f"- commit `{commit}`")
    w(f"- sample `{sample}`, sha256 `{sample_sha}`")
    w(f"- read `{seconds}` s, gate `{gate}`")
    w(f"- counts `{counts}`")
    w(f"- headline: {headline}")
    w("")
    w("```")
    w(run.strip())
    w("```")
    w("")
    w("## What this does not prove")
    w("")
    if windows_run:
        w("- **Linux is not measured here.** The run above is Windows, the platform the package")
        w("  ships to. Linux runs the engine in CI and installs the reader from")
        w("  `requirements-optional.txt`; that path is not what this page measured.")
    else:
        w("- **The bundled wheel was not the reader in this run.** This package carries `win_amd64`")
        w("  only, and this run is on another platform, so the read above came from the package")
        w("  installed from `requirements-optional.txt` - the path CI uses, not the path a user")
        w("  takes. The bundled wheel itself is measured by the `prove-vendored-rvt` job on")
        w("  `windows-latest` in `.github/workflows/build-windows.yml`, which writes this page from")
        w("  its own run; until that job has run, this page does not claim the bundled wheel was read.")
    w("- **A platform this package does not carry is refused, not guessed.** `linux x86_64` raises")
    w("  `RvtWheelMissing`, naming the platform and saying where the Linux reader comes from.")
    w("")
    w("## What the Windows job proves, and what it does not")
    w("")
    w("`.github/workflows/prove-vendored-rvt.yml` runs `tools/prove-vendored-wheel-load.py` on")
    w("`windows-latest`. It needs no Revit file, and it proves the part that only breaks on the")
    w("shipping platform: the package's own wheel unpacks into the vendor cache and its `.pyd`")
    w("loads, with `import rvt` failing before the package is asked and the network closed.")
    w("")
    w("It does not prove a read on Windows. That needs a Revit file, the sample models are")
    w("Autodesk's and are not in this public repository, so a read on Windows stays a named gap")
    w("until a file whose licence allows it is found or the check runs on a machine that has the")
    w("owner's own models. Loading the wheel and reading a file are two different claims and this")
    w("page keeps them apart.")
    w("")
    w("## What the read refuses, and what it names")
    w("")
    w("| state | what happens |")
    w("|---|---|")
    w("| the wheel is not in the tree | `RvtWheelMissing`: \"the package carries no wheel manifest...\" |")
    w("| the wheel's bytes changed | `RvtWheelCorrupt`: names both hashes and both sizes, before any import |")
    w("| no wheel for this platform | `RvtWheelMissing`: names the platform and the ones that ship |")
    w("| the wheel is unusable but `rvt` is installed | the installed package is used, and `reader.source` says so, with the reason the wheel was not |")
    w("")
    w("The worker's record carries `reader.source`, `reader.wheel`, `reader.wheel_sha256` and")
    w("`reader.unpacked_to`, so a manifest says which reader read the file and where it came from.")
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{OUT}: {len(lines)} lines from {argv[1]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
