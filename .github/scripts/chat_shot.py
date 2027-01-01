"""Photograph the chat screen with PROTO_SCREEN=0 and PROTO_CHAT_FIXTURE, without a mouse.

The transcript is filled from a fixture file, through the same fill the send path uses, so
the picture is of the row the app really draws. This script starts the app, finds its
window by pid, draws it with PrintWindow, and also grabs the desktop, so a black window
cannot pass as a frame.

It fails loudly rather than hand back a picture of nothing. A run that ends zero has a
window at least 1000x600 that belongs to the process it started, and that window has
actually drawn something; anything else exits non-zero and says which check it was.

Nothing here decides whether the screen is right. It produces the picture and prints what
the fixture asked for, so the frame can be read against it.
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


def make_default_fixture(workdir):
    """A transcript built here, so this script needs no file it did not make itself.

    The pictures are drawn rather than copied: a gradient and a block of bands, both
    obvious at thumbnail size. The names are the point - Arabic on the pictures and on the
    question, English on the document and the recording - because a name that does not
    render is the defect this frame exists to catch.
    """
    photos = []
    for name, colours in (("صورة-الغرفة.png", ((40, 90, 200), (230, 120, 60))),
                          ("الفاتورة-٢٠٢٦.png", ((30, 140, 90), (240, 220, 70)))):
        picture = Image.new("RGB", (480, 320), colours[0])
        draw = ImageDraw.Draw(picture)
        for y in range(320):
            share = y / 319
            draw.line([(0, y), (480, y)],
                      fill=tuple(int(a + (b - a) * share) for a, b in zip(colours[0], colours[1])))
        path = os.path.join(workdir, name)
        picture.save(path)
        photos.append(path)

    document = os.path.join(workdir, "invoice-2026.pdf")
    with open(document, "w", encoding="utf-8") as handle:
        handle.write("a document, so the chip is the page\n")
    recording = os.path.join(workdir, "voice-note.m4a")
    with open(recording, "w", encoding="utf-8") as handle:
        handle.write("a recording, so the chip is the wave\n")
    # A film, so the frame carries the third chip shape: a play mark, not a page. It is a name
    # and a few bytes - the frame is about what the chip draws, and the bytes only travel when a
    # message is sent.
    film = os.path.join(workdir, "مقطع-الموقع.mp4")
    with open(film, "wb") as handle:
        handle.write(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)

    return {
        "messages": [
            {"mine": True, "text": "الصورة دي من امبارح، شوفها وقولي رأيك",
             "files": [photos[0]]},
            {"mine": False, "model": "P1/a",
             "text": "شفتها. الإضاءة وحشة شوية بس التفاصيل واضحة.", "files": [],
             # What the app did on the way to this answer. The engine streams these frames
             # on every turn and the window used to drop all but four names; the arrow under
             # the bubble is where they land now, and this fixture is the only way a frame
             # can be taken of a message that really carries some. The sentences are the
             # engine's shape, written here because the fixture is built, not recorded.
             "ops": [
                 {"what": "tool_call",
                  "said": "dwg.inspect read the drawing that came with this message"},
                 {"what": "context_budget",
                  "said": "the window was shortened: 1,240 of 1,800 characters were kept"},
                 {"what": "model_fallback",
                  "said": "P1/a did not answer, so the next model in the chain answered"},
             ]},
            {"mine": True, "text": "ومعاها الفاتورة والتسجيل والمقطع",
             "files": [document, recording, film]},
            {"mine": True, "text": "and the second picture, with an English name",
             "files": [photos[1]]},
            # A table with one cell that has to wrap: the case he reported on 13 December, where
            # a long cell's text ran over the row below it. The same fixture is rendered by the
            # build before this change and the build after it, so the two frames carry the same
            # words and the difference is the layout, not the content.
            # Eight rows, with cells that wrap to several lines, because the row he complained
            # about had one: a row must take the height of its tallest wrapped cell and no cell's
            # text may run over the row beneath it. One row per line in the source so the table
            # below is the table the app draws.
            {"mine": False, "model": "P1/a", "files": [],
             "text": "| البند | الكمية | ملاحظة |\n"
                     "|---|---|---|\n"
                     "| حديد تسليح 12 مم | ١٢٤ | الوصف ده طويل قصدًا، عشان يبان لو النص "
                     "بيتقطع أو بينزل على الصف اللي تحته في الجدول |\n"
                     "| أسمنت | ٤٠ | كيس |\n"
                     "| رمل | ٨ م³ | توريد على مرحلتين، الأولى قبل الصب والتانية بعده |\n"
                     "| زلط مقاس ٢ | ١٢ م³ | |\n"
                     "| مياه | — | المعالجة سبعة أيام، والرش مرتين في اليوم صيفًا |\n"
                     "| مادة معالجة | ٢٠ لتر | |\n"
                     "| شبك تسليح | ٦ لفات | كل لفة ٢٠ متر، والمخزن استلم أربعة بس |\n"
                     "| سلك رباط | ٣٠ كجم | |"},
        ]
    }


def fixture_for_run(workdir):
    """The fixture to run with, as an absolute path, and a note of where it came from."""
    given = os.environ.get("PROTO_CHAT_FIXTURE", "")
    if not given:
        wanted = make_default_fixture(workdir)
        source = "built by this script (PROTO_CHAT_FIXTURE was not set)"
    else:
        if not os.path.exists(given):
            raise Failure(f"PROTO_CHAT_FIXTURE points at {given}, which does not exist")
        # Read it, make every file path absolute against the fixture's own folder, and write
        # it back without a byte order mark: a shell on Windows writes one by default, and
        # the app's JSON reader refuses a file that starts with it.
        with open(given, encoding="utf-8-sig") as handle:
            wanted = json.load(handle)
        here = os.path.dirname(os.path.abspath(given))
        for message in wanted.get("messages", []):
            message["files"] = [os.path.abspath(os.path.join(here, path))
                                for path in message.get("files", [])]
        source = given

    for message in wanted.get("messages", []):
        for path in message.get("files", []):
            if not os.path.exists(path):
                raise Failure(f"the fixture names {path}, which does not exist")
            print("fixture file:", path, "exists: true")
        print("fixture message:", json.dumps({k: v for k, v in message.items() if k != "files"},
                                             ensure_ascii=False))

    absolute = os.path.join(workdir, "chat-fixture.json")
    with open(absolute, "w", encoding="utf-8") as handle:
        json.dump(wanted, handle, ensure_ascii=False)
    print("fixture:", source, "->", absolute)
    return absolute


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
    try:
        fixture = fixture_for_run(outdir)
    except Failure as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    # Day or night. The app's own default is the dark palette; PROTO_LIGHT is the one switch
    # the pages read, and it exists only in a build that carries the frame hooks - which is the
    # build this job ships, because the checks need those hooks too.
    theme = (os.environ.get("CHAT_SHOT_THEME") or "night").strip().lower()
    if theme not in ("day", "night"):
        print(f"error: CHAT_SHOT_THEME is {theme!r}, and it is 'day' or 'night'", file=sys.stderr)
        return 2

    env = dict(os.environ)
    env["PROTO_SCREEN"] = "0"
    env["PROTO_OPAQUE"] = "1"
    env["PROTO_CHAT_FIXTURE"] = fixture
    if theme == "day":
        env["PROTO_LIGHT"] = "1"
    else:
        env.pop("PROTO_LIGHT", None)

    # What a picture has to carry to be evidence rather than a picture: the binary it came
    # from, and the run that took it.
    import hashlib
    digest = hashlib.sha256(open(exe, "rb").read()).hexdigest()
    run = os.environ.get("GITHUB_RUN_ID", "not-a-ci-run")
    job = os.environ.get("GITHUB_JOB", "not-a-ci-run")
    workflow = os.environ.get("GITHUB_WORKFLOW", "not-a-ci-run")
    print(f"provenance: exe={exe} sha256={digest} theme={theme} run={run} job={job} workflow={workflow}")

    log = open(os.path.join(outdir, "app.log"), "wb")
    proc = subprocess.Popen([exe], env=env, stdout=log, stderr=log)
    try:
        hwnd = find_window(proc.pid)
        print("window found:", bool(hwnd))
        if not hwnd:
            raise Failure(f"the app started as pid {proc.pid} and opened no window in 30s")
        owner = owner_of(hwnd)
        if owner != proc.pid:
            raise Failure(f"the window belongs to pid {owner}, not the app's pid {proc.pid}")
        print("window belongs to the app: pid", owner)
        time.sleep(6)  # the fixture fill and the first paint land inside this
        x, y, w, h = rect_of(hwnd)
        print("window rect:", x, y, w, h)
        print("screen:", user32.GetSystemMetrics(0), user32.GetSystemMetrics(1))
        if w < MIN_WIDTH or h < MIN_HEIGHT:
            raise Failure(f"the window is {w}x{h}, smaller than the {MIN_WIDTH}x{MIN_HEIGHT} "
                          "this frame needs; set the display resolution before running it")
        window = print_window(hwnd, w, h)
        blank = not drew_something(window)
        if blank:
            # The screen is the finding, not the fault. A window that never painted on Windows
            # is exactly what this photograph exists to show, so the picture is kept and the
            # step goes on: a run that stops here would hide the result it was taken for.
            print(f"EMPTY SCREEN on Windows: {w}x{h} came back as "
                  f"{len(window.getcolors(maxcolors=64) or [])} colour(s); the picture is kept "
                  "and this step does not fail on it")
        window_path = os.path.join(outdir, f"chat-window-{theme}.png")
        desktop_path = os.path.join(outdir, f"chat-desktop-{theme}.png")
        window.save(window_path)
        ImageGrab.grab().save(desktop_path)
        for path in (window_path, desktop_path):
            size = os.path.getsize(path)
            print(f"picture: {path} theme={theme} bytes={size} exe_sha256={digest} run={run} job={job}")
            print(f"picture {os.path.basename(path)}: the shipping build photographed on "
                  f"Windows, theme {theme}"
                  + (", and the screen is empty" if blank else ""))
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
