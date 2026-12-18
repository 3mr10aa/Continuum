# Platform compatibility - what was actually run

| platform | Python | suite result | how |
|---|---|---|---|
| Linux x86_64 (sandbox) | 3.10.12 | 17 failed, 523 passed, 4 skipped | `python3 -m pytest -q tests` |
| Windows | - | **not run in this pass** | no Windows machine was available to this work. `tools/windows-audit/run-continuum-windows-audit.ps1` is the run that produces it: one file, pasted into PowerShell ISE, which installs Python if needed, downloads the repository at 8560b0c, applies the changes, installs the engine with its extras, runs the suite and the Windows-only probes, and writes one result file |

The project claims Windows as its target (`pyproject.toml` requires >=3.10; the key store's only
protected backend is DPAPI, which exists on Windows only). Nothing here proves Windows behaviour.
The paths that need a Windows run before any release claim:

- `security/keystore.py` DPAPI protect/unprotect;
- `_pid_alive` and `_write_session` (ctypes `OpenProcess`, `os.replace` on an open file);
- `drawing/legacy/filelock.py` `msvcrt.locking` (the new model-health lock uses it);
- the Job Object side of `agent/sandbox.py`.

The plaintext-fallback store (`CONTINUUM_ALLOW_PLAINTEXT_KEYS=1`) is what the tests use, because
DPAPI does not exist on Linux. A green suite here says nothing about the encrypted path.

Nothing in this repository is claimed as fixed for Windows on the strength of a Linux run. SEC-004
(the sandbox is not a kernel boundary), SEC-005 (the job handle) and SEC-006 (the reclaim path
asking whether a pid was alive with signal 0) are **unverified on the target platform** until a
Windows result lands, and they are recorded that way in the defect register.

What the first Windows run (windows-latest, 320 tests reached, 314 passed, 4 failed, 2 skipped)
established, and what it did not:

- It found SEC-006, and it found that the sandbox does not kill a process tree on Windows. Both
  are fixed here and both need that runner to confirm the fix.
- It confirmed the junction/reparse confinement refuses correctly, and that code mode refuses
  `import socket` with PermissionError.
- It did not reach the end of the suite: the process it was running was the one SEC-006 killed.
