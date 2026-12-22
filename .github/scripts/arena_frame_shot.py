"""Photograph one of the two interfaces on a small work area, and assert only what it has.

Two modes, because the two interfaces are not at the same place:

  arena (default, the Slint interface)   With PROTO_ARENA_FIXTURE set, the arena page reads
      one JSON file at window creation instead of calling the engine and draws from it. The
      file is the engine's own run view, recorded through the engine against a local stub
      provider, so the strings in the picture are stub answers. This mode asserts the arena
      line, the card count and the verdict, and that the window sits inside the work area.

  --window-only (the iced interface)   It has no fixture hook and its window-size fix is not
      in yet, so this mode asserts nothing about either. It opens the app with the same
      prefs and records the rect Windows reports, which is what that interface does today.
      A frame of the old behaviour is worth having; asserting the new behaviour on an
      interface that has not got it is the defect this work exists to avoid.

Every assertion reads something the app or Windows reports, never the picture: a page with
four of five cards drawn photographs as a page, and a picture cannot tell you that a card
is missing from a layout that has room for it.

Exit codes: 0 photographed and every assertion passed; 1 the app did not report, or a
report failed an assertion (the app's own output is printed either way); 2 the fixture is
missing, unparseable, or not the engine's run view.
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

LINE = re.compile(r"^ARENA FIXTURE (?P<path>.+) cards=(?P<cards>\d+) verdict=(?P<verdict>on|off)$")
WANT_CARDS = 5
WAIT_FOR_LINE = 90.0

CAVEAT_ARENA = """arena-frame-fixture-slint

The arena page in this frame was drawn from a recorded run, not from a live one. The run was
recorded through the engine against a local stub provider, so the answers in the picture are
stub answers: no model answered, no provider was reached, and the page made no engine call in
the job that produced this frame.

What it proves: the arena layout, the strings it renders, and the card structure of a
{cards}-card run, on a 1366x768 work area, opened with a saved window size of {saved} written
into the prefs before launch.

arena-window.png is the app's own pixels. desktop.png carries the runner's desktop and its
watermark and is not for publication.
"""

CAVEAT_WINDOW_ONLY = """window-size-only-iced

This is the iced interface as it is today. It has no fixture hook and the window-size fix has
not landed in it, so this frame asserts nothing about the window-size rule and does not show
the arena. It records the rect Windows reported for the window it opened with a saved size of
{saved} on a 1366x768 work area.

It also cannot fit this screen by its own design. Its minimum height is 760 pixels and its
window frame is 39, so it needs 799 vertical pixels before it can open at its own minimum,
and the work area here is 768. The window in this picture is taller than the screen because
of that minimum, not because of anything this frame is evidence about, and the frame says
nothing either way about the window-size rule.

window-size-window.png is the app's own pixels. desktop.png is not for publication.
"""


user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
user32.SetProcessDPIAware()

PW_RENDERFULLCONTENT = 0x00000002


def find_window(pid, timeout=30.0):
    """The app's own top-level window, by process id, waiting for it to appear."""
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
    while time.time() < deadline:
        found.clear()
        user32.EnumWindows(callback, 0)
        if found:
            return found[0]
        time.sleep(0.5)
    return None


def rect_of(hwnd):
    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def work_area():
    """The desktop area Windows says a window may occupy, in physical pixels."""
    rect = wt.RECT()
    if not user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
        return None
    return rect.left, rect.top, rect.right, rect.bottom


def print_window(hwnd, width, height):
    """The window's own pixels, drawn by Windows into a bitmap we can read back."""
    from PIL import Image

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


