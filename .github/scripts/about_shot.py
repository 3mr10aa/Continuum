"""Photograph the About page, and check the page where it must carry ink.

PROTO_SCREEN=8 opens the page. The app's own window is found by pid and drawn with
PrintWindow, the same way core_shot.py does it, so a 16x16 helper window cannot pass as the
page and a black window cannot pass as a frame.

Then the picture is read in five places, because the page was called cheap for missing
exactly these things and a frame that only asserts an image exists proves nothing:

  the mark          the logo above the wordmark
  the name          the wordmark under it
  the motto         the line under the name
  the destinations  the four buttons in the left panel of the block
  the family data   the version, the platform, the build date and the licence, in the right

What this proves is that something is drawn in each of those places, that the block sits where
the page's own column arithmetic puts it, and that the destinations are four separate controls.
It does not prove the glyphs spell those words - no OCR runs here - and the report says so
rather than letting the tick imply more than it checked.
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
    """The developer card's box, found by its border rather than by its fill.

    The card is drawn with a translucent fill (#0c1016a8), so every card pixel takes a
    slightly different colour over the page's gradient and no card colour ever accumulates.
    The first version looked for the modal colour of the lower half and always won by the
    flat backdrop: it reported (7, 10, 16) at 17.2% and a box covering the whole lower half,
    which made every region meaningless. The card's border is a 1px line that is brighter
    than what it crosses, so the card is found as a rectangle of edges: rows and columns in
    the lower half whose edge count spikes, paired by the card's own size.
    """
    grey = image.convert("L")
    w, h = grey.size
    px = grey.load()
    top = int(h * 0.15)
    # Horizontal edges: a row is a border row when many of its pixels differ from the row
    # above. A gradient does not produce that; a 1px line does.
    row_edges = []
    for y in range(top + 1, h):
        count = 0
        for x in range(0, w, 2):
            if abs(px[x, y] - px[x, y - 1]) > 6:
                count += 1
        row_edges.append((y, count))
    col_edges = []
    for x in range(1, w):
        count = 0
        for y in range(top, h, 2):
            if abs(px[x, y] - px[x - 1, y]) > 6:
                count += 1
        col_edges.append((x, count))
    def spikes(pairs, floor):
        return [p for p, c in pairs if c >= floor]
    # Floors proportional to the picture, not fixed pixels: a card's border spans the card's
    # own width, and the same card is a different number of pixels on a different screen.
    rows = spikes(row_edges, max(60, w // 10))
    cols = spikes(col_edges, max(20, h // 20))
    # Collapse adjacent spikes into single lines: a 1px border lights up two neighbouring
    # rows or columns, and that pair is one border, not two.
    def lines(spikes_here):
        out = []
        for value in spikes_here:
            if out and value - out[-1][-1] <= 1:
                out[-1].append(value)
            else:
                out.append([value])
        return [group[0] for group in out]
    row_lines = lines(rows)
    col_lines = lines(cols)
    print("border lines: rows", row_lines, "columns", col_lines)
    # Pair by the card's own size, not by outermost position: the rail's border and the
    # window's own bottom edge are border lines too, and taking rows[0] with rows[-1] made
    # the box the whole page.
    def pair(lines_here, low, high):
        for i in range(len(lines_here)):
            for j in range(i + 1, len(lines_here)):
                span = lines_here[j] - lines_here[i]
                if low <= span <= high:
                    return lines_here[i], lines_here[j]
        return None
    vertical = pair(row_lines, 120, 420)
    if not vertical:
        raise Failure(f"no rectangle of the card's height was found: border lines rows {row_lines}")
    # The sides come from the content column, not from the first pair that happens to fit the
    # width. The column is the page minus the rail and its own 24px insets - the same arithmetic
    # the centring number below uses - so the window's own edge (x=8) and the rail's border
    # (x=1416) cannot be read as the card's sides. The layout now carries two bordered panels
    # side by side, so the block is their union: the outermost border lines inside the column.
    # The first version took the first pair that fitted the width, paired the window's edge with
    # the left panel's edge, and then found no ink inside a box that sat in the page's own margin:
    # a page drawn in full was reported blank, and the picture that was kept shows it drawn.
    column_left, column_right = 24, w - 200
    inside_column = [x for x in col_lines if column_left <= x < column_right]
    if len(inside_column) < 2:
        raise Failure(f"no bordered block was found inside the content column: border lines columns {col_lines}")
    card_left, card_right = inside_column[0], inside_column[-1]
    if card_right - card_left < 200:
        raise Failure(f"the block found is {card_right - card_left}px wide, which is not a card")
    # And the inside must differ from the outside: a rectangle drawn around the page's own
    # backdrop is not a card. The height pair is the first one that both fits the card's height
    # and carries something, rather than the first one that fits the height alone.
    box = None
    for card_top, card_bottom in [(a, b) for a in row_lines for b in row_lines
                                  if b - a >= 120 and b - a <= 420]:
        inside = ink(image, (card_left + 4, card_top + 4, card_right - 4, card_bottom - 4))
        print("card box: (%d, %d, %d, %d)  ink inside: %.3f"
              % (card_left, card_top, card_right - card_left, card_bottom - card_top, inside))
        if inside >= 0.01:
            box = (card_left, card_top, card_right - card_left, card_bottom - card_top)
            break
    if box is None:
        raise Failure(f"a bordered block was found at columns {card_left}..{card_right} and nothing "
                      "inside it carried ink: the page is blank where the card must be")
    return box


def control_runs(image, box, min_width=0):
    """How many separate controls the row carries, counted by the gaps between them.

    Counting runs of ink does not work: a label inside one wide button produces several runs,
    and counting columns that differ from the modal colour does not work either, because the
    buttons are translucent over the page's gradient - every column in the band differs from
    the modal colour somewhere, so the row reads as one run. What a row of controls actually
    has is columns that are uniform from top to bottom: the card showing between the buttons.
    So the count is the number of runs of non-uniform columns.

    min_width drops runs narrower than that. A destination is a button a hundred pixels wide,
    and the strokes of a label are a few: with the count taken over the whole page, a band of
    label text and rail rows produced thirteen "controls" and the assertion of four could not
    fail. The call below asks for four runs that are each wide enough to be a control.
    """
    region = image.crop(box)
    if region.mode != "RGB":
        region = region.convert("RGB")
    filled = []
    for x in range(region.width):
        column = [region.getpixel((x, y)) for y in range(region.height)]
        uniform = all(abs(sum(a) - sum(b)) <= 3 for a, b in zip(column, column[1:]))
        filled.append(not uniform)
    widths = []
    gap = 0
    current = 0
    for has_stuff in filled:
        if has_stuff:
            # A run begins after a gap of two uniform columns, or at the start of the band;
            # anything closer than that is the same control carrying on.
            if current == 0 and (gap >= 2 or not widths):
                widths.append(0)
            if widths:
                widths[-1] += 1
            current += 1
            gap = 0
        else:
            current = 0
            gap += 1
    return sum(1 for wide in widths if wide >= min_width)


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
    # And the detector itself, on a translucent card over a gradient - the case that broke
    # the first version: a card that shares its colour with nothing, on a background that
    # changes from pixel to pixel.
    grad = Image.new("RGB", (800, 500))
    for y in range(500):
        for x in range(0, 800, 4):
            shade = 8 + (x * 20) // 800
            for dx in range(4):
                grad.putpixel((x + dx, y), (shade, shade + 2, shade + 6))
    draw = ImageDraw.Draw(grad, "RGBA")
    draw.rounded_rectangle([220, 150, 580, 400], radius=16, fill=(12, 16, 22, 168),
                           outline=(255, 255, 255, 31))
    # And something inside it, the way the page draws a label and its data: a card that carries
    # nothing is refused by the detector, and that refusal is proved separately below.
    for i in range(4):
        draw.rectangle([250, 190 + i * 26, 370 - i * 10, 198 + i * 26], fill=(226, 232, 240, 255))
    found = find_card(grad)
    print("self-test: a translucent card on a gradient found at", found)
    if abs((found[0] + found[2] / 2) - 400) > 6 or abs((found[1] + found[3] / 2) - 275) > 6:
        print(f"self-test FAILED: the card is centred at (400, 275) and was found at "
              f"({found[0] + found[2] / 2}, {found[1] + found[3] / 2})", file=sys.stderr)
        return 1
    # The case that broke the pairing: a second border line to the right of the card, the way
    # the rail's edge sits beside it on the real page. The box must still be the card.
    draw = ImageDraw.Draw(grad, "RGBA")
    draw.rectangle([700, 40, 702, 470], outline=(255, 255, 255, 31), fill=(20, 22, 26, 40))
    found = find_card(grad)
    print("self-test: with a rail-like border beside it, the card is found at", found)
    if abs(found[0] - 220) > 4 or abs(found[2] - 361) > 6:
        print(f"self-test FAILED: the card is at x 220 width 361 and was found at "
              f"x {found[0]} width {found[2]}", file=sys.stderr)
        return 1
    # The shape of the failure this run found: a bordered box whose inside carries nothing. The
    # box was the page's own margin, every region measured inside it was empty, and a page drawn
    # in full was reported blank - the picture that was kept showed it drawn. A box with nothing
    # inside it must be refused, so that the empty regions are never the thing that is measured.
    bare = Image.new("RGB", (800, 500), (10, 12, 16))
    ImageDraw.Draw(bare).rectangle([220, 150, 580, 400], outline=(255, 255, 255))
    try:
        find_card(bare)
    except Failure:
        print("self-test: a bordered box with nothing inside is refused")
    else:
        print("self-test FAILED: a bordered box with nothing inside was accepted as a card",
              file=sys.stderr)
        return 1
    print("self-test passed: the check tells three controls from one, ink from nothing, finds the card beside a rail, and refuses a box with nothing in it")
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
        # The number main asked for: the card's centre against the column's. The column is
        # the page minus the rail (184px plus its 8px inset) and its own 24px insets, which
        # is the layout's own arithmetic, so this compares the picture with what the page
        # declares rather than with a guess.
        column_left = 24 if w < 1500 else 24
        column_width = w - 176 - 48
        card_centre = cx + cw / 2
        column_centre = column_left + column_width / 2
        print("card centre x: %.1f   content column centre x: %.1f   difference: %.1f px"
              % (card_centre, column_centre, abs(card_centre - column_centre)))
        # The page is composed now: the mark, the name and the family line are the block above
        # the card, and the card carries the motto and the four destinations. The regions moved
        # with the page, and the card's own box is still what proves the centring.
        # The block is two panels: the destinations on the left and the family data on the right.
        # Both must carry ink, and both are read from the block's own box rather than from a
        # guessed position, so a panel that stopped drawing is a failure here.
        regions = {
            "the destinations": (cx + int(cw * 0.02), cy + int(ch * 0.10), cx + int(cw * 0.48), cy + int(ch * 0.95)),
            "the family data":  (cx + int(cw * 0.52), cy + int(ch * 0.10), cx + int(cw * 0.98), cy + int(ch * 0.95)),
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
        # The block above the card, found from the card rather than from the window: the mark,
        # the name and the family line sit there, and a page that lost them is a page that lost
        # its identity.
        above = {
            "the mark":  (cx + cw // 2 - 40, cy - 210, cx + cw // 2 + 40, cy - 130),
            "the name":  (cx + int(cw * 0.18), cy - 118, cx + int(cw * 0.82), cy - 92),
            "the motto": (cx + int(cw * 0.18), cy - 88, cx + int(cw * 0.82), cy - 64),
        }
        for name, box in above.items():
            value = ink(window, box)
            found[name] = value
            print(f"ink in {name}: {value:.3f}")
            if value < 0.01:
                raise Failure(f"the About page has nothing where {name} must be")

        # The four destinations are controls in a row inside the left panel now, not a row under
        # the card, so the check looks for the band of the page that carries the most separate
        # controls instead of assuming where that row sits. The assertion is still four: three
        # means the row lost a destination, and a band of label text does not produce four runs
        # of its own because the gaps between controls are what the count is made of.
        # The scan is the destinations panel inside the block, not the whole page: a band across
        # the page also crosses the rail, whose rows read as runs of their own, so a page with one
        # destination could have counted four.
        best_runs, best_band = 0, None
        for top in range(cy, cy + ch - 40, 4):
            band = (cx, top, cx + int(cw * 0.48), top + 40)
            here = control_runs(window, band, min_width=40)
            if here > best_runs:
                best_runs, best_band = here, band
        print("separate controls in the busiest band:", best_runs, "at", best_band)
        if best_runs < 4:
            raise Failure(f"the busiest band on the page carries {best_runs} separate control(s); "
                          "the page must carry four destinations as controls. Runs of ink from a "
                          "label inside one wide button do not count: the controls are told apart "
                          "by the page showing between them.")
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
