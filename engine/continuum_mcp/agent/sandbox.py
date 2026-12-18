"""A place to run a model's short program where the only thing it can reach is the tools.

Code mode means the model writes a program that calls the program's own tools instead of being
handed sixty schemas. That only works if the program cannot do anything else, so this module is
the boundary, and it is built in four layers:

1. **A separate process.** The code runs in a child interpreter, not in the engine. It cannot
   touch this process's memory, the registry, the engine's globals, or a traceback that would
   leak them, and a crash in it is a dead child rather than a dead engine.
2. **An audit hook, installed before the program's first line.** Python cannot remove an audit
   hook once it is installed, and this one refuses every socket, every process spawn, every
   ctypes call, the import of any module that can reach the OS, and every path outside one work
   directory. `sys.addaudithook` itself is refused, so the program cannot add its own hook to
   shadow this one.
3. **Limits set from outside the program.** The wall clock is the parent killing the child;
   memory is the operating system (RLIMIT_AS on POSIX, a Job Object on Windows); tool calls and
   bytes of output are capped by the parent. The program does not check any of them, so it
   cannot decide not to.
4. **One channel back.** The only way out is a pipe of JSON frames to this process, and this
   process decides what a frame may call: the same `execute_call` the chat loop uses, with the
   same argument validation and the same policy. The program never holds the registry.

What this is not, said plainly: a kernel sandbox. A bug in CPython's audit machinery, or a C
extension that reaches the OS below the hook, would get past layer 2. That is why the child is
started with `-I -S -B` and no extension module it could use is importable, and why layer 1
means the blast radius of a bypass is a child process with a memory cap and a work directory
rather than the engine. The escape attempts in `tests/test_code_mode.py` are the list of what
was tried, not a proof that nothing else exists.
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

# The default budget. A program that fans out over sixty tools and formats the answer is a few
# seconds of work; ten is generous and short enough that a runaway loop is a visible failure
# rather than a hung chat turn.
DEFAULT_TIMEOUT_S = 10.0
DEFAULT_MEMORY_MB = 256
DEFAULT_MAX_CALLS = 60
DEFAULT_MAX_OUTPUT = 24_000


@dataclass
class SandboxResult:
    """What a program did, in terms a model can read back and a person can be told."""

    ok: bool
    result: Any = None
    stdout: str = ""
    error: str = ""
    error_type: str = ""
    line: int | None = None
    calls: list = field(default_factory=list)
    ms: int = 0
    timed_out: bool = False
    killed: str = ""
    limits: dict = field(default_factory=dict)


# The child. It is a program, not a string template: it is written out in full so that what runs
# is what is read here. argv is [workdir, code file, max calls, max output].
# A refusal has to be the same refusal everywhere. The audit hook below refuses `os.fork` on
# POSIX by name, but on Windows `os.fork` does not exist: the program's attempt raised
# AttributeError before any hook could see it, so a model read "module os has no attribute fork"
# instead of the sandbox's own refusal. The names that are absent on this platform are given the
# refusal the present ones already produce.
_ABSENT_OPERATION_STUBS = r'''
def _refuse_absent_operations(module, names):
    def _refusal(name):
        def refuse(*_args, **_kwargs):
            raise PermissionError("%s is not allowed in the sandbox" % (name,))
        return refuse

    for _name in names:
        if not hasattr(module, _name):
            try:
                setattr(module, _name, _refusal("os." + _name))
            except Exception:
                pass'''

# The child runs this, then the bootstrap: the helper has to exist before the bootstrap calls it.
_CHILD_SOURCE = _ABSENT_OPERATION_STUBS + "\n" + r'''
import builtins
import io
import json
import os
import sys

WORKDIR = os.path.realpath(sys.argv[1])
CODE_PATH = sys.argv[2]
MAX_CALLS = int(sys.argv[3])
MAX_OUTPUT = int(sys.argv[4])

OUT_FD = 1
IN_FD = 0
_inbuf = b""
_busy = 0


def _send(frame):
    data = (json.dumps(frame, ensure_ascii=False, default=repr) + "\n").encode("utf-8", "replace")
    while data:
        written = os.write(OUT_FD, data)
        data = data[written:]


def _recv():
    global _inbuf
    while b"\n" not in _inbuf:
        chunk = os.read(IN_FD, 65536)
        if not chunk:
            return None
        _inbuf += chunk
    line, _inbuf = _inbuf.split(b"\n", 1)
    try:
        return json.loads(line.decode("utf-8", "replace"))
    except ValueError:
        return None


class ToolError(Exception):
    """A tool the program called refused, or failed, in its own words."""


def _inside(path):
    try:
        if isinstance(path, bytes):
            path = path.decode("utf-8", "replace")
        path = str(path)
        if not path:
            return False
        real = os.path.realpath(path if os.path.isabs(path) else os.path.join(WORKDIR, path))
    except Exception:
        return False
    return real == WORKDIR or real.startswith(WORKDIR + os.sep)


# Every documented route from Python to the operating system that a program in here has no
# business taking. Matched as prefixes against the audit event name.
DENIED_EVENTS = (
    "socket.", "subprocess.", "ctypes.", "os.exec", "os.spawn", "os.fork", "os.posix_spawn",
    "os.system", "os.kill", "os.putenv", "os.unsetenv", "os.startfile", "os.chdir",
    "winreg.", "msvcrt.", "shutil.", "urllib.", "http.", "ftplib.", "smtplib", "telnetlib",
    "webbrowser.", "pty.", "mmap.", "sqlite3.", "resource.", "signal.", "gc.",
    "sys.settrace", "sys.setprofile", "sys.addaudithook", "builtins.input", "cpython.run",
    "os.setxattr", "os.removexattr", "os.listxattr",
)

# Modules that reach the OS, the network, or the interpreter's own machinery. A module that is
# already loaded cannot be re-imported (the import event only fires on a cache miss), which is
# why the operations themselves are refused above rather than relying on this list alone.
DENIED_MODULES = frozenset({
    "socket", "ssl", "socketserver", "ctypes", "subprocess", "multiprocessing", "threading",
    "asyncio", "concurrent", "importlib", "pickle", "marshal", "shelve", "sqlite3", "http",
    "urllib", "ftplib", "smtplib", "telnetlib", "webbrowser", "pty", "mmap", "resource",
    "signal", "shutil", "tempfile", "pathlib", "glob", "site", "sysconfig", "platform",
    "xmlrpc", "distutils", "pkgutil", "runpy", "code", "codeop", "compileall", "zipimport",
    "dbm", "fcntl", "termios", "tty", "curses", "tkinter", "webbrowser",
})

# Events whose first argument (or arguments, for the two-path ones) is a filesystem path. The
# rule is the same for all of them: inside the work directory or refused.
PATH_EVENTS = {
    "open": (0,),
    "os.listdir": (0,),
    "os.scandir": (0,),
    "os.remove": (0,),
    "os.rename": (0, 1),
    "os.mkdir": (0,),
    "os.rmdir": (0,),
    "os.chmod": (0,),
    "os.chown": (0,),
    "os.utime": (0,),
    "os.link": (0, 1),
    "os.symlink": (0, 1),
    "os.truncate": (0,),
    "os.lstat": (0,),
    "os.setxattr": (0,),
    "os.removexattr": (0,),
}


def _hook(event, args):
    global _busy
    if _busy:
        return
    if event == "import":
        root = str(args[0] or "").split(".")[0]
        if root in DENIED_MODULES:
            raise PermissionError("import of %r is not allowed in the sandbox" % (args[0],))
        return
    for bad in DENIED_EVENTS:
        if event.startswith(bad):
            raise PermissionError("%s is not allowed in the sandbox" % (event,))
    indexes = PATH_EVENTS.get(event)
    if indexes is None:
        return
    _busy = 1
    try:
        for index in indexes:
            try:
                value = args[index]
            except IndexError:
                continue
            if isinstance(value, int):
                continue  # an already-open descriptor, not a path
            if not _inside(value):
                raise PermissionError(
                    "the sandbox may only touch files in its work directory")
    finally:
        _busy = 0


class Tools:
    """What the program is given instead of a menu: call any tool by name."""

    def __init__(self, call):
        self._call = call

    def call(self, name, **kwargs):
        return self._call(name, **kwargs)

    def __getattr__(self, name):
        raise AttributeError(
            "call a tool by name: tools.call(%r, **arguments)" % (name,))


def main():
    with open(CODE_PATH, "r", encoding="utf-8") as handle:
        code = handle.read()

    out = io.StringIO()
    err = io.StringIO()
    real_out, real_err = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = out, err

    calls = []

    def call(name, **kwargs):
        if len(calls) >= MAX_CALLS:
            raise ToolError(
                "this program has already made %d tool calls, the budget for one program "
                "(code_mode_max_calls in settings; raise it if the job needs more). The %d "
                "calls before this one had finished and their results are in the run."
                % (MAX_CALLS, MAX_CALLS))
        if not isinstance(kwargs, dict):
            raise ToolError("tool arguments must be keyword arguments")
        calls.append(str(name))
        _send({"op": "call", "id": len(calls), "tool": str(name), "args": kwargs})
        frame = _recv()
        if frame is None:
            raise ToolError("the engine closed the channel before the tool answered")
        if not frame.get("ok"):
            raise ToolError(frame.get("message") or "the tool refused")
        return frame.get("result")

    def search(query, limit=8):
        """Ask the catalogue what can be done, from inside the program."""
        _send({"op": "search", "query": str(query), "limit": int(limit)})
        frame = _recv()
        if frame is None:
            raise ToolError("the engine closed the channel before the catalogue answered")
        if not frame.get("ok"):
            raise ToolError(frame.get("message") or "the catalogue could not be searched")
        return frame.get("result")

    tools = Tools(call)
    namespace = {"__name__": "__sandbox__", "__builtins__": builtins,
                 "call": call, "search": search, "tools": tools, "ToolError": ToolError,
                 "result": None}

    sys.addaudithook(_hook)
    # The hook refuses the operations that exist here. This gives the ones that do not exist on
    # this platform the same refusal, instead of an AttributeError a model cannot act on.
    _refuse_absent_operations(os, (
        "fork", "forkpty", "posix_spawn", "posix_spawnp", "system", "kill", "killpg",
        "execv", "execve", "execvp", "execvpe", "execl", "execle", "execlp", "execlpe",
        "spawnv", "spawnve", "spawnl", "spawnle", "spawnvp", "spawnvpe", "spawnlp", "spawnlpe",
        "startfile",
    ))

    status = {"op": "done", "result": None}
    try:
        compiled = compile(code, "<sandbox>", "exec")
        exec(compiled, namespace)  # noqa: S102 - running the model's program is the feature
        status["result"] = namespace.get("result")
    except BaseException as exc:  # noqa: BLE001 - every failure belongs to the model
        line = None
        tb = getattr(exc, "__traceback__", None)
        while tb is not None:
            if tb.tb_frame.f_code.co_filename == "<sandbox>":
                line = tb.tb_lineno
            tb = tb.tb_next
        status = {"op": "error", "type": type(exc).__name__,
                  "error": str(exc)[:1200] or type(exc).__name__, "line": line}

    text = out.getvalue()[:MAX_OUTPUT]
    status["stdout"] = text
    status["stderr"] = err.getvalue()[:4000]
    status["calls"] = calls
    sys.stdout, sys.stderr = real_out, real_err
    _send(status)


main()
'''


def _child_env() -> dict:
    """The smallest environment a Python child needs, and nothing that names this machine."""
    keep = {"PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUTF8": "1", "PYTHONHASHSEED": "0"}
    if os.name == "nt":
        for name in ("SystemRoot", "SYSTEMROOT", "windir", "TEMP", "TMP", "COMSPEC"):
            if name in os.environ:
                keep[name] = os.environ[name]
    return keep


def _posix_preexec(memory_bytes: int, cpu_seconds: int):
    def _apply():
        import resource
        try:
            os.setsid()
        except OSError:
            pass
        for what, value in ((resource.RLIMIT_AS, memory_bytes),
                            (resource.RLIMIT_CPU, cpu_seconds),
                            (resource.RLIMIT_CORE, 0),
                            (resource.RLIMIT_NOFILE, 48),
                            (resource.RLIMIT_FSIZE, 8 * 1024 * 1024)):
            try:
                resource.setrlimit(what, (value, value))
            except (ValueError, OSError):
                pass
    return _apply


def _kernel32_api():
    """kernel32 with the four calls this module makes, typed. Loaded once, on Windows only."""
    import ctypes
    from ctypes import wintypes as w

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateJobObjectW.restype = w.HANDLE
    api.CreateJobObjectW.argtypes = [w.LPVOID, w.LPCWSTR]
    api.SetInformationJobObject.restype = w.BOOL
    api.AssignProcessToJobObject.restype = w.BOOL
    api.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    api.TerminateJobObject.restype = w.BOOL
    api.TerminateJobObject.argtypes = [w.HANDLE, w.UINT]
    api.CloseHandle.restype = w.BOOL
    api.CloseHandle.argtypes = [w.HANDLE]
    return api


class JobObject:
    """The Windows memory cap, and the only handle to it.

    Three things live here because they are one thing: the cap, the kill of everything inside the
    job (a grandchild is inside it; `process.kill()` cannot see one), and the handle. The handle
    used to be dropped on the floor - `_windows_job` returned a string and the handle was never
    closed - so every sandbox run leaked one for the life of the engine, on the success path as
    well as the failures.

    `terminate()` ends every process in the job. `close()` releases the handle once; with
    KILL_ON_JOB_CLOSE set, closing is also what guarantees nothing survives the engine.
    """

    def __init__(self, api, handle):
        self.api = api
        self.handle = handle
        self.closed = False

    def assign(self, process) -> str:
        handle = int(getattr(process, "_handle", 0) or 0)
        if not handle:
            # `process._handle` is a CPython internal. When it is not there, the job is created
            # and cannot be used: say so, close it, and let the caller run without a cap.
            self.close()
            return "unavailable: no process handle"
        if not self.api.AssignProcessToJobObject(self.handle, handle):
            self.close()
            return "unavailable: AssignProcessToJobObject failed"
        return "job_object"

    def terminate(self) -> bool:
        if self.closed or not self.handle:
            return False
        try:
            return bool(self.api.TerminateJobObject(self.handle, 1))
        except Exception:   # noqa: BLE001 - a job that cannot be terminated is not a crash
            return False

    def close(self) -> None:
        if self.closed or not self.handle:
            return
        self.closed = True
        try:
            self.api.CloseHandle(self.handle)
        except Exception:   # noqa: BLE001
            pass


def _windows_job(process, memory_bytes: int, api=None):
    """A Job Object with a hard memory cap and kill-on-close. Returns (how it went, the job).

    Windows has no RLIMIT_AS. The equivalent is a job the child is assigned to before it runs
    any of the model's code, with a commit cap the process cannot raise because it does not own
    the job. When this cannot be set up the caller is told so - in words - rather than left
    believing a cap exists, and the job handle is closed here rather than leaked.
    """
    try:
        import ctypes
        from ctypes import wintypes as w
    except Exception as exc:  # noqa: BLE001
        return f"unavailable: {type(exc).__name__}", None

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in
                    ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                     "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class BASIC_LIMIT(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", w.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", w.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", w.DWORD),
                    ("SchedulingClass", w.DWORD)]

    class EXTENDED_LIMIT(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC_LIMIT),
                    ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    try:
        api = api if api is not None else _kernel32_api()
    except Exception as exc:  # noqa: BLE001
        return f"unavailable: {type(exc).__name__}", None

    job_handle = api.CreateJobObjectW(None, None)
    if not job_handle:
        return "unavailable: CreateJobObject failed", None
    job = JobObject(api, job_handle)
    flags = 0x100 | 0x200 | 0x2000  # PROCESS_MEMORY | JOB_MEMORY | KILL_ON_JOB_CLOSE
    info = EXTENDED_LIMIT()
    info.BasicLimitInformation.LimitFlags = flags
    info.ProcessMemoryLimit = memory_bytes
    info.JobMemoryLimit = memory_bytes
    if not api.SetInformationJobObject(job_handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
        job.close()
        return "unavailable: SetInformationJobObject failed", None
    status = job.assign(process)
    # A job that could not take the process is closed, and a closed job is not handed back: the
    # caller would hold a handle it must not use.
    return status, (None if job.closed else job)


def _kill(process, job=None) -> None:
    """Stop the child and everything it started.

    On POSIX that is the process group. On Windows `process.kill()` ends one process, and a
    program that started a child of its own leaves that child running - the probe measured
    parent_alive false, grandchild_alive true. The job object is the tree: TerminateJobObject
    ends every process assigned to it, including descendants that were created after the
    assignment.
    """
    if job is not None:
        job.terminate()
    try:
        if os.name == "posix":
            os.killpg(os.getpgid(process.pid), 9)
    except (OSError, ProcessLookupError):
        pass
    try:
        process.kill()
    except OSError:
        pass


def run_python(code: str, dispatch: Callable[[str, dict], tuple], *,
               search: Callable[[str, int], dict] | None = None,
               timeout_s: float = DEFAULT_TIMEOUT_S,
               memory_mb: int = DEFAULT_MEMORY_MB,
               max_calls: int = DEFAULT_MAX_CALLS,
               max_output: int = DEFAULT_MAX_OUTPUT,
               workdir: str | None = None) -> SandboxResult:
    """Run one program. `dispatch(name, args) -> (ok, value_or_message)` is the only way out.

    `search(query, limit)` is the catalogue, for a program that needs to look up a name while it
    runs rather than being handed every name up front.

    Never raises for anything the program did: a program that failed is a result a model can
    read and correct, not an exception that ends the chat turn. It raises only when the sandbox
    itself cannot be built, because a sandbox that silently did not start is worse than none.
    """
    if not isinstance(code, str) or not code.strip():
        return SandboxResult(ok=False, error="the program was empty", error_type="EmptyProgram")
    code = code[:20000]

    owned = workdir is None
    workdir = workdir or tempfile.mkdtemp(prefix="continuum-code-")
    os.makedirs(workdir, exist_ok=True)
    code_path = os.path.join(workdir, "program.py")
    with open(code_path, "w", encoding="utf-8") as handle:
        handle.write(code)

    memory_bytes = int(max(64, memory_mb)) * 1024 * 1024
    cpu_seconds = int(max(1, min(60, timeout_s + 5)))
    argv = [sys.executable, "-I", "-S", "-B", "-c", _CHILD_SOURCE,
            workdir, code_path, str(int(max(1, max_calls))), str(int(max_output))]

    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    started = time.monotonic()
    process = subprocess.Popen(
        argv, cwd=workdir, env=_child_env(),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        preexec_fn=_posix_preexec(memory_bytes, cpu_seconds) if os.name == "posix" else None,
        creationflags=creationflags, bufsize=0, close_fds=True)

    limits = {"wall_clock_s": timeout_s, "memory_mb": int(memory_mb), "max_calls": int(max_calls),
              "memory_enforced_by": "rlimit_as" if os.name == "posix" else "none"}
    job = None
    if os.name == "nt":
        limits["memory_enforced_by"], job = _windows_job(process, memory_bytes)

    frames: queue.Queue = queue.Queue()
    stderr_chunks: list = []

    def pump(stream, sink):
        total = 0
        try:
            while True:
                line = stream.readline()
                if not line:
                    break
                total += len(line)
                if total > max_output + 65536:
                    sink.put(("overflow", b""))
                    break
                sink.put(("line", line))
        except (OSError, ValueError):
            pass
        finally:
            sink.put(("eof", b""))

    def drain_err(stream):
        try:
            stderr_chunks.append(stream.read(8192) or b"")
        except (OSError, ValueError):
            pass

    threading.Thread(target=pump, args=(process.stdout, frames), daemon=True).start()
    threading.Thread(target=drain_err, args=(process.stderr,), daemon=True).start()

    calls: list = []
    stdout_noise: list = []
    outcome = SandboxResult(ok=False, limits=limits)
    deadline = started + max(0.5, timeout_s)
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                outcome.timed_out = True
                outcome.killed = "timeout"
                outcome.error = (
                    f"the program was stopped after the wall-clock budget of {timeout_s:g}s "
                    f"(code_mode_timeout_seconds in settings; raise it if this program needs "
                    f"longer). "
                    + (f"{len(calls)} tool calls had finished before the stop and every one of "
                       f"them is listed in calls, so nothing that ran is lost."
                       if calls else "No tool call had finished yet."))
                outcome.error_type = "Timeout"
                break
            try:
                kind, payload = frames.get(timeout=remaining)
            except queue.Empty:
                continue
            if kind == "overflow":
                outcome.killed = "output"
                outcome.error = (f"the program printed more than the output budget of "
                                 f"{max_output} characters (code_mode_max_output in settings) "
                                 f"and was stopped")
                outcome.error_type = "OutputLimit"
                break
            if kind == "eof":
                if not outcome.killed:
                    outcome.error = "the program ended without returning a result"
                    outcome.error_type = "NoResult"
                break
            line = payload.decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                frame = json.loads(line)
            except ValueError:
                # A program that writes to the real descriptor rather than through print()
                # puts its own bytes in this pipe. That is the program's output, not a frame.
                if len(stdout_noise) < 200:
                    stdout_noise.append(line[:400])
                continue
            op = frame.get("op")
            if op == "call":
                name = str(frame.get("tool") or "")
                args = frame.get("args")
                if not isinstance(args, dict):
                    args = {}
                ok, value = dispatch(name, args)
                calls.append({"tool": name, "ok": bool(ok)})
                reply = {"id": frame.get("id"), "ok": bool(ok)}
                if ok:
                    reply["result"] = value
                else:
                    reply["message"] = value if isinstance(value, str) else json.dumps(
                        value, ensure_ascii=False, default=str)[:800]
                try:
                    process.stdin.write((json.dumps(reply, ensure_ascii=False,
                                                    default=str) + "\n").encode("utf-8"))
                    process.stdin.flush()
                except (BrokenPipeError, OSError):
                    outcome.error = "the program exited while a tool was running"
                    outcome.error_type = "BrokenPipe"
                    break
                continue
            if op == "search":
                if search is None:
                    reply = {"id": 0, "ok": False,
                             "message": "the catalogue is not reachable from this program"}
                else:
                    try:
                        limit = int(frame.get("limit") or 8)
                    except (TypeError, ValueError):
                        limit = 8
                    try:
                        reply = {"id": 0, "ok": True,
                                 "result": search(str(frame.get("query") or ""), limit)}
                    except Exception as exc:  # noqa: BLE001 - the program is told, not crashed
                        reply = {"id": 0, "ok": False, "message": str(exc)[:400]}
                try:
                    process.stdin.write((json.dumps(reply, ensure_ascii=False,
                                                    default=str) + "\n").encode("utf-8"))
                    process.stdin.flush()
                except (BrokenPipeError, OSError):
                    outcome.error = "the program exited while the catalogue was searched"
                    outcome.error_type = "BrokenPipe"
                    break
                continue
            if op == "done":
                outcome.ok = True
                outcome.result = frame.get("result")
                outcome.stdout = str(frame.get("stdout") or "")[:max_output]
                break
            if op == "error":
                outcome.ok = False
                outcome.error = str(frame.get("error") or "the program failed")
                outcome.error_type = str(frame.get("type") or "Error")
                line_no = frame.get("line")
                outcome.line = int(line_no) if isinstance(line_no, int) else None
                outcome.stdout = str(frame.get("stdout") or "")[:max_output]
                break
    finally:
        # A program that is still running has already been stopped from outside; waiting for it
        # to notice would add that wait to every timed-out turn. Kill first, then reap.
        if outcome.timed_out or outcome.killed:
            _kill(process, job)
        try:
            if process.stdin and not process.stdin.closed:
                process.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            process.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            outcome.killed = outcome.killed or "cleanup"
            _kill(process, job)
            try:
                process.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                pass
        if job is not None:
            # Closed once the child has been reaped: with KILL_ON_JOB_CLOSE, this is what
            # guarantees nothing the program started outlives the run.
            job.close()
        outcome.ms = int((time.monotonic() - started) * 1000)
        outcome.calls = calls
        if stdout_noise and not outcome.stdout:
            outcome.stdout = "\n".join(stdout_noise)[:max_output]
        stderr_text = b"".join(stderr_chunks).decode("utf-8", "replace").strip()
        if stderr_text and not outcome.ok:
            # A child that died before it could send a frame - a memory cap hit at import, an
            # interpreter that never started - leaves its reason on stderr and nowhere else.
            if not outcome.error or outcome.error_type == "NoResult":
                outcome.error = stderr_text[:800]
                outcome.error_type = outcome.error_type or "ChildFailed"
        if outcome.timed_out:
            # A killed process is the evidence, and the return code says whether the cap or a
            # crash ended it. Keep it: a timeout that reads as a normal exit is a lie.
            outcome.error_type = outcome.error_type or "Timeout"
        if owned:
            shutil.rmtree(workdir, ignore_errors=True)
    return outcome
