"""Ask the installed copy whether it can find its own local runtime, with no help from anything.

Run against the tree the installer left: it imports the engine from the install folder, points the
runtime at that folder's data directory, and reports what it finds. No launcher environment, no
network, downloads off - the state a machine has when the person opens the app offline.

The question it answers is the one that cost four hours: after an install over an existing copy,
does the engine find the llama.cpp runtime and the weights it shipped, or does it offer to download
them again?
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", required=True, help="the install folder, e.g. %LOCALAPPDATA%\\Continuum")
    args = parser.parse_args()

    app = Path(args.app)
    sys.path.insert(0, str(app))
    from continuum_mcp.local_runtime import LocalRuntime  # noqa: E402

    data = app / "data"
    runtime = LocalRuntime(models_dir=data / "models", llama_dir=data / "llama" / "b13269",
                           allow_download=False)
    print("binary_path=%r" % runtime.binary_path)
    print("payload_dir=%r exists=%s" % (runtime.payload_dir(), runtime.payload_dir().is_dir()))
    status = runtime.prepare(wait=True)
    print("state=%r" % status["state"])
    print("error=%r" % (status.get("error") or ""))
    print("note=%r" % (status.get("note") or ""))
    for row in runtime.available():
        print("weights %s downloaded=%s bytes=%s" % (row["id"], row["downloaded"], row["bytes"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
