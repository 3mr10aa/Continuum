# The .rvt reader travels inside the package

The `.rvt` reader is `rvt` 0.30.0, a compiled extension (Rust, Apache-2.0,
https://github.com/DrunkOnJava/rvt-rs). A compiled extension cannot be installed on the
machine that has to read the file: that needs a network and a package index. So the wheel
ships inside the engine, in `continuum_mcp/_vendor/wheels/`, and
`continuum_mcp/_vendor/revit_wheel.py` verifies it, unpacks it once into the user's cache
and imports it from there. Nothing is pip-installed at run time, and no read depends on a
network.

`tools/vendor-rvt-wheel.py` is the command that puts the wheels there and writes
`WHEELS.json`; it records two hashes per wheel, the one computed from the saved bytes and
the one PyPI published, and fails when they disagree.

## What is in the tree

| platform | wheel | bytes | sha256 |
|---|---|---|---|
| win_amd64 | `rvt-0.30.0-cp38-abi3-win_amd64.whl` | 9,017,846 | `2bbe5014980445561b9198276e0a72116a5790fb4ab690c2051e1db94df57939` |
| manylinux_x86_64 | `rvt-0.30.0-cp38-abi3-manylinux2014_x86_64.manylinux_2_17_x86_64.whl` | 7,981,206 | `e37c650166890f52275837c1d96a2859a23b38c0be15f179e1b887a372f72ed4` |

`wheel_count` 2: the app is Windows x64, and the same engine runs on
Linux x86-64 in CI and in APS Design Automation, so both are carried. `tests/test_vendored_rvt.py`
re-hashes both files from disk and fails if either byte count or hash differs from this table.

## What it costs

- **16,999,052 bytes** (16.21 MiB) of wheels in the repository and in the
  installer payload.
- The built engine wheel is 17,640,758 bytes, of which 96.4% is the reader: everything
  else the engine contains compresses to about 627 KB.
- At run time exactly one wheel is unpacked, once, into
  `%LOCALAPPDATA%\Continuum\vendor\rvt\0.30.0-<hash>` on Windows (or
  `$XDG_CACHE_HOME/continuum/vendor/...` elsewhere) and reused by every later read:
  `rvt/_rvt.abi3.so` 18,002,320 bytes (from `rvt-0.30.0-cp38-abi3-manylinux2014_x86_64.manylinux_2_17_x86_64.whl`).
  `rvt/_rvt.pyd` 22,969,344 bytes (from `rvt-0.30.0-cp38-abi3-win_amd64.whl`).
- If only the Windows wheel is wanted, dropping the Linux one halves the payload by
  7,981,206 bytes; it is carried
  because the engine also runs on Linux.

## How the proof runs

    cd engine
    sh tools/prove-vendored-rvt.sh /path/to/a/real/file.rvt

It builds the engine the way it ships, installs that build into a fresh virtual environment
with `--no-index`, proves `import rvt` fails there, proves the network is unreachable from
inside `unshare -rn`, and then reads a real Revit file through `read_drawing()`.

## The run recorded here

- commit `6af0da98099141b4ee81e9ab00c81a68a4a4010d`
- sample `/workspace/rvt-samples/rac2014.rvt`, sha256 `09f357825aea8b80df768a7bb3bc9261a575bc743c1d3408a63a0bda26ce7b97`
- read `1.68` s, gate `drawn`
- counts `{"levels": 6, "walls": 57, "openings": 22, "columns": 3, "beams": 148, "stairs": 3, "foundations": 23, "rooms": 14, "slabs": 61, "elements": 477}`
- headline: rac2014.rvt (Revit 2014): 460 elements, 434 with their own geometry (94%); 26 drawn from their bounding box. 3 more are hosts whose geometry is in the parts they aggregate. Counted: building elements only - element types, views, sheets, levels, grids, dimensions, annotations, tags and materials are not in this number.

```
=== 0. what is being proven
$ date -u +%Y-%m-%dT%H:%M:%SZ
2026-12-24T15:26:46Z
$ python3 -c import platform,sys; print("host:", platform.platform(), "python", sys.version.split()[0])
host: Linux-7.3.4-x86_64-with-glibc2.35 python 3.10.12
$ sh -c cd '/workspace/continuum_new/engine' && git rev-parse HEAD 2>/dev/null || echo '(not a git checkout)'
6af0da98099141b4ee81e9ab00c81a68a4a4010d
sample: /workspace/rvt-samples/rac2014.rvt
$ sha256sum /workspace/rvt-samples/rac2014.rvt
09f357825aea8b80df768a7bb3bc9261a575bc743c1d3408a63a0bda26ce7b97  /workspace/rvt-samples/rac2014.rvt
$ stat -c %s bytes /workspace/rvt-samples/rac2014.rvt
15134720 bytes

=== 1. build the engine the way it ships, and show the wheels inside it
  Stored in directory: /tmp/pip-ephem-wheel-cache-l8o388iw/wheels/c5/54/b8/b08165ea28a905fc0ef5eef353e727b51a5d1be9c96253fa4b
Successfully built continuum-unified-mcp
$ stat -c %s bytes  %n /tmp/tmp.qA7nWKGVQe/dist/continuum_unified_mcp-0.4.12-py3-none-any.whl
17640758 bytes  /tmp/tmp.qA7nWKGVQe/dist/continuum_unified_mcp-0.4.12-py3-none-any.whl
$ sha256sum /tmp/tmp.qA7nWKGVQe/dist/continuum_unified_mcp-0.4.12-py3-none-any.whl
6fb5d21dc29d22b1ceb9b10abf63a78b1c785efd95f826d832608e9f3600b1be  /tmp/tmp.qA7nWKGVQe/dist/continuum_unified_mcp-0.4.12-py3-none-any.whl
$ python3 - /tmp/tmp.qA7nWKGVQe/dist/continuum_unified_mcp-0.4.12-py3-none-any.whl
  in the built wheel: continuum_mcp/_vendor/wheels/WHEELS.json  1,290 bytes
  in the built wheel: continuum_mcp/_vendor/wheels/rvt-0.30.0-cp38-abi3-manylinux2014_x86_64.manylinux_2_17_x86_64.whl  7,981,206 bytes
  in the built wheel: continuum_mcp/_vendor/wheels/rvt-0.30.0-cp38-abi3-win_amd64.whl  9,017,846 bytes
  3 file(s) under _vendor/wheels/

=== 2. a fresh environment, nothing installed but the built wheel
$ python3 -m venv /tmp/tmp.qA7nWKGVQe/venv
$ sh -c PIP_NO_INDEX=1 '/tmp/tmp.qA7nWKGVQe/venv/bin/pip' install --no-index --no-deps '/tmp/tmp.qA7nWKGVQe/dist/continuum_unified_mcp-0.4.12-py3-none-any.whl' 2>&1 | tail -2
Installing collected packages: continuum-unified-mcp
Successfully installed continuum-unified-mcp-0.4.12
$ /tmp/tmp.qA7nWKGVQe/venv/bin/python -c "import rvt"
ModuleNotFoundError: No module named 'rvt'   <- the reader is not installed here

=== 3. no network: prove it from inside the process that will do the read
$ unshare -rn /tmp/tmp.qA7nWKGVQe/venv/bin/python -
  no route: OSError: [Errno 101] Network is unreachable

=== 4. one real .rvt read end to end, through read_drawing()
$ unshare -rn env CONTINUUM_VENDOR_CACHE=/tmp/tmp.qA7nWKGVQe/cache /tmp/tmp.qA7nWKGVQe/venv/bin/python - /workspace/rvt-samples/rac2014.rvt
  seconds            1.68
  schema / units     canonical-bim/1 / mm
  reader             {"licence": "Apache-2.0", "name": "rvt", "project": "https://github.com/DrunkOnJava/rvt-rs", "source": "bundled wheel", "unpacked_to": "/tmp/tmp.qA7nWKGVQe/cache/rvt/0.30.0-e37c65016689", "version": "0.30.0", "wheel": "rvt-0.30.0-cp38-abi3-manylinux2014_x86_64.manylinux_2_17_x86_64.whl", "wheel_sha256": "e37c650166890f52275837c1d96a2859a23b38c0be15f179e1b887a372f72ed4"}
  unpacked to        /tmp/tmp.qA7nWKGVQe/cache/rvt/0.30.0-e37c65016689
  counts             {"levels": 6, "walls": 57, "openings": 22, "columns": 3, "beams": 148, "stairs": 3, "foundations": 23, "rooms": 14, "slabs": 61, "elements": 477}
  headline           rac2014.rvt (Revit 2014): 460 elements, 434 with their own geometry (94%); 26 drawn from their bounding box. 3 more are hosts whose geometry is in the parts they aggregate. Counted: building elements only - element types, views, sheets, levels, grids, dimensions, annotations, tags and materials are not in this number.
  gate               drawn

=== 5. the worker on its own: one JSON record, one exit code
$ unshare -rn /tmp/tmp.qA7nWKGVQe/venv/bin/python -m continuum_mcp.programs.unified.rvt_worker --file /workspace/rvt-samples/rac2014.rvt --out /tmp/tmp.qA7nWKGVQe/record.json --stage all
exit_code 0 (the worker prints nothing on a read; its record is the output)
$ python3 - /tmp/tmp.qA7nWKGVQe/record.json
  exit_code          0
  reader.source      bundled wheel
  reader.wheel       rvt-0.30.0-cp38-abi3-manylinux2014_x86_64.manylinux_2_17_x86_64.whl
  elements_read      635
  elements_in_ifc    477
  drawn / solid      434 / 460

=== 6. what the reader cost to carry
$ python3 - /workspace/continuum_new/engine/continuum_mcp/_vendor/wheels/WHEELS.json /tmp/tmp.qA7nWKGVQe/dist/continuum_unified_mcp-0.4.12-py3-none-any.whl
  win_amd64            rvt-0.30.0-cp38-abi3-win_amd64.whl  9,017,846 bytes
  manylinux_x86_64     rvt-0.30.0-cp38-abi3-manylinux2014_x86_64.manylinux_2_17_x86_64.whl  7,981,206 bytes
  wheel_count        2
  total in the tree  16,999,052 bytes (16.21 MiB)
  built package      17,640,758 bytes (16.82 MiB)
  share of the build 96.4%
  unpacked runtime   rvt/_rvt.abi3.so  18,002,320 bytes  (from rvt-0.30.0-cp38-abi3-manylinux2014_x86_64.manylinux_2_17_x86_64.whl)
  unpacked runtime   rvt/_rvt.pyd  22,969,344 bytes  (from rvt-0.30.0-cp38-abi3-win_amd64.whl)

=== done: a fresh environment with no route read a real Revit file from the bundled wheel
```

## What this does not prove

- **The Windows wheel was not executed here.** This machine is Linux, so the read above ran
  on the manylinux wheel. The Windows wheel is the one the app ships: its bytes are the bytes
  PyPI published (re-hashed by the test), it holds the `.pyd` listed above, and the loader
  selects it by platform - `platform_key()` is tested for `win32/AMD64`. The one thing that
  cannot be done from here is a read on Windows itself.
- **A platform this package does not carry is refused, not guessed.** `darwin arm64` raises
  `RvtWheelMissing`, naming the platform and the two that ship.

## What the read refuses, and what it names

| state | what happens |
|---|---|
| the wheel is not in the tree | `RvtWheelMissing`: "the package carries no wheel manifest..." |
| the wheel's bytes changed | `RvtWheelCorrupt`: names both hashes and both sizes, before any import |
| no wheel for this platform | `RvtWheelMissing`: names the platform and the ones that ship |
| the wheel is unusable but `rvt` is installed | the installed package is used, and `reader.source` says so, with the reason the wheel was not |

The worker's record carries `reader.source`, `reader.wheel`, `reader.wheel_sha256` and
`reader.unpacked_to`, so a manifest says which reader read the file and where it came from.
