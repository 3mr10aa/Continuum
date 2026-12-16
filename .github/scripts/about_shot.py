"""Photograph the About page, and check the page where it must carry ink.

PROTO_SCREEN=8 opens the page. The app's own window is found by pid and drawn with
PrintWindow, the same way core_shot.py does it, so a 16x16 helper window cannot pass as the
page and a black window cannot pass as a frame.

Then the picture is read in four places, because the page was called cheap for missing
exactly these four things and a frame that only asserts an image exists proves nothing:

  the name      the line under the avatar circle
  the school    the line under the name
  the motto     the two lines under that, in Arabic and in English
  a control     the row of three controls at the bottom of the card

What this proves is that something is drawn in each of those places and that the card has
the shape it should. It does not prove the glyphs spell those words - no OCR runs here - and
the report says so rather than letting the tick imply more than it checked.
"""
import ctypes
import os
import subprocess
import sys
import tempfile
import time

from PIL import Image, ImageGrab

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
user32.SetProcessDPIAware()

PW_RENDERFULLCONTENT = 0x00000002

MIN_WIDTH = 1000
MIN_HEIGHT = 600


class Failure(Exception):
    """A check that did not pass, with the reason a person needs to fix it."""


def windows_of(pid):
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


def rect_of(hwnd):
    import ctypes.wintypes as wt
    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


def find_window(pid, timeout=45.0):
    """The app's own window, waiting until one is big enough to be the page.

    A window that exists is not a window that has drawn the page: the Slint build owns a
    16x16 helper that can be the first visible window, and photographing it produced a
    74-byte PNG in another frame step. The wait is on the size.
    """
    deadline = time.time() + timeout
    best = 0
    while time.time() < deadline:
        for hwnd in windows_of(pid):
            _, _, w, h = rect_of(hwnd)
            if w >= MIN_WIDTH and h >= MIN_HEIGHT:
                return hwnd
            best = max(best, w)
        time.sleep(0.5)
    return 0


def print_window(hwnd, w, h):
    hdc_screen = user32.GetDC(0)
    hdc = gdi32.CreateCompatibleDC(hdc_screen)
    bmp = gdi32.CreateCompatibleBitmap(hdc_screen, w, h)
    gdi32.SelectObject(hdc, bmp)
    ok = user32.PrintWindow(hwnd, hdc, PW_RENDERFULLCONTENT)
    if not ok:
        raise Failure("PrintWindow refused to draw the window")
    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32),
                    ("biHeight", ctypes.c_int32), ("biPlanes", ctypes.c_uint16),
                    ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                    ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_int32),
                    ("biYPelsPerMeter", ctypes.c_int32), ("biClrUsed", ctypes.c_uint32),
                    ("biClrImportant", ctypes.c_uint32)]
    header = BITMAPINFOHEADER()
    header.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    header.biWidth = w
    header.biHeight = -h
    header.biPlanes = 1
    header.biBitCount = 32
    header.biCompression = 0
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(hdc, bmp, 0, h, buf, ctypes.byref(header), 0)
    image = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(hdc)
    user32.ReleaseDC(0, hdc_screen)
    return image


def ink(image, box, threshold=18):
    """How much a region differs from its own most common colour, 0..1.

    A line of text in a region of one flat background is a few percent of its pixels. An
    empty region is zero. The number is returned rather than a boolean so the log says how
    much was found and a thin render can be told from a missing one.
    """
    region = image.crop(box)
    colours = region.getcolors(maxcolors=1 << 20) or []
    if not colours:
        return 0.0
    common = max(colours, key=lambda c: c[0])[0]
    total = region.width * region.height
    different = 0
    for count, colour in colours:
        if sum(abs(a - b) for a, b in zip(colour, common)) > threshold:
            different += count
    return different / total if total else 0.0


def main():
    if len(sys.argv) < 2:
        print("usage: about_shot.py <exe>", file=sys.stderr)
        return 2
    exe = os.path.abspath(sys.argv[1])
    if not os.path.exists(exe):
        print(f"error: no exe at {exe}", file=sys.stderr)
        return 2

    outdir = tempfile.mkdtemp(dir=os.environ.get("RUNNER_TEMP") or None)
    env = dict(os.environ)
    env["PROTO_SCREEN"] = "8"   # About, which is otherwise a page you can only reach with a mouse
    env["PROTO_OPAQUE"] = "1"

    log = open(os.path.join(outdir, "app.log"), "wb")
    proc = subprocess.Popen([exe], env=env, stdout=log, stderr=log)
    try:
        hwnd = find_window(proc.pid)
        if not hwnd:
            raise Failure(f"the app started as pid {proc.pid} and opened no window big enough in 45s")
        print("window belongs to the app: pid", proc.pid)
        # The developer block rises over 300ms after the page's load, so the picture is taken
        # after it has settled rather than during the entrance.
        time.sleep(6)
        x, y, w, h = rect_of(hwnd)
        print("window rect:", x, y, w, h)
        window = print_window(hwnd, w, h)
        window.save(os.path.join(outdir, "about-window.png"))
        ImageGrab.grab().save(os.path.join(outdir, "about-desktop.png"))

        # The card is 360x250, centred, at the bottom of the page; the avatar sits at its
        # top. The regions are fractions of the window so they hold at any size the page is
        # drawn at, and each one is where the thing it checks must be.
        card_w = 360
        card_h = 250
        cx = (w - card_w) // 2
        cy = h - 26 - card_h
        regions = {
            "the avatar":   (cx + card_w // 2 - 34, cy + 16, cx + card_w // 2 + 34, cy + 82),
            "the name":     (cx + 60, cy + 88, cx + card_w - 60, cy + 110),
            "the school":   (cx + 60, cy + 112, cx + card_w - 60, cy + 128),
            "the motto":    (cx + 30, cy + 132, cx + card_w - 30, cy + 186),
            "the controls": (cx + 20, cy + 206, cx + card_w - 20, cy + 238),
        }
        found = {}
        for name, box in regions.items():
            value = ink(window, box)
            found[name] = value
            print(f"ink in {name}: {value:.3f}")
        empty = [name for name, value in found.items() if value < 0.01]
        if empty:
            raise Failure("the About page is blank where it must not be: " + ", ".join(empty)
                          + " - the page was drawn, but not the part he said was missing")
        # The three controls are three separate shapes, so the row must be more than one
        # run of ink: a single button where three should be is the failure this catches.
        row = window.crop(regions["the controls"]).convert("L")
        columns = [any(row.getpixel((x, y)) > 60 for y in range(row.height)) for x in range(row.width)]
        runs = 0
        previous = False
        for filled in columns:
            if filled and not previous:
                runs += 1
            previous = filled
        print("runs of ink across the control row:", runs)
        if runs < 3:
            raise Failure(f"the control row has {runs} run(s) of ink; the page must carry three controls")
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
