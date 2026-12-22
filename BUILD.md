# Build

The official build and the official test. Not a trick for a slow machine: this is the project's
setting from here on, and every build and every test run uses it.

    cd shell-slint
    env PATH=$HOME/.cargo/bin:$PATH \
        PKG_CONFIG_PATH=/tmp/fake-pc LD_LIBRARY_PATH=/tmp/fake-pc/lib \
        CARGO_TARGET_DIR=/tmp/shell-097/target \
        CARGO_PROFILE_DEV_DEBUG=0 \
        CARGO_PROFILE_DEV_CODEGEN_UNITS=256 \
        CARGO_PROFILE_DEV_INCREMENTAL=false \
        RUSTFLAGS="-C debuginfo=0 -C codegen-units=256" \
        cargo build -j 2 --features frames

Tests are the same environment and the same flags, on the binary target:

    cd shell-slint
    env PATH=$HOME/.cargo/bin:$PATH \
        PKG_CONFIG_PATH=/tmp/fake-pc LD_LIBRARY_PATH=/tmp/fake-pc/lib \
        CARGO_TARGET_DIR=/tmp/shell-097/target \
        CARGO_PROFILE_DEV_DEBUG=0 \
        CARGO_PROFILE_DEV_CODEGEN_UNITS=256 \
        CARGO_PROFILE_DEV_INCREMENTAL=false \
        RUSTFLAGS="-C debuginfo=0 -C codegen-units=256" \
        cargo test -j 2 --features frames --bin continuum-ui

## Why

`debug=0` and `debuginfo=0` take the debug binary from 530 MB to 125 MB, and `codegen-units=256`
with `incremental=false` keeps a full rebuild at about one minute instead of hitting the 110 s
wall and dying on memory. The linker is what was dying, and these four settings are what fixed it.

`-j 1` if the machine is loaded and two units run it out of memory.
## The launcher's runtime self-check

Before starting anything, `launcher.ps1` prints the interpreter, `sys.path`, and runs:
```
py\python.exe -c "import importlib.metadata as m; print('  mcp ' + m.version('mcp')); print('  pyjwt ' + m.version('pyjwt'))"
py\python.exe -c "import mcp.server.fastmcp, mcp.types, pydantic, pydantic_core, jwt, pywintypes, win32api, win32con, win32job, continuum_mcp.server; print('runtime ok')"
```
The version line matters: `mcp/server/fastmcp/__init__.py` calls `version("mcp")`, and
`importlib.metadata.PackageNotFoundError` subclasses `ModuleNotFoundError`, so a damaged
`.dist-info` reads as "the official MCP SDK is not installed".

## Known state

- The installer is unsigned; SmartScreen may offer "More info / Run anyway".
- The voice model is not in the package. The launcher offers a one-time 574 MB download
  (`ggml-large-v3-turbo-q5_0.bin`, sha256 `394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2`),
  defaults to No, writes to `.part` and renames only after the hash matches.
- `PrivilegesRequired=lowest`: installs under `%LOCALAPPDATA%\Continuum` because the app writes
  `data\`, `workspace\` and `models\` inside its own folder.
- `msvcp140.dll` is not in the embeddable Python and nothing here imports it today. A future
  wheel built against the MSVC C++ runtime will fail with "DLL load failed", and the lock cannot
  see it. Check any new compiled wheel's imports.

## Building the Slint shell on a small Linux box

`shell-slint` is one very large crate: the whole interface lives in `src/main.rs`, and rustc
builds it in a single unit. On a machine with two gigabytes of memory the link step and the
code generator together are enough for the kernel to kill the compiler (SIGKILL, no message),
which looks like a mysterious failure and is not one. Two flags make it fit:

    cargo rustc --features frames -- -C debuginfo=0 -C incremental=off

`debuginfo=0` is most of the saving and `incremental=off` is the rest: the incremental cache
holds a second copy of everything the crate has ever compiled. Passing the flags through
`cargo rustc` rather than `RUSTFLAGS` keeps them on this crate alone, so the dependencies that
are already built are not thrown away. With both, a full build of the shell takes about two
minutes on one core and no longer dies.

For the tests, the same two flags go on the whole profile, which does rebuild the dependencies
once, and **no `--features frames`**: the frame feature compiles the screenshot fixtures into
the crate, which makes the test binary big enough to be killed, and every test in `core/` runs
without it. This is the setting, not a trick:

    RUSTFLAGS="-C debuginfo=0 -C incremental=off" cargo test

A frame, for the record, is taken from a real run under a virtual display:

    xvfb-run -a -s "-screen 0 2560x1440x24" bash -c \
      'PROTO_SCREEN=2 PROTO_CORE_DEMO=1 PROTO_CORE_VIEW=plan PROTO_OPAQUE=1 \
       target/debug/continuum-ui & sleep 13; scrot -o core.png'
