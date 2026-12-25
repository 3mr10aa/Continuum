"""The local model as a process the engine owns: one llama-server, on loopback, no key.

Three failures this exists to prevent.

1. A port that belongs to somebody else. The port is asked of the operating system,
   never taken from a constant, and a server that cannot bind is retried on a new one.
2. A model left running after the app closed. The child is terminated on stop, and a
   lock file lets the next engine adopt a server it did not spawn instead of starting
   a second one that holds the same 900 MiB of RAM.
3. A start that fails in silence. Every state carries the sentence that explains it,
   and a failure carries the last line the server itself wrote.

What this is not: a general-purpose process manager. One model, one child, loopback
only, and no key anywhere on the path.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import time
from pathlib import Path

from .fetch import ArtefactError, download, extract
from .manifest import (DEFAULT_MODEL, LLAMA_BUILD, LLAMA_GPU_ASSETS, LLAMA_RELEASE, MODELS,
                      backend_assets, platform_key,
                       asset_for_this_platform, model_rows, model_spec)

LOCAL_PROVIDER_ID = "continuum-local"
LOCAL_PROVIDER_NAME = "Continuum Local (no key)"


class Cancelled(ArtefactError):
    """The person stopped the download. Nothing is wrong with the machine, so it is not a
    failure: the tier goes back to "not on this machine" and the half-file is removed."""


# Said when the installer shipped a runtime and the file is not there any more. The person
# needs to know what is missing by name and what to do, in their own language: this is the
# state an interrupted install leaves, and the old wording sent them looking for a network.
INSTALL_INCOMPLETE = (
    "التركيب ناقص: ملف تشغيل الموديل المحلي مش موجود ({path}). "
    "النسخة دي اتسطّبت ناقصة، فالمحرك مش هيعرف يشغّل الموديل المحلي من غير نت. "
    "شغّل المشبّك تاني وسيبه يخلص من غير ما تقفل التطبيق، ولو الملف لسه ناقص نزّل النسخة من جديد."
)


def choice_path(models_dir) -> Path:
    """Where the chosen tier is kept: beside the runtime's own state, not among the weights."""
    return Path(models_dir).parent / "local_runtime" / "choice.json"


def read_choice(models_dir, default: str = DEFAULT_MODEL) -> str:
    """The tier this machine chose, or the default when nothing valid was ever chosen.

    A choice naming a model this build does not pin is not a reason to refuse to start the
    engine: the app falls back to the default and the screen shows which one is loaded.
    """
    try:
        data = json.loads(choice_path(models_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    model = str(data.get("model") or "")
    return model if model in MODELS else default


def write_choice(models_dir, model_id: str) -> None:
    """Remember the choice across restarts, written whole or not at all."""
    path = choice_path(models_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"model": model_id}), encoding="utf-8")
    tmp.replace(path)


def _default_threads() -> int:
    """A cap, not the core count: past four threads a small model gets slower, and this
    app may be sharing the machine with the person's real work."""
    return max(1, min(4, os.cpu_count() or 1))



def server_argv(binary: str, weights, model_id: str, port: int, context: int,
                threads: int, gpu_layers: int, chat_template_kwargs: dict | None) -> list[str]:
    r"""The command line for llama-server, with every path absolute.

    The child is started with its cwd set to the binary's own directory, because that is
    where the Windows build keeps its DLLs. A weights path relative to the engine's
    directory then points at nothing: llama-server said "failed to load model from
    data\models\Qwen3-0.6B-Q4_K_M.gguf" about a file that was there, 396,705,472 bytes,
    with the manifest's sha256. The path is resolved here instead.
    """
    argv = [binary, "-m", str(Path(weights).resolve()), "-c", str(context), "-t", str(threads),
            "-ngl", str(gpu_layers), "--host", "127.0.0.1", "--port", str(port),
            # --jinja makes the server build the prompt with the chat template the GGUF
            # carries (tokenizer.chat_template: 4905 characters, <|im_start|>system).
            # Without it the messages are laid out by the server's own fallback, and a
            # 0.6B handed "system ... user ..." as flat text answers by continuing the
            # system line: measured twice on windows-latest, "بالعربية وباختصار." then
            # "بالعربية، جدول كميات للخرسانة." - the request was right both times.
            "--jinja",
            "--no-webui", "-np", "1", "-a", model_id,
            # A cap, so a model that never emits an end token cannot write until the
            # context is full while the person watches a cursor blink, and greedy
            # decoding because that is how this model was measured: at the server's
            # default 0.8 it wanders off the question.
            "-n", "512", "--temp", "0"]
    if chat_template_kwargs:
        argv += ["--chat-template-kwargs", json.dumps(chat_template_kwargs)]
    return argv


