#!/usr/bin/env python3
"""The server has to import and lock on the machine it runs on, and that machine is Windows.

`questions.py` did `import fcntl` at module scope. fcntl is Unix-only, so on Windows the process
died with ModuleNotFoundError before it parsed a single argument: nothing in this tree had ever
been able to start there, and every suite was green on Linux, which is exactly why it went unseen.

This fixture cannot run Windows. What it can do is put the import system in the state Windows
presents - no fcntl module, os.name == "nt", and an msvcrt whose locking is emulated with a real
flock - and check that the tree survives it and that the lock it takes there still excludes a
second process. The emulation is named as an emulation: it proves the calling convention and the
mutual exclusion, not that Windows itself behaves.

Run:  python3 test_windows_platform.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import defect_support as support  # noqa: E402

WINDOWS_STATE = '''
import os, sys, types, importlib.abc

ROOT = sys.argv[1]
sys.path.insert(0, ROOT)
try:                                    # the simulation works on Linux and on Windows
    import fcntl as real_fcntl
except ModuleNotFoundError:             # already Windows: nothing to remove
    real_fcntl = None
sys.modules.pop("fcntl", None)          # Windows has no fcntl at all


class NoFcntl(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name == "fcntl":
            raise ModuleNotFoundError("No module named 'fcntl'", name="fcntl")
        return None


fake = types.ModuleType("msvcrt")
fake.LK_UNLCK, fake.LK_LOCK, fake.LK_NBLCK = 0, 1, 2


def locking(fd, mode, nbytes):
    """msvcrt.locking's contract, on top of a real flock, so the exclusion it gives is real."""
    if mode == fake.LK_UNLCK:
        real_fcntl.flock(fd, real_fcntl.LOCK_UN)
    else:
        flags = real_fcntl.LOCK_EX | (real_fcntl.LOCK_NB if mode == fake.LK_NBLCK else 0)
        real_fcntl.flock(fd, flags)


fake.locking = locking
sys.modules["msvcrt"] = fake
os.name = "nt"
sys.meta_path.insert(0, NoFcntl())

import filelock
import questions
import server
print("imported", filelock.platform(), "server tools", len(server.TOOLS))

if len(sys.argv) > 2 and sys.argv[2] == "hold":
    path = sys.argv[3]
    with filelock.exclusive(path, timeout=5):
        print("HELD", flush=True)
        sys.stdin.readline()
elif len(sys.argv) > 2 and sys.argv[2] == "contend":
    path = sys.argv[3]
    try:
        with filelock.exclusive(path, timeout=0.4):
            print("TOOK-IT")
    except filelock.LockTimeout:
        print("TIMED-OUT")
'''


def run_windows_state(root, *extra, stdin=None):
    script = os.path.join(root, "windows_state.py")
    with open(script, "w", encoding="utf-8") as handle:
        handle.write(WINDOWS_STATE)
    return subprocess.run([sys.executable, script, HERE] + list(extra),
                          input=stdin, capture_output=True, text=True, timeout=60)


def main():
    checks = []
    root = tempfile.mkdtemp(prefix="winplat-")

    # 1  the tree imports when fcntl does not exist
    ran = run_windows_state(root)
    checks.append(("questions and the server import with no fcntl module",
                   ran.returncode == 0 and "imported msvcrt.locking" in (ran.stdout or ""),
                   (ran.stdout or "") + (ran.stderr or "")[-600:]))
    import server as posix_server
    checks.append(("the registry survives the Windows import",
                   ("server tools %d" % len(posix_server.TOOLS)) in (ran.stdout or ""),
                   "posix %d tools; windows run said %r" % (len(posix_server.TOOLS), ran.stdout)))

    # 2  the lock taken through the Windows primitive still excludes a second process
    lock_path = os.path.join(root, "shared.lock")
    holder = subprocess.Popen([sys.executable, os.path.join(root, "windows_state.py"), HERE,
                               "hold", lock_path],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        line = ""
        for _ in range(5):
            line = holder.stdout.readline().strip()
            if line == "HELD":
                break
        checks.append(("the Windows-primitive lock is taken", line == "HELD", line))
        contender = run_windows_state(root, "contend", lock_path)
        checks.append(("a second process cannot take the Windows-primitive lock",
                       "TIMED-OUT" in (contender.stdout or ""),
                       (contender.stdout or "") + (contender.stderr or "")[-400:]))
    finally:
        try:
            holder.stdin.write("\n")
            holder.stdin.flush()
        except (OSError, ValueError):
            pass
        holder.wait(timeout=30)
    after = run_windows_state(root, "contend", lock_path)
    checks.append(("the lock is released when its holder exits",
                   "TOOK-IT" in (after.stdout or ""), after.stdout))

    # 3  on this platform the lock really excludes two processes, and really times out
    from filelock import LockTimeout
    import filelock
    lock_path = os.path.join(root, "posix.lock")
    child = subprocess.Popen([sys.executable, "-c",
                              "import sys,time; sys.path.insert(0,%r); import filelock\n"
                              "with filelock.exclusive(%r, timeout=5):\n"
                              "    print('HELD', flush=True); time.sleep(30)\n"
                              % (HERE, lock_path)],
                             stdout=subprocess.PIPE, text=True)
    try:
        first_line = child.stdout.readline().strip()
        checks.append(("the lock is taken on this platform", first_line == "HELD", first_line))
        raised = None
        try:
            with filelock.exclusive(lock_path, timeout=0.3):
                raised = "took it while another process held it"
        except LockTimeout:
            raised = "LockTimeout"
        checks.append(("a held lock raises LockTimeout instead of hanging", raised == "LockTimeout",
                       raised))
    finally:
        child.kill()
        child.wait(timeout=30)
    with filelock.exclusive(lock_path, timeout=2):
        held_again = True
    checks.append(("the lock is usable again once the holder is gone", held_again, ""))

    # 4  no module in the tree imports fcntl outside the platform branch
    offenders = []
    for name in sorted(os.listdir(HERE)):
        if not name.endswith(".py") or name.startswith("test_"):
            continue   # a fixture may mention the name it is checking for
        with open(os.path.join(HERE, name), encoding="utf-8") as handle:
            for number, line in enumerate(handle, 1):
                stripped = line.strip()
                if stripped.startswith("import fcntl") or stripped.startswith("from fcntl"):
                    offenders.append("%s:%d" % (name, number))
    checks.append(("fcntl is imported only inside filelock's platform branch",
                   all(path.startswith("filelock.py") for path in offenders), offenders))

    return support.report(checks)


if __name__ == "__main__":
    sys.exit(main())
