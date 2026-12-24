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
    w(f"`wheel_count` {manifest['wheel_count']}: the app is Windows x64, and the same engine runs on")
    w("Linux x86-64 in CI and in APS Design Automation, so both are carried. `tests/test_vendored_rvt.py`")
    w("re-hashes both files from disk and fails if either byte count or hash differs from this table.")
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
    w(f"- If only the Windows wheel is wanted, dropping the Linux one halves the payload by")
    w(f"  {[w['bytes'] for w in wheels if w['platform'] != 'win_amd64'][0]:,} bytes; it is carried")
    w("  because the engine also runs on Linux.")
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
    w("- **The Windows wheel was not executed here.** This machine is Linux, so the read above ran")
    w("  on the manylinux wheel. The Windows wheel is the one the app ships: its bytes are the bytes")
    w("  PyPI published (re-hashed by the test), it holds the `.pyd` listed above, and the loader")
    w("  selects it by platform - `platform_key()` is tested for `win32/AMD64`. The one thing that")
    w("  cannot be done from here is a read on Windows itself.")
    w("- **A platform this package does not carry is refused, not guessed.** `darwin arm64` raises")
    w("  `RvtWheelMissing`, naming the platform and the two that ship.")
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
