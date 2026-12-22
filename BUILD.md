# Building Continuum for Windows

Everything Windows-specific is built on windows-latest in GitHub Actions. Nothing is
cross-compiled from Linux: the shell links whisper.cpp and iced/wgpu, and a Linux-hosted mingw
cannot supply a Windows sysroot for bindgen (measured tonight: bindings generate for the host
and the whisper-rs-sys size asserts fail).

## What the workflow does

`.github/workflows/build-windows.yml`:
1. checkout, stable Rust, cargo cache.
2. `cargo build --release --locked` in the shell crate (`CRATE_DIR`, default `.`).
   Output `target/release/proto-iced.exe`.
3. Assemble the app folder:
   - `shell/continuum-shell.exe` <- the exe just built
   - `py/` <- embeddable Python 3.12.10 win-amd64 with `engine/requirements-lock-win.txt`
     installed into `py/Lib/site-packages`, and `py/python312._pth` rewritten to:
     ```
     python312.zip
     .
     Lib\site-packages
     ..
     import site
     ```
   - `continuum_mcp/`, `continuum_tokens/`, `autodesk_mcp/`, `server.py` <- the engine
   - `Continuum.bat`, `launcher.ps1`, `README.txt`
   - empty `data/`, `workspace/`, `models/`
4. Print the exe's size and sha256 into the job summary; upload the folder as an artifact.
5. `ISCC.exe installer/continuum.iss` -> `out/Continuum-Setup-0.1.0.exe`. Upload it.

Wheels for the target interpreter, not the runner's:
```
pip download --only-binary=:all: --platform win_amd64 --python-version 3.12 \
             --implementation cp --cp312 --no-deps -d winwheels -r engine/requirements-lock-win.txt
```
then unpack each wheel into `py/Lib/site-packages`.

## Runtime files that must be in the package, and why

| File | Why |
| --- | --- |
| Microsoft Visual C++ 2015-2022 x64 runtime (`MSVCP140.dll`, `VCRUNTIME140.dll`) | The shell is an MSVC build and imports these. Windows does not always have them. The installer must install the redistributable; `launcher.ps1` checks and says so in one sentence if they are absent. |
| `py/` embeddable Python 3.12 | The engine is Python; `launcher.ps1` runs `py\python.exe -m continuum_mcp`. |
| `py/python312._pth` | Without `import site`, site-packages is ignored and nothing the engine needs is importable. |
| `py/Lib/site-packages/win32/win32api.pyd`, `win32job.pyd`, `win32/lib/win32con.py`, `win32/lib/pywintypes.py` | `mcp/os/win32/utilities.py` imports pywintypes, win32api, win32con and win32job unconditionally on Windows. Missing -> ModuleNotFoundError at engine start, before the session exists. |
| `py/Lib/site-packages/pywin32_system32/pywintypes312.dll` and a copy at `py/pywintypes312.dll` | The native loader behind pywintypes; next to python.exe so the DLL search finds it. |
| `py/Lib/site-packages/pywin32-win.pth` | Puts `win32` and `win32/lib` on sys.path. |
| `py/Lib/site-packages/jwt/` (pyjwt 2.15.1) | `mcp/client/auth/extensions/client_credentials.py` does `import jwt`. |
| `engine/requirements-lock-win.txt` | The lock, with `; sys_platform == "win32"` markers for pywin32 and pyjwt. A Linux-generated lock cannot see them. |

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
