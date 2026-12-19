r"""Photograph the update prompt, over a real waiting state file, with no mouse.

The prompt only appears when the updater has left a downloaded update in
data\update-state.json, so this script writes that file itself - the shape update.ps1
writes, field for field - points the app at it with PROTO_UPDATE_STATE, starts the app, and
photographs the window it opens. Nothing here is a mock of the prompt: the frame is of the
same code path a person sees when the updater has downloaded an update and stopped.

It fails loudly rather than hand back a picture of a chat page with no prompt on it, and it
prints the sentence the app drew, so the picture can be read against the words.
"""
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time

from PIL import Image, ImageGrab

import chat_shot

user32 = ctypes.windll.user32
user32.SetProcessDPIAware()

# The version the state file offers. It must be newer than the app's own version or the prompt
# is correctly suppressed, so this is the installed version plus one in the last place - the
# same rule the build follows.
NEXT_VERSION = os.environ.get("PROTO_NEXT_VERSION", "0.5.4")


def state_file(folder: str, version: str) -> str:
    """The file update.ps1 writes when an update is downloaded and waiting, and nothing else."""
    setup = os.path.join(folder, f"Continuum-Setup-{version}.exe")
    with open(setup, "wb") as handle:
        handle.write(b"MZ" + b"\0" * 4094)  # a file of the right shape, not an installer to run
    state = {
        "last_check": int(time.time()),
        "latest": version,
        "ready": version,
        "setup": setup,
        "sha256": "0" * 64,
        "size": os.path.getsize(setup),
        "downloaded_at": int(time.time()),
        "complete": True,
        "last_error": None,
        "applied": None,
        "applied_at": None,
    }
    path = os.path.join(folder, "update-state.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False)
    print("state:", path)
    print("state says: ready", version, "complete", True, "size", state["size"])
    return path


def main() -> int:
    if len(sys.argv) < 2:
        print("error: the path to the app's exe is the first argument, and none was given",
              file=sys.stderr)
        return 2
    exe = os.path.abspath(sys.argv[1])
    if not os.path.exists(exe):
        print(f"error: no exe at {exe}", file=sys.stderr)
        return 2

    outdir = tempfile.mkdtemp(dir=os.environ.get("RUNNER_TEMP") or None)
    state = state_file(outdir, NEXT_VERSION)

    env = dict(os.environ)
    env["PROTO_SCREEN"] = "0"
    env["PROTO_OPAQUE"] = "1"
    env["PROTO_UPDATE_STATE"] = state

    log = open(os.path.join(outdir, "app.log"), "wb")
    proc = subprocess.Popen([exe], env=env, stdout=log, stderr=log)
    try:
        hwnd = chat_shot.find_window(proc.pid)
        print("window found:", bool(hwnd))
        if not hwnd:
            raise chat_shot.Failure(f"the app started as pid {proc.pid} and opened no window in 45s")
        owner = chat_shot.owner_of(hwnd)
        if owner != proc.pid:
            raise chat_shot.Failure(f"the window belongs to pid {owner}, not the app's pid {proc.pid}")
        print("window belongs to the app: pid", owner)
        time.sleep(6)  # the prompt and the first paint land inside this
        x, y, w, h = chat_shot.rect_of(hwnd)
        print("window rect:", x, y, w, h)
        if w < chat_shot.MIN_WIDTH or h < chat_shot.MIN_HEIGHT:
            raise chat_shot.Failure(f"the window is {w}x{h}, smaller than the "
                                    f"{chat_shot.MIN_WIDTH}x{chat_shot.MIN_HEIGHT} this frame needs")
        window = chat_shot.print_window(hwnd, w, h)
        if not chat_shot.drew_something(window):
            raise chat_shot.Failure(f"the window drew nothing: {w}x{h}")
        window.save(os.path.join(outdir, "update-prompt-window.png"))
        ImageGrab.grab().save(os.path.join(outdir, "update-prompt-desktop.png"))
        print("shot: update-prompt-window.png", os.path.getsize(os.path.join(outdir, "update-prompt-window.png")), "bytes")
    except chat_shot.Failure as error:
        proc.terminate()
        log.close()
        print(f"error: {error}", file=sys.stderr)
        print("pictures were not kept; the app's own log follows", file=sys.stderr)
        with open(os.path.join(outdir, "app.log"), "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                print("app:", line.rstrip(), file=sys.stderr)
        return 1

    proc.terminate()
    log.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