class LocalRuntime:
    """Owns the weights, the binary and the child process. Safe to call from any thread."""

    def __init__(self, *, models_dir: Path, llama_dir: Path, model: str = DEFAULT_MODEL,
                 binary: str = "", threads: int = 0, context: int = 0, gpu_layers: int = 0,
                 allow_download: bool = True, start_timeout: float = 180.0,
                 idle_seconds: float = 600.0, runlog=None, install_root: Path | None = None):
        self.models_dir = Path(models_dir)
        self.llama_dir = Path(llama_dir)
        self._install_root = Path(install_root) if install_root is not None else None
        self.model_id = model
        self.spec = model_spec(model)  # an unknown id raises with the list of the ones that exist
        self.binary_override = binary
        self.threads = threads or _default_threads()
        self.context = context or int(self.spec.get("context") or 2048)
        self.gpu_layers = gpu_layers
        self.allow_download = allow_download
        # Which backend is tried first. Empty means the CPU build, which is what ships
        # today; "vulkan" is only ever set from a measurement, never from a guess.
        self.preferred_backend = (os.environ.get("CONTINUUM_LOCAL_BACKEND", "") or "").strip().lower()
        # True when a download was refused because the machine has no network: the screen says
        # that in his language instead of printing a transport exception.
        self._offline = False
        self.start_timeout = start_timeout
        self.idle_seconds = idle_seconds
        self.runlog = runlog
        self.runtime_dir = self.models_dir.parent / "local_runtime"
        self.log_path = self.runtime_dir / "server.log"
        self.state_path = self.runtime_dir / "state.json"
        self._lock = threading.RLock()
        self._prepare_thread: threading.Thread | None = None
        self._watch_thread: threading.Thread | None = None
        self._proc: subprocess.Popen | None = None
        self._log_handle = None
        self._pid: int | None = None
        self._port: int | None = None
        self._base_url = ""
        self._state = "absent"
        self._error = ""
        self._note = ""
        self._progress = {"received": 0, "total": 0}
        self._cancel = threading.Event()
        self._last_used = 0.0

    # ---- what a caller asks ------------------------------------------------
    @property
    def base_url(self) -> str:
        return self._base_url

    def ready(self) -> bool:
        return self._state == "ready" and bool(self._base_url)

    def artifacts_ready(self) -> bool:
        """Both pieces are on this machine: the binary and the weights. Nothing is loaded yet."""
        return bool(self.binary_path) and self._weights_ok()

    def touch(self) -> None:
        self._last_used = time.time()

    def available(self) -> list[dict]:
        """Every tier this build can run, and which of them is on this machine already.

        The screen reads this instead of keeping its own list: there is one place a model is
        pinned, and one place the person picks from.
        """
        return model_rows(self.models_dir, self.model_id)

    def select(self, model_id: str) -> dict:
        """Point the runtime at another tier and say what the machine still needs.

        One child holds one set of weights, so a server that is up is stopped first: the next
        question starts the chosen model. A download already in flight is not abandoned
        halfway - two weights files arriving at once is two 400 MiB writes and a state
        nobody can read, so the person is told to let it finish instead.
        """
        spec = model_spec(model_id)  # an unknown id raises with the list of the ones that exist
        with self._lock:
            if self._state == "preparing":
                raise RuntimeError("the model that is downloading has to finish first")
            if model_id == self.model_id:
                return self.status()
        self.stop()  # a running server holds the old weights
        with self._lock:
            self.model_id = model_id
            self.spec = spec
            self.context = int(spec.get("context") or self.context or 2048)
            self._error = ""
            self._cancel.clear()
            self._progress = {"received": 0, "total": 0}
            on_disk = self._weights_ok()
            self._state = "stopped" if on_disk else "absent"
            # The card prints this line as it is, so it is the product's own language: the
            # interface is Arabic, and an English sentence in a Settings row is the defect
            # Amr named on 15 Dec. The model's own name stays Latin because it is a file name.
            mib = int(spec["bytes"]) / (1 << 20)
            self._note = (f"{spec['display']} جاهز على القرص ({mib:.0f} ميجا)"
                          if on_disk else
                          f"{spec['display']} مش على الجهاز لسه؛ بيتحمّل لما تختاره")
            self._write_state()
            self._record("local_model_selected", {"model": model_id, "downloaded": on_disk})
            return self.status()

    def status(self) -> dict:
        with self._lock:
            return {
                "provider": LOCAL_PROVIDER_ID,
                "state": self._state,
                "model": self.model_id,
                "display": self.spec.get("display", self.model_id),
                "base_url": self._base_url,
                "port": self._port,
                "pid": self._pid,
                "threads": self.threads,
                "context": self.context,
                "weights_bytes": int(self.spec.get("bytes") or 0),
                "weights_path": str(self.weights_path),
                "weights_present": self.weights_path.exists(),
                "binary": self.binary_path or "",
                "models": self.available(),
                "progress": dict(self._progress),
                "error": self._error,
                "offline": self._offline,
                "note": self._note,
                "measured": self.spec.get("measured", {}),
                "last_used": self._last_used,
                "idle_seconds": self.idle_seconds,
            }

    # ---- artefacts ---------------------------------------------------------
    @property
    def weights_path(self) -> Path:
        return self.models_dir / str(self.spec["file"])

    def payload_dir(self) -> Path:
        """The runtime the installer ships, which is not under the data folder.

        The setup puts llama.cpp at {app}\\llama\\<build>; the engine's own llama_dir is
        {app}\\data\\llama\\<build>, which is where a downloaded one lands. The launcher names the
        payload's binary through CONTINUUM_LOCAL_LLAMA_BINARY, so a normal start finds it - but an
        engine started any other way, or one whose launcher ran before the payload existed, looked
        only in the data folder and concluded the runtime was missing. That is the folder an
        install writes, so it is checked as well.
        """
        return self.models_dir.parent.parent / "llama" / LLAMA_BUILD

    def install_root(self) -> Path:
        """The folder this engine runs from: {app}, the folder above continuum_mcp.

        The setup puts llama.cpp at {app}\\llama\\<build>. Deriving that from the models folder
        was right on a default install and blind everywhere else: the models folder is
        {app}\\data\\models by default, so moving it (CONTINUUM_LOCAL_MODELS_DIR) moved the
        engine's idea of where the install is, the shipped runtime went invisible, and the chat
        answered from a keyless provider instead of the model on the person's disk. The engine
        knows where it itself lives, so it asks that too.
        """
        if self._install_root is not None:
            return self._install_root
        return Path(__file__).resolve().parents[2]

    def install_payload_dir(self) -> Path:
        """The runtime folder an install writes, found from the engine's own location."""
        return self.install_root() / "llama" / LLAMA_BUILD

    def payload_binary(self) -> Path | None:
        asset = asset_for_this_platform()
        if asset is None:
            return None
        for folder in (self.payload_dir(), self.install_payload_dir()):
            candidate = folder / asset["binary"]
            if candidate.exists():
                return candidate
        return None

    @property
    def binary_path(self) -> str:
        if self.binary_override:
            return self.binary_override
        asset = asset_for_this_platform()
        if asset is None:
            return ""
        found = sorted(self.llama_dir.rglob(asset["binary"]))
        if found:
            return str(found[0])
        shipped = self.payload_binary()
        return str(shipped) if shipped else ""

    def _binary_for(self, backend: str) -> str:
        """The llama-server of one backend, if that build is on this machine."""
        if backend == "cpu":
            return self.binary_path
        asset = LLAMA_GPU_ASSETS.get(platform_key())
        if not asset or asset.get("backend") != backend:
            return ""
        found = sorted((self.llama_dir / backend).rglob(asset["binary"]))
        return str(found[0]) if found else ""

    def _backend_note(self, text: str) -> None:
        """One line in the server's own log saying which backend ran, or why one did not."""
        try:
            self.runtime_dir.mkdir(parents=True, exist_ok=True)
            with open(self.log_path, "ab") as handle:
                handle.write(f"=== backend {time.strftime('%Y-%m-%dT%H:%M:%S%z')} {text}\n".encode())
        except OSError:
            pass
        self._record("local_runtime_backend", {"text": text})

    def _weights_ok(self) -> bool:
        """Size only on the fast path. The hash is checked once, when the file is written;
        re-hashing 378 MiB on every app start is a disk read the person did not ask for."""
        path = self.weights_path
        return path.exists() and path.stat().st_size == int(self.spec["bytes"])

    def _refuse_offline(self, what: str) -> None:
        """Nothing is downloaded on a machine with no network.

        The attempt is the defect: offline, a download waits for DNS, fails with
        `ConnectError: [Errno 11001] getaddrinfo failed`, and that English exception reached the
        screen beside a «التحميل وقف» label. Asking first costs a second and says something true.
        """
        from .. import netcheck
        if not netcheck.online():
            self._offline = True
            raise ArtefactError(f"{what} was not downloaded: this machine has no network")

    def _ensure_binary(self) -> str:
        existing = self.binary_path
        if existing:
            return existing
        asset = asset_for_this_platform()
        if asset is None:
            raise ArtefactError(f"No pinned llama.cpp build for this platform ({os.name}).")
        # An installed copy that has lost its runtime. Downloading cannot repair it on a machine
        # with no network - and that is exactly the machine this message is for: it used to say
        # "the llama.cpp runtime was not downloaded: this machine has no network", which reads as
        # "you need the internet" when the truth is "the install is incomplete". Both places are
        # checked, because a moved models folder used to hide the install's own folder entirely.
        for folder in (self.install_payload_dir(), self.payload_dir()):
            if folder.is_dir():
                raise ArtefactError(INSTALL_INCOMPLETE.format(path=str(folder / asset["binary"])))
        if not self.allow_download:
            raise ArtefactError("The llama.cpp runtime is not on this machine and downloads are turned off.")
        self._refuse_offline("the llama.cpp runtime")
        url = LLAMA_RELEASE.format(build=LLAMA_BUILD, asset=asset["asset"])
        archive = self.runtime_dir / asset["asset"]
        download(url, archive, expected_bytes=asset["bytes"], expected_sha256=asset["sha256"],
                 progress=self._progress_from(f"llama.cpp {LLAMA_BUILD}"))
        binary = extract(archive, self.llama_dir, binary_name=asset["binary"])
        archive.unlink(missing_ok=True)
        self._record("local_runtime_binary", {"build": LLAMA_BUILD, "binary": str(binary)})
        return str(binary)

    def _ensure_weights(self) -> Path:
        if self._weights_ok():
            return self.weights_path
        if not self.allow_download:
            raise ArtefactError(f"{self.spec['file']} is not on this machine and downloads are turned off.")
        self._refuse_offline(self.spec["file"])
        download(str(self.spec["url"]), self.weights_path, expected_bytes=int(self.spec["bytes"]),
                 expected_sha256=str(self.spec["sha256"]), progress=self._progress_from(str(self.spec["display"])))
        self._record("local_runtime_weights", {"model": self.model_id, "bytes": int(self.spec["bytes"]),
                                               "sha256": self.spec["sha256"]})
        return self.weights_path

    def _progress_from(self, label: str):
        def report(received: int, total: int) -> None:
            with self._lock:
                if self._cancel.is_set():
                    # Raised inside the download's own loop, so the file stops arriving
                    # immediately instead of at the end of a gigabyte.
                    raise Cancelled("cancelled by the person")
                self._progress = {"received": received, "total": total}
                self._note = f"{label}: {received / (1 << 20):.0f} of {total / (1 << 20):.0f} MiB"
        return report

    def prepare(self, *, wait: bool = False) -> dict:
        """Get the binary and the weights onto the machine. Downloads in the background by
        default: a 378 MiB fetch must not hold the caller's request open."""
        with self._lock:
            if self._weights_ok() and self.binary_path:
                # Only a state that says nothing about a running server may be rewritten here.
                # Asking to prepare while the model is answering must not make it look stopped.
                if self._state in ("absent", "preparing", "failed"):
                    self._state, self._note = "stopped", "the model is on this machine; it is not running"
                return self.status()
            if self._state == "preparing" and self._prepare_thread and self._prepare_thread.is_alive():
                if not wait:
                    # One start at a time. A second press while a download is in flight does not
                    # start a second one, and says so rather than looking like a press that did
                    # nothing - four failures in a row in one log came from exactly this.
                    self._note = "في تحميل شغّال بالفعل — استنى يخلص أو أوقفه"
                    return self.status()
            else:
                self._cancel.clear()
                self._state, self._error = "preparing", ""
                self._prepare_thread = threading.Thread(target=self._prepare_worker, name="continuum-local-prepare",
                                                        daemon=True)
                self._prepare_thread.start()
                if not wait:
                    return self.status()
        if wait:
            self._prepare_thread.join()
        return self.status()

    def _prepare_worker(self) -> None:
        try:
            self._ensure_binary()
            self._ensure_weights()
            with self._lock:
                self._state = "stopped"
                self._note = f"{self.spec['display']} is ready on disk ({self.spec['bytes'] / (1 << 20):.0f} MiB)"
        except Cancelled:
            with self._lock:
                self._state = "stopped" if self._weights_ok() else "absent"
                self._error = ""
                self._note = "اتلغى التحميل، والملف الناقص اتشال"
                self._progress = {"received": 0, "total": 0}
                self._drop_partial()
            self._record("local_runtime_cancelled", {"model": self.model_id})
        except Exception as exc:  # noqa: BLE001 - the sentence is the product here
            with self._lock:
                self._state, self._error = "failed", f"{type(exc).__name__}: {exc}"
            self._record("local_runtime_failed", {"stage": "prepare", "error": self._error})

    def _drop_partial(self) -> None:
        """Every half-file a stopped download leaves, in both places one can be left.

        The weights land in the models folder and the llama.cpp archive lands in the
        runtime folder; both are written as `.part`, and a cancel that removed only the
        weights left the archive's own partial behind - tens of megabytes, which is the
        same complaint as a gigabyte in miniature.
        """
        weights = self.weights_path
        candidates = [weights.with_suffix(weights.suffix + ".part"),
                      weights.with_suffix(weights.suffix + ".rejected")]
        try:
            if self.runtime_dir.exists():
                candidates += [p for p in self.runtime_dir.iterdir()
                               if p.suffix in (".part", ".rejected")]
        except OSError:
            pass
        for path in candidates:
            try:
                path.unlink()
            except OSError:
                pass

    def cancel(self) -> dict:
        """Stop the download the person started, and leave nothing of it behind.

        The worker is asked, not killed: the progress callback raises at its next tick, the
        partial file is removed, and the tier goes back to "not on this machine" - the same
        state the row was in before the press. Cancelling when nothing is downloading is a
        no-op that answers with the current state, not an error.
        """
        with self._lock:
            if self._state != "preparing":
                return self.status()
            self._cancel.set()
            thread = self._prepare_thread
        if thread is not None and thread.is_alive():
            thread.join(20)
        with self._lock:
            if self._state == "preparing":
                # The worker is still inside a hash or a write it cannot interrupt; say so
                # rather than claim a state the disk does not have.
                self._note = "بيتوقف…"
                return self.status()
            self._state = "stopped" if self._weights_ok() else "absent"
            self._error = ""
            self._note = "اتلغى التحميل، والملف الناقص اتشال"
            self._progress = {"received": 0, "total": 0}
            self._drop_partial()
            self._record("local_runtime_cancelled", {"model": self.model_id})
            return self.status()

    # ---- deleting what was downloaded ---------------------------------------
    def _owned_roots(self) -> list:
        """The folders this runtime owns, resolved. A delete may not reach outside them."""
        roots = []
        for root in (self.models_dir, self.llama_dir, self.runtime_dir):
            try:
                roots.append(Path(root).resolve())
            except OSError:
                continue
        return roots

    @staticmethod
    def _inside(path: Path, roots) -> bool:
        """True when `path`, resolved, is one of the roots or sits under one of them."""
        try:
            resolved = Path(path).resolve()
        except OSError:
            return False
        return any(resolved == root or root in resolved.parents for root in roots)

    def _sweep(self, target: Path, roots) -> tuple:
        """Unlink one file or one tree, and count only the bytes that really left the disk.

        Two rules this exists for. A symlink is unlinked as a link and counts as nothing:
        `stat` follows it, so counting with `stat` would report the target's size while the
        target stayed on disk - a number that lies about space that never came back. And a
        directory is checked against the roots *before* it is walked, because on Windows a
        junction is a directory that is not a symlink: walking first would enumerate
        whatever it points at, refuse every path inside it, and put the lot in the answer.
        """
        target = Path(target)
        if not target.exists() and not target.is_symlink():
            return 0, []
        if not self._inside(target, roots):
            return 0, [str(target)]
        freed, refused = 0, []
        if target.is_symlink():
            try:
                target.unlink()
            except OSError as exc:
                refused.append(f"{target}: {exc}")
            return freed, refused
        if not target.is_dir():
            try:
                size = target.lstat().st_size
                target.unlink()
                freed += size
            except OSError as exc:
                refused.append(f"{target}: {exc}")
            return freed, refused
        dirs = []
        stack = [target]
        while stack:
            current = stack.pop()
            if not self._inside(current, roots):
                # Never walked: a junction to a profile would otherwise be enumerated whole.
                refused.append(str(current))
                continue
            dirs.append(current)
            try:
                entries = sorted(current.iterdir())
            except OSError as exc:
                refused.append(f"{current}: {exc}")
                continue
            for path in entries:
                if path.is_symlink():
                    try:
                        path.unlink()
                    except OSError as exc:
                        refused.append(f"{path}: {exc}")
                    continue
                if path.is_dir():
                    stack.append(path)
                    continue
                if not path.is_file():
                    continue
                if not self._inside(path, roots):
                    refused.append(str(path))
                    continue
                try:
                    size = path.lstat().st_size
                    path.unlink()
                    freed += size
                except OSError as exc:
                    refused.append(f"{path}: {exc}")
        for path in sorted(dirs, key=lambda p: len(p.parts), reverse=True):
            try:
                path.rmdir()
            except OSError:
                pass
        return freed, refused

    def delete(self) -> dict:
        """Remove what this machine downloaded for the local model, and answer with the bytes
        that actually came off the disk rather than the size the manifest advertises.

        Narrow: it removes only inside the folders the runtime owns, so a corrupted choice or
        a spec naming `../..` cannot turn a delete into a delete of something else. Repeatable:
        a second press on an engine that is already gone answers zero bytes instead of raising,
        because the button's second press and a person's impatience both produce that call.
        """
        self.stop()
        with self._lock:
            self._cancel.set()
            thread = self._prepare_thread
        if thread is not None and thread.is_alive():
            thread.join(20)
        roots = self._owned_roots()
        freed, refused = 0, []
        for target in (self.weights_path, self.llama_dir):
            n, r = self._sweep(target, roots)
            freed += n
            refused += r
        # The runtime folder's own contents, one at a time: the folder itself stays, because
        # the state that says "nothing is here" is written into it.
        try:
            inside = sorted(self.runtime_dir.iterdir()) if self.runtime_dir.exists() else []
        except OSError:
            inside = []
        for path in inside:
            n, r = self._sweep(path, roots)
            freed += n
            refused += r
        with self._lock:
            self._state, self._error = "absent", ""
            self._progress = {"received": 0, "total": 0}
            self._pid = self._port = None
            self._base_url = ""
            self._note = (f"اتمسح المحرّك المحلي، ورجع {freed / (1 << 20):.0f} ميجا" if freed
                          else "مفيش حاجة تتمسح، المحرّك مش على الجهاز")
        self._record("local_runtime_deleted", {"bytes": freed, "refused": refused[:5]})
        return {**self.status(), "deleted_bytes": freed, "refused": refused}

    # ---- the child ---------------------------------------------------------
    def ensure(self) -> dict:
        """Ready to answer: artefacts present, one server listening. Idempotent."""
        with self._lock:
            if self.ready() and self._health():
                self.touch()
                return self.status()
            if not (self._weights_ok() and self.binary_path):
                status = self.prepare(wait=False)
                if status["state"] != "stopped":
                    return status  # still downloading: the caller says so, it does not wait
        self.prepare(wait=True)
        with self._lock:
            if not (self._weights_ok() and self.binary_path):
                return self.status()
            return self._start_locked()

    def _free_port(self) -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            return int(probe.getsockname()[1])

    def _health(self, port: int | None = None) -> bool:
        import httpx
        port = port or self._port
        if not port:
            return False
        try:
            with httpx.Client(timeout=2.0) as client:
                response = client.get(f"http://127.0.0.1:{port}/health")
            return response.status_code == 200
        except Exception:
            return False

    def _tail(self, lines: int = 6) -> str:
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        kept = [line for line in text.splitlines() if line.strip()][-lines:]
        return " | ".join(kept)

    def _orphans(self) -> list[int]:
        """Servers left running on this machine's own weights that this engine does not own.

        A killed engine leaves its child behind, and the next run starts a second copy of the
        same 1.1 GB model: on 25 December two were alive at once, the machine ran out of
        memory, one was killed, and the chat answered the person with
        `continuum-local ... stream failed: ConnectError` - an internal failure shown as a
        product error. A server whose command line names this models folder can only be a
        leftover from this app, so it is stopped before another one starts.
        """
        weights = str(self.weights_path)
        found: list[int] = []
        proc = Path("/proc")
        if not proc.is_dir():
            return found
        for entry in proc.iterdir():
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            if pid == os.getpid() or (self._proc is not None and pid == self._proc.pid):
                continue
            try:
                raw = (entry / "cmdline").read_bytes()
            except OSError:
                continue
            line = raw.replace(b"\x00", b" ").decode("utf-8", "replace")
            if "llama-server" not in line or weights not in line:
                continue
            found.append(pid)
        return found

    def _stop_orphans(self) -> list[int]:
        stopped: list[int] = []
        for pid in self._orphans():
            try:
                os.kill(pid, 15)
                stopped.append(pid)
            except OSError:
                continue
        if stopped:
            self._record("local_runtime_orphans_stopped", {"pids": stopped,
                                                           "why": "a second copy of the same weights"})
            time.sleep(1.0)
        return stopped

    def _context_ladder(self) -> list[int]:
        """The context sizes to try, largest first, ending at the smallest that is useful.

        The manifest's number is a ceiling, not an order. On 25 December the 1.7B was pinned
        at 8192 on a machine with 1,992 MiB of memory: llama-server printed
        `failed to fit model into system memory by reducing context, abort`, and the chat
        answered with an internal connection error. The number that works is the largest one
        this machine actually starts with, and it is printed rather than assumed.
        """
        ceiling = int(self.context or 0) or 2048
        steps = [ceiling]
        for smaller in (4096, 2048):
            if smaller < ceiling and smaller not in steps:
                steps.append(smaller)
        return steps

    def _start_locked(self) -> dict:
        reclaimed = self._reclaim()
        if reclaimed:
            return self.status()
        self._stop_orphans()
        weights = self.weights_path
        # The ceiling as it was before any step down, so the record says what was asked for
        # and what the machine gave, not the same number twice.
        ceiling = int(self.context or 0) or 2048
        tried: list[str] = []
        for backend, _asset in backend_assets(self.preferred_backend):
            binary = self._binary_for(backend)
            if not binary:
                tried.append(f"{backend}: its build is not on this machine")
                self._backend_note(f"{backend} skipped: its build is not on this machine")
                continue
            started = False
            for context in self._context_ladder():
                self.context = context
                if self._start_one(backend, binary, weights):
                    started = True
                    break
                # The reason a start failed is usually memory, and the next rung is the
                # answer to it: one step down is a real attempt, not a guess at a number.
                self._record("local_runtime_context_step_down",
                             {"context": context, "why": self._error[:200]})
            if started:
                self._record("local_runtime_context_fitted",
                             {"context": self.context, "ceiling": ceiling})
                return self.status()
            tried.append(f"{backend}: {self._error}")
            self._backend_note(f"{backend} failed, trying the next backend: {self._error}")
        # No context fits this model on this machine. The smallest tier is the next real
        # attempt, not a guess: it is a different file with its own size, and the person is
        # told which model is answering and why the big one did not.
        from .manifest import DEFAULT_MODEL, model_spec
        if self.model_id != DEFAULT_MODEL:
            small = model_spec(DEFAULT_MODEL)
            small_path = Path(self.models_dir) / str(small.get("file") or "")
            if small_path.exists():
                big, big_context = self.model_id, ceiling
                self.model_id, self.spec = DEFAULT_MODEL, small
                self.context = int(small.get("context") or 2048)
                self._record("local_runtime_model_step_down",
                             {"from": big, "to": DEFAULT_MODEL, "context_was": big_context,
                              "why": "no context of the bigger model fits in this machine's memory"})
                for backend, _asset in backend_assets(self.preferred_backend):
                    binary = self._binary_for(backend)
                    if binary and self._start_one(backend, binary, self.weights_path):
                        return self.status()
        with self._lock:
            self._state = "failed"
            self._error = ("no backend started the model: " + "; ".join(tried)) if tried else self._error
        self._record("local_runtime_failed", {"stage": "start", "error": self._error, "tried": tried})
        return self.status()

    def _start_one(self, backend: str, binary: str, weights) -> bool:
        """Start one backend and wait for it. True means it answered; False means try the next.

        The wait is a deadline, not a hope: a card that hangs, a driver that loads the model
        and never answers, and a missing DLL all end the same way - this backend is stopped,
        the reason is written down, and the next one starts.
        """
        for attempt in range(2):
            port = self._free_port()
            argv = server_argv(binary, weights, self.model_id, port, self.context,
                               self.threads, self.gpu_layers, self.spec.get("chat_template_kwargs"))
            self.runtime_dir.mkdir(parents=True, exist_ok=True)
            self._log_handle = open(self.log_path, "ab")
            self._log_handle.write(f"\n=== {time.strftime('%Y-%m-%dT%H:%M:%S%z')} [{backend}] {' '.join(argv)}\n".encode())
            self._log_handle.flush()
            popen_kwargs = {"cwd": str(Path(binary).parent), "stdout": self._log_handle,
                            "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL}
            if os.name == "nt":
                popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            self._state = "starting"
            self._proc = subprocess.Popen(argv, **popen_kwargs)
            self._pid, self._port = self._proc.pid, port
            self._base_url = f"http://127.0.0.1:{port}/v1"
            deadline = time.time() + self.start_timeout
            while time.time() < deadline:
                if self._proc.poll() is not None:
                    break
                if self._health(port):
                    self._state = "ready"
                    self._error = ""
                    self._note = (f"{self.spec['display']} answering on 127.0.0.1:{port}, "
                                  f"{self.threads} thread(s), context {self.context}, {backend} backend")
                    self.touch()
                    self._write_state()
                    self._record("local_runtime_started", {"model": self.model_id, "port": port,
                                                           "threads": self.threads,
                                                           "context": self.context, "backend": backend})
                    self._backend_note(f"{backend} answered /health and is serving: {binary}")
                    self._start_watchdog()
                    return True
                time.sleep(0.2)
            tail = self._tail()
            self._stop_child()
            self._error = (f"llama-server did not answer within {int(self.start_timeout)}s "
                           f"on the {backend} backend (attempt {attempt + 1}). Last line: {tail}")
            if "address already in use" not in tail.lower():
                break
        return False

    def _write_state(self) -> None:
        try:
            self.runtime_dir.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps({"pid": self._pid, "port": self._port,
                                                   "base_url": self._base_url, "model": self.model_id}),
                                       encoding="utf-8")
        except OSError:
            pass

    def _reclaim(self) -> bool:
        """Adopt a server an earlier engine left running, or clear a lock that points nowhere.
        A second llama-server on the same weights is 900 MiB the person paid for twice."""
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        pid, port, model = state.get("pid"), state.get("port"), state.get("model")
        if not (isinstance(port, int) and pid and model == self.model_id):
            self.state_path.unlink(missing_ok=True)
            return False
        alive = False
        try:
            os.kill(int(pid), 0)
            alive = True
        except OSError:
            alive = False
        if alive and self._health(port):
            self._pid, self._port = int(pid), port
            self._base_url = f"http://127.0.0.1:{port}/v1"
            self._state = "ready"
            self._note = f"adopted the server an earlier run left on 127.0.0.1:{port}"
            self.touch()
            self._record("local_runtime_adopted", {"pid": pid, "port": port})
            self._start_watchdog()
            return True
        self.state_path.unlink(missing_ok=True)
        return False

    def _start_watchdog(self) -> None:
        if not self.idle_seconds or (self._watch_thread and self._watch_thread.is_alive()):
            return
        self._watch_thread = threading.Thread(target=self._watch, name="continuum-local-idle", daemon=True)
        self._watch_thread.start()

    def _watch(self) -> None:
        while True:
            time.sleep(30)
            with self._lock:
                if self._state != "ready":
                    return
                if self.idle_seconds and self._last_used and time.time() - self._last_used > self.idle_seconds:
                    self._stop_child()
                    self._state = "stopped"
                    self._note = (f"stopped after {int(self.idle_seconds)}s idle: the model's memory "
                                  "goes back to the machine")
                    self._record("local_runtime_idle_stop", {"model": self.model_id})
                    return

    def _stop_child(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        elif self._pid and self._proc is None:
            try:
                os.kill(int(self._pid), 15)
            except OSError:
                pass
        if self._log_handle is not None:
            try:
                self._log_handle.close()
            except OSError:
                pass
            self._log_handle = None
        self._pid = self._port = None
        self._base_url = ""
        self.state_path.unlink(missing_ok=True)

    def stop(self) -> None:
        with self._lock:
            self._stop_child()
            if self._state == "ready":
                self._state = "stopped"
                self._note = "stopped on request"

    def warm(self) -> dict:
        """Bring the artefacts onto the machine without starting anything: no RAM is held
        until the person actually asks a question."""
        return self.prepare(wait=False)

    def _record(self, event: str, payload: dict) -> None:
        if self.runlog is None:
            return
        try:
            self.runlog.append({"event": event, **payload})
        except Exception:
            pass
