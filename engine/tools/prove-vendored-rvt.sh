#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Prove the bundled .rvt wheel: a fresh environment, no network, one real read.
#
#     cd engine
#     sh tools/prove-vendored-rvt.sh /path/to/a/real/file.rvt
#
# What it does, in order, and why each step is there:
#
#   1. builds the engine the way it ships (`pip wheel`), and lists the .rvt wheels inside
#      that built wheel - so the payload under test is the payload that is delivered, not
#      the working tree;
#   2. makes a fresh virtual environment and installs only that built wheel, with
#      `--no-index`: nothing is fetched, and `import rvt` must fail, which is what proves
#      the reader is not coming from an installed package;
#   3. runs the read inside `unshare -rn`, a network namespace with no route at all, and
#      first proves the network is unreachable from there - so "no network" is a measured
#      fact about the process that did the read, not a claim about the machine;
#   4. reads one real .rvt through `read_drawing()` (the same entry point the Core page
#      uses) and prints the numbers the read produced, then runs the worker directly and
#      prints its exit code and the reader's origin.
#
# Every number this prints is copied into `docs/RVT-VENDOR-PROOF.md`, and
# `tests/test_vendored_rvt.py` fails when the page and `WHEELS.json` disagree.
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd)
SAMPLE=${1:-}
if [ -z "$SAMPLE" ] || [ ! -f "$SAMPLE" ]; then
    echo "usage: sh tools/prove-vendored-rvt.sh /path/to/a/real/file.rvt" >&2
    echo "(a real Revit file, not a fixture: the point is that a real one reads)" >&2
    exit 2
fi
if ! command -v unshare >/dev/null 2>&1 || ! unshare -rn true 2>/dev/null; then
    echo "unshare -rn is not available here, so this script cannot prove 'no network'." >&2
    echo "Refusing to run: a proof without the condition it claims is not a proof." >&2
    exit 3
fi

WORK=$(mktemp -d)
# The build writes `build/` beside the package; it is this script's output, not the tree's,
# so it goes with the rest of the work directory.
trap 'rm -rf "$WORK"; rm -rf "$ROOT/build"' EXIT
DIST="$WORK/dist"
VENV="$WORK/venv"
CACHE="$WORK/cache"

step() { printf '\n=== %s\n' "$1"; }
run() { printf '$ %s\n' "$*"; "$@"; }

step "0. what is being proven"
run date -u '+%Y-%m-%dT%H:%M:%SZ'
run python3 -c 'import platform,sys; print("host:", platform.platform(), "python", sys.version.split()[0])'
run sh -c "cd '$ROOT' && git rev-parse HEAD 2>/dev/null || echo '(not a git checkout)'"
printf 'sample: %s\n' "$SAMPLE"
run sha256sum "$SAMPLE"
run stat -c '%s bytes' "$SAMPLE"

