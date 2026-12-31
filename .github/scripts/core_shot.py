"""Photograph the Core page, its plan and its solid view, without a mouse.

PROTO_SCREEN=2 opens the page, PROTO_CORE_DEMO loads the demo so there is a model to look at,
and PROTO_CORE_VIEW says which of the two views to draw. The script starts the app, finds its
window by pid, draws it with PrintWindow and also grabs the desktop, so a black window cannot
pass as a frame.

It fails loudly rather than hand back a picture of nothing: a run that ends zero has a window
at least 1000x600 that belongs to the process it started, and that window has drawn something.

Nothing here decides whether the page is right. It produces the picture so the layout, the
spacing and the Arabic can be read from it.
"""
import ctypes
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time

from PIL import Image, ImageDraw, ImageGrab

try:
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    user32.SetProcessDPIAware()
except AttributeError:  # not Windows: this file is imported by the tests for its rules only
    user32 = None
    gdi32 = None

PW_RENDERFULLCONTENT = 0x00000002

MIN_WIDTH = 1000
MIN_HEIGHT = 600


from gate_log import gate_failure_count, gate_failures_in, gate_verdict_failures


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


def loading_frame_verdict(log_text):
    """What the frame taken during the read is: 'taken' or 'skipped'.

    That frame is evidence only while there is still a read to be inside. When the drawing is
    already on screen at the moment of the picture, what would be written is the finished page
    under a name that claims it is the loading one - two files, one picture. The gate then
    compared a frame to itself and called it a failure: run 52956278952, step 98, said
    `gate-user-drawing.png is the loading frame byte for byte (sha256 8b470d9f...)` while the
    same log printed `ink_px=71117 ... DRAWN`. The photograph was wrong, not the gate.
    """
    return "skipped" if "has_drawing=true" in log_text else "taken"


