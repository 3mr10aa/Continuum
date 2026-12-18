"""Photograph the Arena page, open and after the swap, without a mouse.

PROTO_SCREEN=5 opens the page, PROTO_ARENA_FIXTURE points it at a recorded run which fills the
page through the same fill the live path uses, and PROTO_ARENA_VIEW=swap steps that run on to the
next four. The script starts the app, finds its window by pid, draws it with PrintWindow and also
grabs the desktop, so a black window cannot pass as a frame.

It fails loudly rather than hand back a picture of nothing: a run that ends zero has a window at
least 1000x600 that belongs to the process it started, and that window has drawn something.
"""
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time

from PIL import Image, ImageDraw, ImageGrab

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
user32.SetProcessDPIAware()

PW_RENDERFULLCONTENT = 0x00000002

MIN_WIDTH = 1000
MIN_HEIGHT = 600


class Failure(Exception):
    """A check that did not pass, with the reason a person needs to fix it."""


def windows_of(pid):
    """Every visible top-level window this process owns, right now."""
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def callback(hwnd, _):
        owner = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True

    user32.EnumWindows(callback, 0)
    return found


def find_window(pid, timeout=45.0, min_width=MIN_WIDTH, min_height=MIN_HEIGHT):
    """The app's own window, by process id, waiting until it is big enough to hold the page.

    Waiting for a window to exist is not waiting for the app's window: the Slint build owns a
    16x16 helper that can be the first visible window, and photographing it produced a 74-byte
    PNG in another frame step. The wait is on the size, the largest of the windows that pass is
    the one with the page in it, and the log says how long it took so a slow start reads as slow
    rather than as missing.
    """
    deadline = time.time() + timeout
    started = time.time()
    candidates = []
    while time.time() < deadline:
        candidates = []
        for hwnd in windows_of(pid):
            x, y, w, h = rect_of(hwnd)
            candidates.append((max(0, w) * max(0, h), hwnd))
        candidates.sort(key=lambda c: c[0], reverse=True)
        if candidates and candidates[0][0] >= min_width * min_height:
            print(f"the app's window appeared after {time.time() - started:.1f}s")
            return candidates[0][1]
        time.sleep(0.5)
    print(f"no window of at least {min_width}x{min_height} appeared in {timeout:.0f}s")
    return None


def rect_of(hwnd):
    import ctypes.wintypes as wt
    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


def owner_of(hwnd):
    owner = ctypes.c_ulong()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
    return owner.value


def print_window(hwnd, width, height):
    """The window's own pixels, drawn by Windows into a bitmap we can read back."""
    import ctypes.wintypes as wt
    hdc = user32.GetWindowDC(hwnd)
    memdc = gdi32.CreateCompatibleDC(hdc)
    bitmap = gdi32.CreateCompatibleBitmap(hdc, width, height)
    gdi32.SelectObject(memdc, bitmap)
    ok = user32.PrintWindow(hwnd, memdc, PW_RENDERFULLCONTENT)

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                    ("biPlanes", wt.WORD), ("biBitCount", wt.WORD),
                    ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                    ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                    ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]

    header = BITMAPINFOHEADER()
    header.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    header.biWidth = width
    header.biHeight = -height
    header.biPlanes = 1
    header.biBitCount = 32
    buffer = ctypes.create_string_buffer(width * height * 4)
    gdi32.GetDIBits(memdc, bitmap, 0, height, buffer, ctypes.byref(header), 0)
    image = Image.frombuffer("RGBA", (width, height), buffer, "raw", "BGRA", 0, 1)
    gdi32.DeleteObject(bitmap)
    gdi32.DeleteDC(memdc)
    user32.ReleaseDC(hwnd, hdc)
    print(f"PrintWindow returned {ok}")
    return image.convert("RGB")


def drew_something(image):
    """Whether the window has more than a handful of colours in it.

    A window that never painted comes back one flat colour, which is exactly the frame
    that must not be uploaded as if it were a screenshot of the app.
    """
    colours = image.getcolors(maxcolors=64)
    return colours is None or len(colours) > 8


def main() -> int:
    if len(sys.argv) < 4:
        print("error: the exe, the fixture and the view (open or swap) are all required",
              file=sys.stderr)
        return 2
    exe = os.path.abspath(sys.argv[1])
    fixture = os.path.abspath(sys.argv[2])
    view = sys.argv[3].strip().lower()
    if view not in ("open", "swap"):
        print(f"error: '{view}' is neither open nor swap", file=sys.stderr)
        return 2
    if not os.path.exists(fixture):
        print(f"error: no fixture at {fixture}", file=sys.stderr)
        return 2
    if not os.path.exists(exe):
        print(f"error: no exe at {exe}", file=sys.stderr)
        return 2

    outdir = tempfile.mkdtemp(dir=os.environ.get("RUNNER_TEMP") or None)
    env = dict(os.environ)
    env["PROTO_SCREEN"] = "5"            # the Arena, which is otherwise a mouse-only screen
    env["PROTO_ARENA_FIXTURE"] = fixture # a recorded run, filled through the live path's own fill
    if view == "swap":
        env["PROTO_ARENA_VIEW"] = "swap" # the next four, after the swap
    env["PROTO_OPAQUE"] = "1"

    log = open(os.path.join(outdir, "app.log"), "wb")
    proc = subprocess.Popen([exe], env=env, stdout=log, stderr=log)
    try:
        hwnd = find_window(proc.pid)
        print("window found:", bool(hwnd))
        if not hwnd:
            raise Failure(f"the app started as pid {proc.pid} and opened no window in 45s")
        owner = owner_of(hwnd)
        if owner != proc.pid:
            raise Failure(f"the window belongs to pid {owner}, not the app's pid {proc.pid}")
        print("window belongs to the app: pid", owner)
        time.sleep(9)  # the fixture fill and the first paint land inside this
        x, y, w, h = rect_of(hwnd)
        print("window rect:", x, y, w, h)
        print("screen:", user32.GetSystemMetrics(0), user32.GetSystemMetrics(1))
        if w < MIN_WIDTH or h < MIN_HEIGHT:
            raise Failure(f"the window is {w}x{h}, smaller than the {MIN_WIDTH}x{MIN_HEIGHT} "
                          "this frame needs; set the display resolution before running it")
        window = print_window(hwnd, w, h)
        if not drew_something(window):
            raise Failure(f"the window drew nothing: {w}x{h} came back as "
                          f"{len(window.getcolors(maxcolors=64) or [])} colour(s)")
        window.save(os.path.join(outdir, f"arena-{view}-window.png"))
        ImageGrab.grab().save(os.path.join(outdir, f"arena-{view}-desktop.png"))
    except Failure as error:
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
    print("pictures in:", outdir)
    with open(os.path.join(outdir, "app.log"), "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            print("app:", line.rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
