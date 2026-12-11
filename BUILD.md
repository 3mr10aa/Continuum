# Building Continuum for Windows

Everything Windows-specific is built on a Windows machine (GitHub Actions, `windows-latest`).
Nothing here is cross-compiled from Linux: the shell links whisper.cpp and iced/wgpu, and a
Linux-hosted mingw cannot supply a Windows sysroot for bindgen. That route is closed.

## What the workflow does

`.github/workflows/build-windows.yml` (in the Continuum repo, see `installer/` and the shell crate):

1. `actions/checkout@v4`, stable Rust, cargo cache.
2. `cargo build --release --locked` in the shell crate folder (`CRATE_DIR`, `.` by default).
   Output: `target/release/proto-iced.exe`.
3. Assemble the app folder (the layout the installer ships):
   - `shell/continuum-shell.exe`  <- the exe just built, renamed
   - `shell/libstdc++-6.dll`, `shell/libgcc_s_seh-1.dll` <- the two runtime DLLs in this snapshot
   - `py/`  <- embeddable Python 3.12.10 (win amd64) with the wheels from
     `engine/requirements-lock-win.txt` installed into `py/Lib/site-packages`, and
     `py/python312._pth` rewritten to:
     ```
     python312.zip
     .
     Lib\site-packages
     ..
     import site
     ```
   - `continuum_mcp/`, `server.py`, `continuum_tokens/`, `autodesk_mcp/` <- the engine tree
   - `Continuum.bat`, `launcher.ps1`, `README.txt`
   - empty `data/`, `workspace/`, `models/`
4. Print the exe's size and sha256 into the job summary, and upload the assembled folder as an artifact.
5. `ISCC.exe installer/continuum.iss` -> `out/Continuum-Setup-0.1.0.exe`, one file. Upload it too.

Wheels are fetched for the target interpreter, not the runner's:
```
pip download --only-binary=:all: --platform win_amd64 --python-version 3.12 \
             --implementation cp --cp312 --no-deps -d winwheels -r engine/requirements-lock-win.txt
```
then unpack each wheel into `py/Lib/site-packages`.

## Runtime files that must be in the package, and why

This list is the checklist. Every entry is here because its absence produced a real failure.

| File in the package | Why it has to be there |
| --- | --- |
| `shell/libstdc++-6.dll` | **No longer shipped.** It was needed while the exe was a MinGW build; the Windows workflow now builds with MSVC and the exe does not import it. Kept here as the reason it once had to be there. |
| `shell/libgcc_s_seh-1.dll` | `libstdc++-6.dll` itself imports this. Missing -> the same dialog, one step later. |
| `py/` (embeddable Python 3.12) | The engine is Python. `launcher.ps1` runs `py\python.exe -m continuum_mcp`. |
| `py/python312._pth` | Without `import site` the embeddable interpreter ignores `site-packages` and nothing the engine needs is importable. |
| `py/Lib/site-packages/win32/win32api.pyd`, `win32job.pyd` | `mcp/os/win32/utilities.py` imports `win32api`, `win32con`, `win32job` and `pywintypes` unconditionally when `sys.platform == "win32"`. Missing -> `ModuleNotFoundError` at engine start, before it publishes a session, and the app reports the platform as unavailable. |
| `py/Lib/site-packages/win32/lib/win32con.py`, `win32/lib/pywintypes.py` | The Python halves of those two modules. |
| `py/Lib/site-packages/pywin32_system32/pywintypes312.dll` and a copy at `py/pywintypes312.dll` | The native loader behind `pywintypes`. Next to `python.exe` so the DLL search finds it without PATH help. |
| `py/Lib/site-packages/pywin32-win.pth` | Puts `win32` and `win32/lib` on `sys.path`, which is what the pywin32 wheel normally does with its own `.pth`. |
| `py/Lib/site-packages/jwt/` (pyjwt 2.15.1) | `mcp/client/auth/extensions/client_credentials.py` does `import jwt`. Missing -> `ModuleNotFoundError` when the client loads its auth extensions. |
| `engine/requirements-lock-win.txt` | The lock. It is generated on Linux, so Windows-only distributions carry `; sys_platform == "win32"` markers: `pywin32`, `pyjwt`. Without the markers the Windows build silently lacks them - which is exactly how the two failures above happened. |
| `launcher.ps1` + `Continuum.bat` | The .bat is the single thing a person clicks; the .ps1 sets the env vars, starts the engine, waits for `session.json`, polls `/v1/health`, asks about the voice model, checks the runtime DLLs, and prints any failure instead of closing. |

## Verify before shipping

```
# 1. every runtime file is present in the assembled folder
ls package\shell\continuum-shell.exe package\shell\libstdc++-6.dll package\shell\libgcc_s_seh-1.dll
ls package\py\python.exe package\py\python312._pth package\py\pywintypes312.dll
ls package\py\Lib\site-packages\win32\win32api.pyd package\py\Lib\site-packages\win32\win32job.pyd
ls package\py\Lib\site-packages\win32\lib\win32con.py package\py\Lib\site-packages\win32\lib\pywintypes.py
ls package\py\Lib\site-packages\jwt\__init__.py

# 2. the exe's non-system imports are all shipped
objdump -p package\shell\continuum-shell.exe | findstr /i "DLL Name"

# 3. the engine imports cleanly on Windows
package\py\python.exe -c "import mcp, pywintypes, win32api, win32con, win32job, jwt; print('imports ok')"

# 4. the launcher's own preconditions match the folder (this is the check that was missing)
powershell -NoProfile -File package\launcher.ps1
```

## The launcher's runtime self-check

Before it starts anything, `launcher.ps1` runs these in the engine's own interpreter and
prints the answers into the window, so a broken runtime is a message rather than a mystery:

```
py\python.exe -c "import sys; print('  sys.path:'); [print('    ' + p) for p in sys.path]"
py\python.exe -c "import importlib.metadata as m; print('  mcp ' + m.version('mcp')); print('  pyjwt ' + m.version('pyjwt'))"
py\python.exe -c "import mcp.server.fastmcp, mcp.types, pydantic, pydantic_core, jwt, pywintypes, win32api, win32con, win32job, continuum_mcp.server; print('runtime ok')"
```

The version line is not decoration: `mcp/server/fastmcp/__init__.py` calls `version("mcp")`,
and `importlib.metadata.PackageNotFoundError` is a subclass of `ModuleNotFoundError`. A
`.dist-info` that did not survive extraction therefore surfaces as "the official MCP SDK is
not installed" even though every module is on disk. If the version line fails, the dist-info
is the problem, not the code.

## Known state

- The installer is unsigned. SmartScreen may offer "More info / Run anyway" on first run.
- The voice model is not in the package: the launcher offers a one-time 874 MB download
  (`ggml-large-v3-turbo-q8_0.bin`, sha256 `317eb69c11673c9de1e1f0d459b253999804ec71ac4c23c17ecf5fbe24e259a1`),
  defaults to No, and hash-checks what it fetches.
- `msvcp140.dll` is not in the embeddable Python and nothing in this tree imports it today. A future
  wheel built against the MSVC C++ runtime will fail with "DLL load failed" and the lock cannot see
  it, because it is a runtime file and not a distribution. Check any new compiled wheel's imports.
- `PrivilegesRequired=lowest`: the app installs under `%LOCALAPPDATA%\Continuum` and writes its
  own `data\`, `workspace\` and `models\` there, so it must not live in Program Files.