def main() -> int:
    if len(sys.argv) < 3:
        print("error: the app's exe and the view to photograph (plan or 3d) are both required",
              file=sys.stderr)
        return 2
    exe = os.path.abspath(sys.argv[1])
    view = sys.argv[2].strip().lower()
    if view not in ("plan", "3d", "clock"):
        print(f"error: '{view}' is none of plan, 3d or clock", file=sys.stderr)
        return 2
    if not os.path.exists(exe):
        print(f"error: no exe at {exe}", file=sys.stderr)
        return 2
    # A third argument is a drawing to open through the same door the file dialog uses.
    # With it, the demo is not used: the point of this frame is that a real open happened.
    # The third argument is a drawing, or the word none: none is the empty canvas, the same page
    # and the same build with nothing opened at all. The demo is not used for it either, because
    # a frame that is meant to be the baseline cannot have a drawing of its own in it.
    baseline_mode = "--baseline" in sys.argv[3:]
    # A frame of the page WHILE the drawing is still being read. The wait below is for the line
    # the page prints when the drawing is in, so every frame this script takes is a frame after
    # the read - which means the progress line the page shows during the read had never been
    # photographed at all, and a feature nobody has seen is a feature nobody can call done.
    # With this flag the wait is skipped, the picture is taken a few seconds in, and the journal
    # and ink checks are skipped with it: there is no drawing yet, which is the whole point.
    during_load = "--during-load" in sys.argv[3:]
    argument = sys.argv[3].strip() if len(sys.argv) > 3 else ""
    empty = argument.lower() == "none"
    drawing = "" if empty else (os.path.abspath(argument) if argument else "")
    if drawing and not os.path.exists(drawing):
        print(f"error: no drawing at {drawing}", file=sys.stderr)
        return 2

    outdir = tempfile.mkdtemp(dir=os.environ.get("RUNNER_TEMP") or None)
    env = dict(os.environ)
    env["PROTO_SCREEN"] = "2"       # the Core page, which is otherwise a mouse-only screen
    # The clock tab is a tab on the same page rather than a third view: it is opened by its own
    # hook, and the view underneath it does not matter, so it opens on the solid one.
    env["PROTO_CORE_VIEW"] = "3d" if view == "clock" else view
    if view == "clock":
        env["PROTO_CORE_TAB"] = "clock"
    env["PROTO_OPAQUE"] = "1"
    # The page prints its own counters, from the same fields its header is drawn from, on one
    # line: gate counters: walls=N columns=N beams=N openings=N points=N. Off in the app a person
    # installs; the gate asks for it here so a frame and a count can be held to each other.
    env["PROTO_GATE_COUNTERS"] = "1"
    if drawing:
        # PROTO_CORE_PATH calls core_open(), the function the Open button ends in: the same
        # load path, past the dialog itself. The details layer is on because the journal and
        # the frame counter live there, and this frame is meant to show both.
        env["PROTO_CORE_PATH"] = drawing
        env["PROTO_CORE_DETAILS"] = "1"
        print("opening through PROTO_CORE_PATH:", drawing)
    elif not empty:
        env["PROTO_CORE_DEMO"] = "1"    # the demo opens itself, marked as a demo, so there is a model
    else:
        print("nothing is opened: this frame is the empty canvas, for another frame to be measured against")

    if drawing and during_load:
        # The engine's cache is on disk and shared by every process, so a second run of the same
        # file is answered from the first run's cache - 57.8 ms for a drawing that takes 71
        # seconds to read - and the frame meant to be the page during a read shows a finished
        # drawing. The bypass has to be in the child's environment before it starts: setting it
        # after Popen changes a dict the child has already copied, which is what this script did
        # until now, and it is why the cache was never actually bypassed.
        env["CONTINUUM_NO_CACHE"] = "1"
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
        time.sleep(9)  # the demo parse, the raster and the first paint land inside this
        if drawing:
            # A drawing the app has to convert first is not parsed in nine seconds: the page says
            # "مفيش رسمة" until the load lands, and a frame taken then is a picture of nothing
            # that looks exactly like a file that could not be opened. The wait is for the line
            # the page prints when the drawing is in, not for more time: the moment has_drawing
            # turns true, the frame is taken.
            log.flush()
            if during_load:
                # Long enough for the engine to have said its first stage, short enough that the
                # read of a 25,000-primitive drawing is still running: his plan takes 71 seconds.
                time.sleep(8)
                log.flush()
                with open(log.name, "r", encoding="utf-8", errors="replace") as handle:
                    verdict = loading_frame_verdict(handle.read())
                if verdict == "skipped":
                    # Nothing is written: a file here would be the finished page wearing the
                    # loading name, and the gate would have to refuse it. The marker is what
                    # tells the gate the picture was skipped on purpose rather than lost.
                    print("during load: skipped: the drawing was already on screen before the "
                          "picture, so there is no loading frame to take")
                    with open(os.path.join(outdir, "loading-skipped.txt"), "w",
                              encoding="utf-8") as handle:
                        handle.write("skipped: the drawing was already on screen before the "
                                     "picture, so no loading frame was written\n")
                    return 0
                print("during load: the frame is taken while the drawing is still being read, "
                      "with the answer cache bypassed")
            deadline = time.time() + 180
            loaded = False
            while (not during_load) and time.time() < deadline:
                try:
                    with open(log.name, "r", encoding="utf-8", errors="replace") as handle:
                        text = handle.read()
                except OSError:
                    text = ""
                if "has_drawing=true" in text:
                    loaded = True
                    break
                time.sleep(2)
            print("drawing loaded:" if loaded else "drawing never loaded:", drawing)
            if loaded:
                time.sleep(4)  # the paint after the load, not another parse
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
        # A frame taken during the read is written under its own name. It used to be written as
        # `core-plan-window.png` like every other frame, in a directory of its own that was
        # newer than the real one, and the gate's search for the newest frame of that name then
        # found THIS one - so the picture the gate proved was the page before the drawing opened,
        # byte for byte the same file as the loading frame. Two names is what makes the two
        # frames two facts.
        stamp = "-loading" if during_load else ""
        window.save(os.path.join(outdir, f"core-{view}-window{stamp}.png"))
        ImageGrab.grab().save(os.path.join(outdir, f"core-{view}-desktop{stamp}.png"))
        if drawing and baseline_mode:
            # The baseline is a drawing with nothing in it: the same page, the same build, the
            # same open path, and a file whose ENTITIES section is empty. It has no journal row
            # worth asserting on and no elements to find - the picture and the counters line are
            # the whole point, and both are still taken below.
            print("baseline: the page has a drawing open and nothing in it")
        if drawing and not baseline_mode and not during_load:
            # The journal the page keeps beside its data. An open that draws a picture but
            # writes no row is the exact defect this check was written for, so it is read
            # here rather than assumed from the picture.
            data = env.get("CONTINUUM_DATA_DIR") or os.path.dirname(env.get("PROTO_SESSION", ""))
            journal = os.path.join(data, "core-history.jsonl") if data else ""
            rows = []
            if journal and os.path.exists(journal):
                with open(journal, "r", encoding="utf-8", errors="replace") as handle:
                    rows = [json.loads(line) for line in handle if line.strip()]
            print("journal:", journal, "rows:", len(rows))
            if not rows:
                raise Failure(f"the page opened {os.path.basename(drawing)} and wrote no row to its journal ({journal}); a journal that draws empty is the failure this frame exists to catch")
            # A row is not enough: it has to be a row about this drawing, with elements in it.
            # A journal that records some other file, or a read that found nothing, is the same
            # defect wearing a green tick.
            last = rows[-1]
            named = str(last.get("path") or "")
            elements = int(last.get("elements") or 0)
            print("journal row:", named, "elements:", elements)
            if os.path.basename(drawing) not in named:
                raise Failure(f"the journal's newest row is about '{named}', not about {os.path.basename(drawing)}")
            if elements < 1:
                raise Failure(f"the journal's row for {os.path.basename(drawing)} records {elements} elements")
            # And the picture: the plan is drawn in the column the rail leaves, and a page that
            # wrote a journal row while drawing nothing would pass every check above.
            page = window.crop((0, 0, int(w * 0.72), h)).convert("L")
            colours = page.getcolors(maxcolors=1 << 20) or []
            common = max(colours, key=lambda c: c[0])[0]
            ink = sum(count for count, value in colours if abs(value - common) > 10) / (page.width * page.height)
            print("ink in the drawing area: %.3f" % ink)
            if ink < 0.005:
                raise Failure(f"the drawing area carries {ink:.3%} ink, which is an empty page rather than {os.path.basename(drawing)}")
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

    # The counters the page draws in its header, in the page's own words, straight from the app's
    # stdout: gate counters: walls=N columns=N beams=N openings=N points=N. The gate does not read
    # the glyphs off the picture (there is no OCR on this runner), so it reads the line the app
    # printed for the same frame, from the same process. A frame without the line is a frame the
    # gate refuses, and the sidecar below is how the frame check learns the difference between
    # "the counters are zero" and "the app said nothing".
    counters = ""
    plan = ""
    units = ""
    applied = ""
    # How long the open took, in the app's own words: `core open: 114963 ms`. It is the number
    # that says whether the frame was five seconds from the page's wait or a minute from it, and
    # a gate that closes on a 115-second read with a 120-second cap has to say so where the
    # verdict is read, not only in a log line nobody opens.
    open_ms = ""
    gate_failures = []
    gate_count = None
    with open(os.path.join(outdir, "app.log"), "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            print("app:", line.rstrip())
            gate_failures = gate_failures_in([line]) + gate_failures
            counted = gate_failure_count([line])
            if counted is not None:
                gate_count = counted
            if line.strip().startswith("core open:"):
                open_ms = line.strip()
            elif line.strip().startswith("gate counters:"):
                counters = line.strip()
            elif line.strip().startswith("page: applied"):
                applied = line.strip()
            elif line.strip().startswith("gate plan:"):
                plan = line.strip()
            elif line.strip().startswith("gate units:"):
                # The unit decision the page made for this same frame, with the numbers behind it.
                # A size that came from a rule must never read as if the file had said it, so the
                # line travels with the frame it belongs to.
                units = line.strip()
    if gate_count not in (None, 0) or gate_failures:
        print(f"FAILED: the app's own gates failed on this frame: "
              f"{gate_count if gate_count is not None else len(gate_failures)} failure(s)",
              file=sys.stderr)
        for line in gate_failures:
            print(f"  gate: {line}", file=sys.stderr)
        print("the frame is not evidence while the app says its own gate failed", file=sys.stderr)
        return 1
    # The sidecar is written either way. Written only when the app said the line, a read that
    # never got to print it leaves no file, and the gate then says nothing at all about the
    # duration - which reads exactly like a read that was quick. `not_measured` is the honest
    # value: the app did not print a duration, so there is no duration to report.
    if open_ms:
        print("open:", open_ms)
    else:
        open_ms = "core open: not_measured (the app printed no read duration)"
        print("open:", open_ms)
    with open(os.path.join(outdir, f"core-{view}-open.txt"), "w", encoding="utf-8") as handle:
        handle.write(open_ms + "\n")
    with open(os.path.join(outdir, f"core-{view}-counters.txt"), "w", encoding="utf-8") as handle:
        handle.write(counters + "\n")
    with open(os.path.join(outdir, f"core-{view}-plan.txt"), "w", encoding="utf-8") as handle:
        handle.write(plan + "\n")
    with open(os.path.join(outdir, f"core-{view}-units.txt"), "w", encoding="utf-8") as handle:
        handle.write(units + "\n")
    # A frame is a claim that this file was drawn, and until now nothing tied the picture to the
    # file. The app says which file it applied - `app: page: applied "<name>"` - and the file
    # that was asked for has a hash. Both are written beside the frame, and a frame whose app
    # applied a different file is not that file's frame: it is a picture of whatever the app had
    # open, which is how two different drawings came to have one picture between them.
    # The baseline is a drawing with nothing in it, and the app applies a file only when the page
    # holds one: no line is printed for it, and that is the baseline being the baseline. It is
    # excluded here for the reason it exists - it is not a claim about a file.
    if drawing and not baseline_mode:
        want = os.path.basename(drawing)
        if not applied:
            raise Failure(
                f"the app never said which file it applied, and {want} was asked for; a frame "
                f"without that line cannot be tied to a file")
        # The path the app opened, not the name of the sheet inside it: a sheet called "نموذج"
        # is in every drawing that never named one, so a comparison of names says nothing about
        # which file was read. The line is `page: applied "<name>" path <path>`.
        opened = applied.split(" path ", 1)[1].strip() if " path " in applied else ""
        if not opened:
            raise Failure(
                f"the app applied {applied!r} without a path, and {want} was asked for; a frame "
                f"whose file is unknown is not this file's frame")
        same = os.path.normcase(os.path.abspath(opened)) == os.path.normcase(os.path.abspath(drawing))
        if not same:
            raise Failure(
                f"the app opened {opened!r} and {drawing!r} was asked for - this frame belongs "
                f"to another file")
        # The hash of the file the app says it opened, so the claim and the hash are about one
        # file and not two.
        with open(opened, "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()
        with open(os.path.join(outdir, f"core-{view}-source.txt"), "w", encoding="utf-8") as handle:
            handle.write(f"file={want}\nsha256={digest}\napplied={applied}\n")
        print(f"frame source: {want} sha256 {digest} applied {applied}")
    elif baseline_mode:
        print("frame source: none - the baseline is a drawing with nothing in it, and the app "
              "applies a file only when the page holds one")
    print("counters:", counters or "none printed by the app")
    print("plan:", plan or "none printed by the app")
    print("units:", units or "none printed by the app")
    return 0


if __name__ == "__main__":
    sys.exit(main())
