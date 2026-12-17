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

# The window calls are Windows-only. They are bound lazily so the self-test - the part that
# proves this checker fails when it should - can run anywhere, including a machine that is
# not the runner.
if hasattr(ctypes, "windll"):
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    user32.SetProcessDPIAware()
else:  # pragma: no cover - the frame itself only ever runs on Windows
    user32 = None
    gdi32 = None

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
    common = max(colours, key=lambda c: c[0])[1]
    total = region.width * region.height
    different = 0
    for count, colour in colours:
        if sum(abs(a - b) for a, b in zip(colour, common)) > threshold:
            different += count
    return different / total if total else 0.0



def find_card(image):
    """The developer card's box, found in the picture rather than assumed.

    The first version took the whole window's most common colour as the page background and
    looked for the largest block that was not it; on a real frame that block was the page's
    own gradient, and the card box came back as almost the whole window (0, 360, 1616, 672),
    which put every region in the wrong place. The card is the largest solid block in the
    lower half, so its own colour is the modal colour *of that half*, and the box is the
    extent of the pixels that match it.
    """
    lower_top = int(image.height * 0.45)
    lower = image.crop((0, lower_top, image.width, image.height))
    small = lower.resize((lower.width // 4, lower.height // 4))
    colours = small.getcolors(maxcolors=1 << 20) or []
    if not colours:
        raise Failure("the lower half of the page has no colours at all")
    count, card_colour = max(colours, key=lambda c: c[0])
    coverage = count / (small.width * small.height)
    print("card colour:", card_colour, "covers %.1f%% of the lower half" % (coverage * 100))
    if coverage < 0.10:
        raise Failure(f"no solid block in the lower half of the page (its commonest colour covers "
                      f"{coverage:.1%}); there is no card to read")
    xs_min, xs_max, ys_min, ys_max = small.width, 0, small.height, 0
    for y in range(small.height):
        for x in range(small.width):
            pixel = small.getpixel((x, y))
            if sum(abs(a - b) for a, b in zip(pixel, card_colour)) <= 14:
                xs_min = min(xs_min, x); xs_max = max(xs_max, x)
                ys_min = min(ys_min, y); ys_max = max(ys_max, y)
    if xs_max <= xs_min or ys_max <= ys_min:
        raise Failure("the card's own colour was found but its extent was not")
    return (xs_min * 4, lower_top + ys_min * 4, (xs_max - xs_min + 1) * 4, (ys_max - ys_min + 1) * 4)


def control_runs(image, box):
    """How many separate controls the row carries, told apart by the card showing between them.

    Counting runs of ink does not work: a label inside one wide button produces three or four
    runs and passes a check for three controls. What a row of three controls has, and one wide
    control does not, is background between them. So the row is split at columns that match
    the card's own colour, and the pieces that are not background are counted.
    """
    region = image.crop(box)
    if region.mode != "RGB":
        region = region.convert("RGB")
    colours = region.getcolors(maxcolors=1 << 20) or []
    if not colours:
        return 0
    card_colour = max(colours, key=lambda c: c[0])[1]
    filled = []
    for x in range(region.width):
        column_has_ink = False
        for y in range(region.height):
            pixel = region.getpixel((x, y))
            if sum(abs(a - b) for a, b in zip(pixel, card_colour)) > 10:
                column_has_ink = True
                break
        filled.append(column_has_ink)
    runs = 0
    gap = 0
    for filled_here in filled:
        if filled_here:
            if gap >= 2 or runs == 0:
                runs += 1
            gap = 0
        else:
            gap += 1
    return runs


def self_test():
    """Prove the control check fails when it should, and passes when it should not.

    Two pictures are drawn here and read by the same code the frame uses: three chips with
    the card showing between them must count as three, and one wide chip carrying a label
    that would produce several runs of ink must count as one.
    """
    from PIL import ImageDraw
    card = (12, 16, 18)
    chip = (40, 44, 50)
    def picture(chips):
        img = Image.new("RGB", (400, 80), card)
        draw = ImageDraw.Draw(img)
        for x0, x1 in chips:
            draw.rounded_rectangle([x0, 24, x1, 56], radius=8, fill=chip)
            # a label inside, which is what made the old check count runs of ink
            for i in range(3):
                draw.line([x0 + 10 + i * 6, 34, x0 + 10 + i * 6, 46], fill=(230, 235, 245))
        return img
    three = control_runs(picture([(20, 100), (110, 190), (200, 280)]), (0, 0, 400, 80))
    one = control_runs(picture([(20, 280)]), (0, 0, 400, 80))
    print(f"self-test: three chips count {three}, one wide chip counts {one}")
    if three != 3:
        print(f"self-test FAILED: three chips counted {three}", file=sys.stderr)
        return 1
    if one >= 3:
        print(f"self-test FAILED: one wide chip counted {one}, so the check cannot tell them apart", file=sys.stderr)
        return 1
    # And the blank check: an empty region must read as empty, or "the page is blank where it
    # must not be" would never fire.
    blank = Image.new("RGB", (200, 40), card)
    if ink(blank, (0, 0, 200, 40)) > 0.0:
        print("self-test FAILED: an empty region read as ink, so a blank page would pass", file=sys.stderr)
        return 1
    with_ink = picture([(20, 100)])
    if ink(with_ink, (20, 24, 100, 56)) < 0.01:
        print("self-test FAILED: a region with a label in it read as empty", file=sys.stderr)
        return 1
    print("self-test passed: the check tells three controls from one, and ink from nothing")
    return 0


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "--self-test":
        return self_test()
    if len(sys.argv) < 2:
        print("usage: about_shot.py <exe> | --self-test", file=sys.stderr)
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

        # The card is found in the picture rather than assumed: the page's own background is
        # the most common colour of the window, and the largest block in the lower half that
        # is not that colour is the card. Hard-coded geometry would let a card that moved put
        # "the name" over the motto and still pass, which is the failure this check exists for.
        card = find_card(window)
        print("card box:", card)
        cx, cy, cw, ch = card
        regions = {
            "the avatar":   (cx + cw // 2 - 34, cy + int(ch * 0.06), cx + cw // 2 + 34, cy + int(ch * 0.30)),
            "the name":     (cx + int(cw * 0.18), cy + int(ch * 0.33), cx + int(cw * 0.82), cy + int(ch * 0.42)),
            "the school":   (cx + int(cw * 0.18), cy + int(ch * 0.43), cx + int(cw * 0.82), cy + int(ch * 0.50)),
            "the motto":    (cx + int(cw * 0.10), cy + int(ch * 0.51), cx + int(cw * 0.90), cy + int(ch * 0.74)),
            "the controls": (cx + int(cw * 0.06), cy + int(ch * 0.78), cx + int(cw * 0.94), cy + int(ch * 0.95)),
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
        runs = control_runs(window, regions["the controls"])
        print("separate controls across the row:", runs)
        if runs < 3:
            raise Failure(f"the control row carries {runs} separate control(s); the page must carry three. "
                          "Runs of ink from a label inside one wide button do not count: the "
                          "controls are told apart by the card showing between them.")
    except Failure as error:
        proc.terminate()
        log.close()
        print(f"error: {error}", file=sys.stderr)
        print("the picture that failed is kept in:", outdir, file=sys.stderr)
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
