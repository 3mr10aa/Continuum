# The .rvt reader travels inside the package

The `.rvt` reader is `rvt` 0.30.0, a compiled extension (Rust, Apache-2.0,
https://github.com/DrunkOnJava/rvt-rs). A compiled extension cannot be installed on the
machine that has to read the file: that needs a network and a package index. So the wheel
ships inside the engine, in `continuum_mcp/_vendor/wheels/`, and
`continuum_mcp/_vendor/revit_wheel.py` verifies it, unpacks it once into the user's cache
and imports it from there. Nothing is pip-installed at run time, and no read depends on a
network.

**One platform: `win_amd64`.** That is the platform the app ships to. Linux runs the same
engine (CI, APS Design Automation) but has a network, so it installs the same version from
`requirements-optional.txt` instead of carrying a wheel no shipping user would load.

`tools/vendor-rvt-wheel.py` is the command that puts the wheels there and writes
`WHEELS.json`; it records two hashes per wheel, the one computed from the saved bytes and
the one PyPI published, and fails when they disagree.

## What is in the tree

| platform | wheel | bytes | sha256 |
|---|---|---|---|
| win_amd64 | `rvt-0.30.0-cp38-abi3-win_amd64.whl` | 9,017,846 | `2bbe5014980445561b9198276e0a72116a5790fb4ab690c2051e1db94df57939` |

`wheel_count` 1. `tests/test_vendored_rvt.py` re-hashes the file from
disk and fails if either byte count or hash differs from this table.

## What it costs

- **9,017,846 bytes** (8.60 MiB) of wheels in the repository and in the
  installer payload.
- The built engine wheel is 9,664,232 bytes, of which 93.3% is the reader: everything
  else the engine contains compresses to about 631 KB.
- At run time exactly one wheel is unpacked, once, into
  `%LOCALAPPDATA%\Continuum\vendor\rvt\0.30.0-<hash>` on Windows (or
  `$XDG_CACHE_HOME/continuum/vendor/...` elsewhere) and reused by every later read:
  `rvt/_rvt.pyd` 22,969,344 bytes (from `rvt-0.30.0-cp38-abi3-win_amd64.whl`).
- A Linux machine installs the same version from `requirements-optional.txt` instead of
  carrying a second wheel: that is what CI does, and it is why the payload is one wheel.

## How the proof runs

    cd engine
    sh tools/prove-vendored-rvt.sh /path/to/a/real/file.rvt

It builds the engine the way it ships, installs that build into a fresh virtual environment
with `--no-index`, proves `import rvt` fails there, proves the network is unreachable from
inside `unshare -rn`, and then reads a real Revit file through `read_drawing()`.

## The run recorded here

- platform `linux x86_64`
- reader `installed package (the bundled wheel was not usable: the manifest lists no wheel for manylinux_x86_64; it lists win_amd64)`
- commit `70f53e37af60638b2701b6119af55fb777ace1da`
- sample `/workspace/rvt-samples/rac2014.rvt`, sha256 `09f357825aea8b80df768a7bb3bc9261a575bc743c1d3408a63a0bda26ce7b97`
- read `1.97` s, gate `drawn`
- counts `{"levels": 6, "walls": 57, "openings": 22, "columns": 3, "beams": 148, "stairs": 3, "foundations": 23, "rooms": 14, "slabs": 61, "elements": 477}`
- headline: rac2014.rvt (Revit 2014): 460 elements, 434 with their own geometry (94%); 26 drawn from their bounding box. 3 more are hosts whose geometry is in the parts they aggregate. Counted: building elements only - element types, views, sheets, levels, grids, dimensions, annotations, tags and materials are not in this number.

```
=== 0. what is being proven
$ date -u +%Y-%m-%dT%H:%M:%SZ
2026-12-24T15:29:11Z
$ /usr/bin/python3 -c import platform,sys; print("host:", platform.platform(), "python", sys.version.split()[0])
host: Linux-7.3.4-x86_64-with-glibc2.35 python 3.10.12
$ sh -c cd '/workspace/continuum_new/engine' && git rev-parse HEAD 2>/dev/null || echo '(not a git checkout)'
70f53e37af60638b2701b6119af55fb777ace1da
platform: linux x86_64  (the package ships win_amd64)
sample: /workspace/rvt-samples/rac2014.rvt
$ sha256sum /workspace/rvt-samples/rac2014.rvt
09f357825aea8b80df768a7bb3bc9261a575bc743c1d3408a63a0bda26ce7b97  /workspace/rvt-samples/rac2014.rvt
$ stat -c %s bytes /workspace/rvt-samples/rac2014.rvt
15134720 bytes

=== 1. build the engine the way it ships, and show the wheels inside it
  Stored in directory: /tmp/pip-ephem-wheel-cache-2fd4e4f5/wheels/c5/54/b8/b08165ea28a905fc0ef5eef353e727b51a5d1be9c96253fa4b
Successfully built continuum-unified-mcp
$ stat -c %s bytes  %n /tmp/tmp.VnTBRMQhvN/dist/continuum_unified_mcp-0.4.12-py3-none-any.whl
9664232 bytes  /tmp/tmp.VnTBRMQhvN/dist/continuum_unified_mcp-0.4.12-py3-none-any.whl
$ sha256sum /tmp/tmp.VnTBRMQhvN/dist/continuum_unified_mcp-0.4.12-py3-none-any.whl
b5cce6b57b32e3ac90a93f8c262886c8560316573fa8756062e519aaa1bf1464  /tmp/tmp.VnTBRMQhvN/dist/continuum_unified_mcp-0.4.12-py3-none-any.whl
$ /usr/bin/python3 - /tmp/tmp.VnTBRMQhvN/dist/continuum_unified_mcp-0.4.12-py3-none-any.whl
  in the built wheel: continuum_mcp/_vendor/wheels/WHEELS.json  736 bytes
  in the built wheel: continuum_mcp/_vendor/wheels/rvt-0.30.0-cp38-abi3-win_amd64.whl  9,017,846 bytes
  2 file(s) under _vendor/wheels/

=== 2. a fresh environment, nothing installed but the built wheel
$ /usr/bin/python3 -m venv /tmp/tmp.VnTBRMQhvN/venv
$ sh -c PIP_NO_INDEX=1 '/tmp/tmp.VnTBRMQhvN/venv/bin/python' -m pip install --no-index --no-deps '/tmp/tmp.VnTBRMQhvN/dist/continuum_unified_mcp-0.4.12-py3-none-any.whl' 2>&1 | tail -2
Installing collected packages: continuum-unified-mcp
Successfully installed continuum-unified-mcp-0.4.12
$ /tmp/tmp.VnTBRMQhvN/venv/bin/python -c "import rvt"
ModuleNotFoundError: No module named 'rvt'   <- the reader is not installed here

-- this platform is not the shipping one: installing the reader from requirements-optional.txt
$ /tmp/tmp.VnTBRMQhvN/venv/bin/python -m pip install -q -r /workspace/continuum_new/engine/requirements-optional.txt
$ /tmp/tmp.VnTBRMQhvN/venv/bin/python -c import rvt; print('rvt', rvt.__version__, 'installed from requirements-optional.txt')
rvt 0.30.0 installed from requirements-optional.txt

=== 3. close the network, and prove it is closed from inside the process that reads
blocked by: unshare -rn (a network namespace with no route)
$ unshare -rn <python> -c "socket.create_connection(...)"
  no route: OSError: [Errno 101] Network is unreachable

=== 4. one real .rvt read end to end, through read_drawing()
$ unshare -rn <python> read_drawing(/workspace/rvt-samples/rac2014.rvt)
  platform           linux x86_64
  seconds            1.97
  schema / units     canonical-bim/1 / mm
  reader             {"licence": "Apache-2.0", "name": "rvt", "project": "https://github.com/DrunkOnJava/rvt-rs", "source": "installed package (the bundled wheel was not usable: the manifest lists no wheel for manylinux_x86_64; it lists win_amd64)", "unpacked_to": null, "version": "0.30.0", "wheel": null, "wheel_sha256": null}
  unpacked to        None
  counts             {"levels": 6, "walls": 57, "openings": 22, "columns": 3, "beams": 148, "stairs": 3, "foundations": 23, "rooms": 14, "slabs": 61, "elements": 477}
  headline           rac2014.rvt (Revit 2014): 460 elements, 434 with their own geometry (94%); 26 drawn from their bounding box. 3 more are hosts whose geometry is in the parts they aggregate. Counted: building elements only - element types, views, sheets, levels, grids, dimensions, annotations, tags and materials are not in this number.
  gate               drawn

=== 5. the worker on its own: one JSON record, one exit code
$ unshare -rn <python> -m continuum_mcp.programs.unified.rvt_worker --file /workspace/rvt-samples/rac2014.rvt
exit_code 0 (the worker prints nothing on a read; its record is the output)
$ /usr/bin/python3 - /tmp/tmp.VnTBRMQhvN/record.json
  exit_code          0
  reader.source      installed package (the bundled wheel was not usable: the manifest lists no wheel for manylinux_x86_64; it lists win_amd64)
  reader.wheel       None
  elements_read      635
  elements_in_ifc    477
  drawn / solid      434 / 460

=== 6. what the reader cost to carry
$ /usr/bin/python3 - /workspace/continuum_new/engine/continuum_mcp/_vendor/wheels/WHEELS.json /tmp/tmp.VnTBRMQhvN/dist/continuum_unified_mcp-0.4.12-py3-none-any.whl
  win_amd64            rvt-0.30.0-cp38-abi3-win_amd64.whl  9,017,846 bytes
  wheel_count        1
  total in the tree  9,017,846 bytes (8.60 MiB)
  built package      9,664,232 bytes (9.22 MiB)
  share of the build 93.3%
  unpacked runtime   rvt/_rvt.pyd  22,969,344 bytes  (from rvt-0.30.0-cp38-abi3-win_amd64.whl)

=== done: a fresh environment with the network closed read a real Revit file
```

## What this does not prove

- **The bundled wheel was not the reader in this run.** This package carries `win_amd64`
  only, and this run is on another platform, so the read above came from the package
  installed from `requirements-optional.txt` - the path CI uses, not the path a user
  takes. The bundled wheel itself is measured by the `prove-vendored-rvt` job on
  `windows-latest` in `.github/workflows/build-windows.yml`, which writes this page from
  its own run; until that job has run, this page does not claim the bundled wheel was read.
- **A platform this package does not carry is refused, not guessed.** `linux x86_64` raises
  `RvtWheelMissing`, naming the platform and saying where the Linux reader comes from.

## What the Windows job proves, and what it does not

`.github/workflows/prove-vendored-rvt.yml` runs `tools/prove-vendored-wheel-load.py` on
`windows-latest`. It needs no Revit file, and it proves the part that only breaks on the
shipping platform: the package's own wheel unpacks into the vendor cache and its `.pyd`
loads, with `import rvt` failing before the package is asked and the network closed.

It does not prove a read on Windows. That needs a Revit file, the sample models are
Autodesk's and are not in this public repository, so a read on Windows stays a named gap
until a file whose licence allows it is found or the check runs on a machine that has the
owner's own models. Loading the wheel and reading a file are two different claims and this
page keeps them apart.

## What the read refuses, and what it names

| state | what happens |
|---|---|
| the wheel is not in the tree | `RvtWheelMissing`: "the package carries no wheel manifest..." |
| the wheel's bytes changed | `RvtWheelCorrupt`: names both hashes and both sizes, before any import |
| no wheel for this platform | `RvtWheelMissing`: names the platform and the ones that ship |
| the wheel is unusable but `rvt` is installed | the installed package is used, and `reader.source` says so, with the reason the wheel was not |

The worker's record carries `reader.source`, `reader.wheel`, `reader.wheel_sha256` and
`reader.unpacked_to`, so a manifest says which reader read the file and where it came from.