def read_fixture(path):
    """The fixture must parse and must be the engine's own run view, not a format of ours."""
    try:
        with open(path, encoding="utf-8") as handle:
            doc = json.load(handle)
    except Exception as error:  # noqa: BLE001 - the message is the evidence
        print(f"FIXTURE UNREADABLE: {path}: {type(error).__name__}: {error}")
        return None
    if not isinstance(doc, dict) or not isinstance(doc.get("run"), dict) or "_fixture" not in doc:
        keys = sorted(doc) if isinstance(doc, dict) else type(doc).__name__
        print('FIXTURE WRONG SHAPE: the top level must be {"run": {...}, "_fixture": {...}}; '
              f"this file has {keys}")
        return None
    run = doc["run"]
    models = run.get("models")
    if not isinstance(models, list) or not models:
        print("FIXTURE WRONG SHAPE: run.models must be a non-empty list")
        return None
    source = (doc.get("_fixture") or {}).get("source", "")
    print(f"fixture: {os.path.basename(path)} {os.path.getsize(path)} bytes, "
          f"status={run.get('status')!r}, models={len(models)}, recorded from {source!r}")
    return run


def wait_for_line(log_path, proc, timeout=WAIT_FOR_LINE):
    """The app's own line, read off its stdout as it lands. Returns (line, proc_exit)."""
    deadline = time.time() + timeout
    seen = ""
    while time.time() < deadline:
        if os.path.exists(log_path):
            with open(log_path, "r", encoding="utf-8", errors="replace") as handle:
                seen = handle.read()
            for line in seen.splitlines():
                if line.startswith("ARENA FIXTURE"):
                    return line.strip(), None
        code = proc.poll()
        if code is not None:
            return None, code
        time.sleep(0.5)
    print(f"NO 'ARENA FIXTURE' LINE within {timeout:.0f}s; the app printed {len(seen)} bytes")
    return None, proc.poll()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("exe")
    parser.add_argument("fixture", nargs="?", default="")
    parser.add_argument("--out", default="")
    parser.add_argument("--window-only", action="store_true")
    parser.add_argument("--saved-size", default="unstated",
                        help="the size written into the prefs, for the label only")
    args = parser.parse_args()

    expected = None
    if args.window_only:
        print("mode: window only - no fixture assertions for this interface")
    else:
        run = read_fixture(args.fixture)
        if run is None:
            return 2
        expected = len(run["models"])

    outdir = args.out or tempfile.mkdtemp(dir=os.environ.get("RUNNER_TEMP") or None)
    os.makedirs(outdir, exist_ok=True)
    env = dict(os.environ)
    env["PROTO_SCREEN"] = "5"
    env["PROTO_OPAQUE"] = "1"
    if not args.window_only:
        env["PROTO_ARENA_FIXTURE"] = os.path.abspath(args.fixture)
    log_path = os.path.join(outdir, "app.log")

    log = open(log_path, "wb")
    proc = subprocess.Popen([args.exe], env=env, stdout=log, stderr=subprocess.STDOUT)
    failures = []
    hwnd = None
    try:
        hwnd = find_window(proc.pid)
        print("window found:", bool(hwnd))
        if not hwnd:
            failures.append("the app never opened a window")

        if args.window_only:
            time.sleep(6.0)  # let it settle at whatever size it settles at
            if proc.poll() is not None:
                failures.append(f"the app exited with code {proc.poll()}")
        else:
            line, code = wait_for_line(log_path, proc)
            if line is None and code is not None:
                # The contract: a fixture that cannot be loaded is one line on stderr and
                # exit 2, before any window work. That line is in the log, printed below.
                failures.append(f"the app exited with code {code} instead of drawing a fixture"
                                + (" (exit 2 is the documented fixture-load failure)" if code == 2 else ""))
            elif line is None:
                failures.append("the app printed no 'ARENA FIXTURE' line")
            else:
                print("line:", line)
                m = LINE.match(line)
                if not m:
                    failures.append(f"the line does not match the agreed format: {line!r}")
                else:
                    cards, verdict = int(m.group("cards")), m.group("verdict")
                    drawn = m.group("path")
                    print(f"ASSERT cards={cards} (the fixture carries {expected}) -> "
                          f"{'pass' if cards == expected else 'FAIL'}")
                    if cards != expected:
                        failures.append(f"the app drew {cards} cards, the fixture carries {expected}")
                    if expected != WANT_CARDS:
                        print(f"note: the fixture carries {expected} models, not {WANT_CARDS}")
                    print(f"ASSERT verdict={verdict} -> {'pass' if verdict == 'on' else 'FAIL'}")
                    if verdict != "on":
                        failures.append("the verdict button was not on")
                    same = os.path.basename(drawn) == os.path.basename(args.fixture)
                    print(f"ASSERT fixture path {drawn!r} is the file this step passed -> "
                          f"{'pass' if same else 'FAIL'}")
                    if not same:
                        failures.append(f"the app says it drew {drawn!r}, not {args.fixture!r}")

        inside = None
        if hwnd:
            area = work_area()
            x0, y0, x1, y1 = rect_of(hwnd)
            print(f"window rect: {x0},{y0} to {x1},{y1} ({x1 - x0}x{y1 - y0})")
            if area is None:
                print("window inside the work area: unknown (Windows reported no work area)")
            else:
                ax0, ay0, ax1, ay1 = area
                print(f"work area: {ax0},{ay0} to {ax1},{ay1} ({ax1 - ax0}x{ay1 - ay0})")
                inside = x0 >= ax0 and y0 >= ay0 and x1 <= ax1 and y1 <= ay1
                label = "ASSERT" if not args.window_only else "OBSERVED"
                print(f"{label} window inside the work area -> {'yes' if inside else 'no'}")
                if not args.window_only and not inside:
                    failures.append(f"the window {x1 - x0}x{y1 - y0} at {x0},{y0} is not inside "
                                    f"the work area {ax1 - ax0}x{ay1 - ay0} at {ax0},{ay0}")

        if not failures and hwnd:
            time.sleep(1.0)  # one frame after the line, not mid-draw
            x0, y0, x1, y1 = rect_of(hwnd)
            image = print_window(hwnd, x1 - x0, y1 - y0)
            window_png = os.path.join(outdir, "arena-window.png" if not args.window_only
                                      else "window-size-window.png")
            image.save(window_png)
            print("window frame:", window_png, os.path.getsize(window_png), "bytes")
            if os.path.getsize(window_png) < 20000:
                failures.append(f"the window frame is {os.path.getsize(window_png)} bytes, "
                                "which is a blank or near-blank frame rather than a page")
            from PIL import ImageGrab
            desktop_png = os.path.join(outdir, "desktop.png")
            ImageGrab.grab().save(desktop_png)
            print("desktop frame:", desktop_png, os.path.getsize(desktop_png), "bytes")
    finally:
        if proc.poll() is None:
            proc.terminate()
        log.close()

    with open(log_path, "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            print("app:", line.rstrip())

    print("pictures in:", outdir)
    # The caveat travels with the picture. An artifact is downloaded and separated from the
    # log that produced it, and a frame of stub answers that arrives without that word on it
    # reads as a frame of real answers.
    caveat = os.path.join(outdir, "CAVEAT.txt")
    with open(caveat, "w", encoding="utf-8") as handle:
        handle.write(CAVEAT_WINDOW_ONLY.format(saved=args.saved_size) if args.window_only
                     else CAVEAT_ARENA.format(cards=expected, saved=args.saved_size))
    print("caveat:", caveat)
    if failures:
        print("FRAME NOT PRODUCED:", "; ".join(failures))
        return 1

    if args.window_only:
        print("FRAME PROVES: the window this interface opens with a saved size of "
              f"{args.saved_size} on a 1366x768 work area (inside the work area: "
              f"{'yes' if inside else 'no'}).")
        print("FRAME DOES NOT PROVE: the window-size rule. This interface has not got the port "
              "yet, so the rect above is what it does today, and nothing here asserts the new "
              "behaviour. It also does not show the arena: this interface has no fixture hook.")
    else:
        print("FRAME PROVES: the arena layout, the strings it renders, and the card structure of "
              f"a {expected}-card run, on a 1366x768 work area, opened with a saved window size "
              f"of {args.saved_size}.")
        print("FRAME DOES NOT PROVE: that any model answered. The run was recorded through the "
              "engine against a local stub provider, and this page drew it from a file instead of "
              "calling the engine. No provider was reached in this job.")
    print("artifact: out/ holds the app's own pixels (window frame) and the desktop grab, which "
          "carries the runner's watermark and is not for publication")
    return 0


if __name__ == "__main__":
    sys.exit(main())