step "1. build the engine the way it ships, and show the wheels inside it"
mkdir -p "$DIST"
run python3 -m pip wheel --no-deps -w "$DIST" "$ROOT" 2>&1 | tail -2
BUILT=$(ls "$DIST"/*.whl)
run stat -c '%s bytes  %n' "$BUILT"
run sha256sum "$BUILT"
run python3 - "$BUILT" <<'PY'
import sys, zipfile
wheel = zipfile.ZipFile(sys.argv[1])
vendored = [i for i in wheel.infolist() if "_vendor/wheels/" in i.filename]
for item in vendored:
    print(f"  in the built wheel: {item.filename}  {item.file_size:,} bytes")
print(f"  {len(vendored)} file(s) under _vendor/wheels/")
PY

step "2. a fresh environment, nothing installed but the built wheel"
run python3 -m venv "$VENV"
run sh -c "PIP_NO_INDEX=1 '$VENV/bin/pip' install --no-index --no-deps '$BUILT' 2>&1 | tail -2"
printf '$ %s -c "import rvt"\n' "$VENV/bin/python"
if "$VENV/bin/python" -c "import rvt" 2>/dev/null; then
    echo "UNEXPECTED: rvt is importable in the fresh environment; the proof is void" >&2
    exit 4
fi
echo "ModuleNotFoundError: No module named 'rvt'   <- the reader is not installed here"

step "3. no network: prove it from inside the process that will do the read"
run unshare -rn "$VENV/bin/python" - <<'PY'
import socket
try:
    socket.create_connection(("1.1.1.1", 443), 3)
except OSError as exc:
    print(f"  no route: {type(exc).__name__}: {exc}")
else:
    raise SystemExit("the network is reachable: this is not a no-network proof")
PY

step "4. one real .rvt read end to end, through read_drawing()"
run unshare -rn env CONTINUUM_VENDOR_CACHE="$CACHE" "$VENV/bin/python" - "$SAMPLE" <<'PY'
import json, sys, time
from continuum_mcp.core_geometry import read_drawing

started = time.time()
out = read_drawing(sys.argv[1])
seconds = time.time() - started
manifest = out["manifest"]
print(f"  seconds            {seconds:.2f}")
print(f"  schema / units     {out['schema']} / {out['units']}")
print(f"  reader             {json.dumps(manifest['reader'], sort_keys=True)}")
print(f"  unpacked to        {manifest['reader'].get('unpacked_to')}")
print(f"  counts             {json.dumps(out['counts'])}")
print(f"  headline           {out['coverage']['headline']}")
from continuum_mcp.programs.unified.rvt_model import assess
print(f"  gate               {assess(manifest)['state']}")
PY

step "5. the worker on its own: one JSON record, one exit code"
printf '$ unshare -rn %s -m continuum_mcp.programs.unified.rvt_worker --file %s --out %s --stage all\n' \
    "$VENV/bin/python" "$SAMPLE" "$WORK/record.json"
set +e
unshare -rn env CONTINUUM_VENDOR_CACHE="$CACHE" "$VENV/bin/python" -m continuum_mcp.programs.unified.rvt_worker \
    --file "$SAMPLE" --out "$WORK/record.json" --stage all
WORKER_CODE=$?
set -e
printf 'exit_code %s (the worker prints nothing on a read; its record is the output)\n' "$WORKER_CODE"
run python3 - "$WORK/record.json" <<'PY'
import json, sys
record = json.load(open(sys.argv[1], encoding="utf-8"))
coverage = (record.get("manifest") or {}).get("coverage") or {}
print(f"  exit_code          {record['exit_code']}")
print(f"  reader.source      {(record.get('reader') or {}).get('source')}")
print(f"  reader.wheel       {(record.get('reader') or {}).get('wheel')}")
print(f"  elements_read      {coverage.get('elements_read')}")
print(f"  elements_in_ifc    {coverage.get('elements_in_ifc')}")
print(f"  drawn / solid      {coverage.get('building_elements_drawn')} / {coverage.get('building_elements_solid')}")
PY

step "6. what the reader cost to carry"
run python3 - "$ROOT/continuum_mcp/_vendor/wheels/WHEELS.json" "$BUILT" <<'PY'
import json, sys, zipfile, os
manifest = json.load(open(sys.argv[1], encoding="utf-8"))
total = sum(w["bytes"] for w in manifest["wheels"])
for wheel in manifest["wheels"]:
    print(f"  {wheel['platform']:20} {wheel['filename']}  {wheel['bytes']:,} bytes")
print(f"  wheel_count        {manifest['wheel_count']}")
print(f"  total in the tree  {total:,} bytes ({total / 1048576:.2f} MiB)")
built = os.path.getsize(sys.argv[2])
print(f"  built package      {built:,} bytes ({built / 1048576:.2f} MiB)")
print(f"  share of the build {100.0 * total / built:.1f}%")
import io
with zipfile.ZipFile(sys.argv[2]) as archive:
    for item in archive.infolist():
        if not item.filename.endswith(".whl"):
            continue
        with zipfile.ZipFile(io.BytesIO(archive.read(item))) as inner:
            for member in inner.infolist():
                if member.filename.endswith((".so", ".pyd")):
                    print(f"  unpacked runtime   {member.filename}  {member.file_size:,} bytes"
                          f"  (from {os.path.basename(item.filename)})")
PY

printf '\n=== done: a fresh environment with no route read a real Revit file from the bundled wheel\n'
