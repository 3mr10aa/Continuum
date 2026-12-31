"""Photograph the Settings screen with PROTO_SCREEN=7, without a mouse.

The shell opens on Settings by itself when PROTO_SCREEN=7 is set, and runs the same
three engine loads a table click would, so the page is full rather than empty when the
picture is taken. This script starts the app, finds its window by pid, draws it with
PrintWindow, and also grabs the desktop, so a black window cannot pass as a frame.

Nothing here decides whether the screen is right. It produces the picture and prints the
engine's own answer for the row, so the frame can be checked against the numbers.
"""
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

from PIL import Image, ImageGrab

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
user32.SetProcessDPIAware()

PW_RENDERFULLCONTENT = 0x00000002


# The smallest window this app can draw a page in. The Slint build owns a 16x16 helper window
# that is visible before the page is, and it is the first visible window of the process: run
# 52928922510 photographed it and saved a 74-byte PNG as `settings-window.png`. `about_shot.py`
# learned this first and waits on the size; these are its numbers, and the wait belongs here too.
MIN_WIDTH = 1000
MIN_HEIGHT = 600


def find_window(pid, timeout=30.0):
    """The app's own top-level window, by process id, waiting until one is big enough to be it."""
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def callback(hwnd, _):
        owner = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            found.append(hwnd)
            return False
        return True

    deadline = time.time() + timeout
    best = (0, 0)
    while time.time() < deadline:
        found.clear()
        user32.EnumWindows(callback, 0)
        for hwnd in found:
            _, _, w, h = rect_of(hwnd)
            if w >= MIN_WIDTH and h >= MIN_HEIGHT:
                return hwnd
            best = max(best, (w, h))
        time.sleep(0.5)
    print(f"no window of {pid} reached {MIN_WIDTH}x{MIN_HEIGHT} in {timeout}s; "
          f"the largest was {best[0]}x{best[1]}")
    return None


def rect_of(hwnd):
    rect = ctypes.wintypes.RECT() if hasattr(ctypes, "wintypes") else None
    import ctypes.wintypes as wt
    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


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


def engine_local(endpoint, token):
    request = urllib.request.Request(endpoint + "/v1/local",
                                     headers={"Authorization": "Bearer " + token})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def main() -> int:
    exe = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        "ui", "slint", "target", "release", "continuum-ui.exe")
    outdir = tempfile.mkdtemp(dir=os.environ.get("RUNNER_TEMP") or None)
    env = dict(os.environ)
    # Which screen to open, so one script photographs more than one page. Settings is 7 and
    # the keys page is 4; the picture's name follows the screen so a step can collect its own.
    screen = sys.argv[2].strip() if len(sys.argv) > 2 else "7"
    env["PROTO_SCREEN"] = screen
    env["PROTO_OPAQUE"] = "1"
    session_path = env.get("PROTO_SESSION", "")
    endpoint, token = "", ""
    if session_path and os.path.exists(session_path):
        with open(session_path, encoding="utf-8") as handle:
            session = json.load(handle)
        endpoint = session.get("endpoint", "")
        token = session.get("token", "")
        print("engine endpoint:", endpoint, "pid:", session.get("pid"))
    try:
        local = engine_local(endpoint, token)
        print("engine /v1/local:", json.dumps(local)[:1500])
    except Exception as error:  # noqa: BLE001 - the message is the evidence
        print("engine /v1/local failed:", type(error).__name__, error)

    log = open(os.path.join(outdir, "app.log"), "wb")
    proc = subprocess.Popen([exe], env=env, stdout=log, stderr=log)
    hwnd = find_window(proc.pid)
    print("window found:", bool(hwnd))
    if not hwnd:
        proc.terminate()
        return 1
    time.sleep(8)  # the three loads the screen runs land inside this
    x, y, w, h = rect_of(hwnd)
    print("window rect:", x, y, w, h)
    if w < MIN_WIDTH or h < MIN_HEIGHT:
        raise SystemExit(f"the window is {w}x{h}, smaller than the {MIN_WIDTH}x{MIN_HEIGHT} a page "
                         f"needs: the picture would not be the screen")
    print("screen:", user32.GetSystemMetrics(0), user32.GetSystemMetrics(1))
    stem = "settings" if screen == "7" else f"screen{screen}"
    print_window(hwnd, w, h).save(os.path.join(outdir, f"{stem}-window.png"))
    ImageGrab.grab().save(os.path.join(outdir, f"{stem}-desktop.png"))
    proc.terminate()
    log.close()
    print("pictures in:", outdir)
    with open(os.path.join(outdir, "app.log"), "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            print("app:", line.rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
