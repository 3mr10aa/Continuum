#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Prove that the bundled `rvt` wheel unpacks and imports on THIS platform, with no network.

    python tools/prove-vendored-wheel-load.py

This is the Windows half of the proof, and it needs no Revit file. What a real read proves is
the reader; what this proves is the thing that only breaks on the shipping platform: that the
wheel inside the package unpacks into the user's cache and that its compiled extension loads.

It builds the engine the way it ships, installs that build into a fresh virtual environment
with `--no-index`, shows that `import rvt` fails there (so the reader is not coming from
anywhere else), and then - with `tools/netblock/sitecustomize.py` on `PYTHONPATH`, which makes
every socket raise - imports the reader through `continuum_mcp/_vendor/revit_wheel.py` and
checks where it came from:

    the module's file is inside the vendor cache
    the cache directory is named for the version and the wheel's own hash

It says nothing about reading a file: a read on Windows is a separate, named gap
(`docs/RVT-VENDOR-PROOF.md`), because the sample models are Autodesk's and are not in this
repository.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NETBLOCK = ROOT / "tools" / "netblock"


def run(args, **kwargs):
    print("$ " + " ".join(str(a) for a in args))
    done = subprocess.run([str(a) for a in args], capture_output=True, text=True, **kwargs)
    if done.stdout.strip():
        print(done.stdout.rstrip())
    if done.returncode != 0 and done.stderr.strip():
        print(done.stderr.rstrip())
    return done


def inside() -> int:
    """The half that runs in the fresh environment, with the network already closed."""
    sys.path.insert(0, str(ROOT))
    from continuum_mcp._vendor import revit_wheel

    try:
        import socket
        socket.create_connection(("1.1.1.1", 443), 2)
    except OSError as exc:
        print(f"network: closed ({type(exc).__name__}: {exc})")
    else:
        print("REFUSED: the network is reachable, so this proves nothing")
        return 5
    try:
        import rvt as outside
    except ImportError:
        print("before: `import rvt` fails - the reader is not installed on this machine")
    else:
        print(f"REFUSED: rvt was importable from {outside.__file__} before the package was asked")
        return 6

    try:
        module, origin = revit_wheel.load()
    except (revit_wheel.RvtWheelMissing, revit_wheel.RvtWheelCorrupt) as exc:
        # A platform the package does not carry: a state to name, not a traceback. This is
        # what a Linux machine gets, and it is the truth - the wheel ships for Windows.
        print(f"REFUSED: {type(exc).__name__}: {exc}")
        return 7
    cache = revit_wheel.cache_root()
    manifest = revit_wheel.manifest()
    print(f"reader:  {json.dumps(origin, sort_keys=True)}")
    print(f"module:  {module.__file__}")
    print(f"cache:   {cache}")
    problems = []
    if origin.get("source") != "bundled wheel":
        problems.append(f"the reader did not come from the bundled wheel: {origin.get('source')}")
    if not str(module.__file__).startswith(str(cache)):
        problems.append(f"the module is not in the vendor cache: {module.__file__}")
    wanted = f"{manifest['version']}-{origin.get('sha256', '')[:12]}"
    if wanted not in str(Path(module.__file__).parent.parent):
        problems.append(f"the cache directory is not named for {wanted}")
    print(f"loaded:  rvt {getattr(module, '__version__', '?')} from {origin.get('filename')}")
    for problem in problems:
        print("PROBLEM " + problem)
    return 1 if problems else 0


def main() -> int:
    if "--inside" in sys.argv:
        return inside()
    if not NETBLOCK.is_dir():
        print("REFUSED: tools/netblock is missing, so the network cannot be closed")
        return 4
    work = Path(tempfile.mkdtemp(prefix="continuum-wheel-load-"))
    dist, venv = work / "dist", work / "venv"
    dist.mkdir()
    build = run([sys.executable, "-m", "pip", "wheel", "--no-deps", "-w", dist, ROOT])
    if build.returncode != 0:
        print("FAILED: the engine did not build")
        return 2
    wheel = sorted(dist.glob("*.whl"))[0]
    print(f"built:   {wheel.name} {wheel.stat().st_size:,} bytes")
    run([sys.executable, "-m", "venv", venv])
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    install = run([python, "-m", "pip", "install", "--no-index", "--no-deps", wheel],
                  env={**os.environ, "PIP_NO_INDEX": "1"})
    if install.returncode != 0:
        print("FAILED: the built wheel did not install offline")
        return 3
    if run([python, "-c", "import rvt"]).returncode == 0:
        print("FAILED: rvt is importable in the fresh environment before the package is asked")
        return 6
    print("ok:      `import rvt` fails in the fresh environment")
    env = {**os.environ, "PYTHONPATH": str(NETBLOCK),
           "CONTINUUM_VENDOR_CACHE": str(work / "cache")}
    return run([python, Path(__file__).resolve(), "--inside"], env=env).returncode


if __name__ == "__main__":
    raise SystemExit(main())
