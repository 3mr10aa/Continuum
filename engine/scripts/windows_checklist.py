"""One hour on a Windows machine, as a script instead of a checklist in prose.

The folder asserts Windows at six layers and has never run on it. Four of the six
can be checked mechanically; two cannot and are printed as manual steps rather
than quietly passed.

Run on the target machine:

    python scripts/windows_checklist.py

Exit code 0 means every mechanical check passed. Anything else is a finding, and
the line that failed says what to look at.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

RESULTS: list[tuple[str, str, str]] = []


def record(name: str, state: str, detail: str = "") -> None:
    RESULTS.append((name, state, detail))


def check_session_acl() -> None:
    """1. The session file is readable by this account only."""
    directory = Path(tempfile.mkdtemp(prefix="continuum-acl-"))
    path = directory / "session.json"
    path.write_text(json.dumps({"port": 1}), encoding="utf-8")
    completed = subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r",
                                f"{os.environ.get('USERNAME', '')}:F"],
                               capture_output=True, text=True)
    if completed.returncode != 0:
        record("session file ACL", "FAIL", completed.stderr.strip()[:200])
        return
    listing = subprocess.run(["icacls", str(path)], capture_output=True, text=True).stdout
    foreign = [line for line in listing.splitlines()
               if any(group in line for group in ("Everyone", "BUILTIN\\Users", "Authenticated Users"))]
    record("session file ACL", "FAIL" if foreign else "PASS", listing.strip()[:400])


def check_replace_under_a_held_handle() -> None:
    """2. os.replace survives a file that another handle holds open."""
    directory = Path(tempfile.mkdtemp(prefix="continuum-replace-"))
    target, tmp = directory / "session.json", directory / "session.tmp"
    tmp.write_text("{}", encoding="utf-8")
    target.write_text("{}", encoding="utf-8")
    handle = open(target, "rb")            # hold it open, as a scanner or sync client does
    try:
        try:
            os.replace(tmp, target)
            record("os.replace under a held handle", "PASS", "replaced while the target was open")
        except PermissionError as exc:
            record("os.replace under a held handle", "FAIL",
                   f"{exc}: the retry in http_api._replace_with_retry is what has to absorb this")
    finally:
        handle.close()


def check_dpapi_roundtrip() -> None:
    """3. DPAPI encrypts and decrypts under this user."""
    try:
        from continuum_mcp.security.keystore import ProviderKeyStore
        with tempfile.TemporaryDirectory() as tmp:
            store = ProviderKeyStore(Path(tmp))
            store.save("check", "sk-dpapi-roundtrip-check")
            ok = store.load("check") == "sk-dpapi-roundtrip-check"
            record("DPAPI round-trip", "PASS" if ok else "FAIL", store.describe()["protection"])
    except Exception as exc:                      # noqa: BLE001 - this is a report, not a test
        record("DPAPI round-trip", "FAIL", f"{type(exc).__name__}: {exc}")


def check_revit_presence() -> None:
    """4. A Revit installation that the drawing line could launch exists."""
    roots = [Path(r"C:\Program Files\Autodesk"), Path(r"C:\Program Files (x86)\Autodesk")]
    found = []
    for root in roots:
        if root.exists():
            found.extend(sorted(p.name for p in root.glob("Revit*")))
    record("Revit installed", "PASS" if found else "MANUAL",
           ", ".join(found) if found else "no Revit* under Program Files\\Autodesk")


def manual_steps() -> None:
    record("DWM acrylic backdrop", "MANUAL",
           "launch the shell and confirm the window is translucent, not opaque black")
    record("installer", "MANUAL",
           "install on a clean user profile, launch, and confirm session.json appears in %LOCALAPPDATA%\\Continuum")


def main() -> int:
    if not sys.platform.startswith("win"):
        print("This checklist only means anything on Windows. Nothing was checked here.")
        return 2
    check_session_acl()
    check_replace_under_a_held_handle()
    check_dpapi_roundtrip()
    check_revit_presence()
    manual_steps()
    width = max(len(name) for name, _state, _detail in RESULTS)
    failures = 0
    for name, state, detail in RESULTS:
        if state == "FAIL":
            failures += 1
        print(f"{name.ljust(width)}  {state:<6}  {detail}")
    print()
    print(f"{failures} failure(s). MANUAL lines are steps a person still has to look at.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
