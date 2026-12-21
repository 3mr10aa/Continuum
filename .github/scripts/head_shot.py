"""Photograph the head row in both states: the menu button alone, and the four behind it.

The row is the thing Amr asked for twice and rejected twice, and until now no frame showed
it: the pictures in this workflow are Settings, the keys page, the Core page, the About page,
the chat transcript and the arena, and none of them opens the menu. So a build could ship with
the four answers always visible and every frame would still look fine.

The shell already knows how to open the row for a picture: PROTO_HEAD sets head-menu true at
startup, which is the same property the button toggles. Two frames are taken from the same
binary, one with it and one without, and then the pictures are compared:

  closed   the row must carry ink, and only on the left of it - the button, not the answers;
  open     the row must carry more ink than the closed one, to the right of it;
  both     the two frames must differ in the row, or the switch did nothing and this proves
           nothing.

What this does not prove: that the glyphs are a menu button and four labels. No OCR runs here,
and the frames are the evidence - the numbers only keep a frame that did not change from
passing as a picture of the change.
"""
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import about_shot as shot  # noqa: E402  - the window calls and the picture reader, one copy

HEAD_HEIGHT = 64


def capture(exe: str, outdir: str, name: str, head_open: bool):
    env = dict(os.environ)
    env["PROTO_SCREEN"] = "0"   # the chat, which is where the head row lives
    env["PROTO_OPAQUE"] = "1"
    if head_open:
        env["PROTO_HEAD"] = "1"
    else:
        env.pop("PROTO_HEAD", None)
    log = open(os.path.join(outdir, name + ".log"), "wb")
    proc = subprocess.Popen([exe], env=env, stdout=log, stderr=log)
    try:
        hwnd = shot.find_window(proc.pid)
        if not hwnd:
            raise shot.Failure(f"{name}: the app started as pid {proc.pid} and opened no window big enough in 45s")
        time.sleep(5)
        x, y, w, h = shot.rect_of(hwnd)
        image = shot.print_window(hwnd, w, h)
        path = os.path.join(outdir, name + ".png")
        image.save(path)
        print(f"{name}: {path} {w}x{h}")
        return image
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:
            pass
        log.close()


def head_band(image):
    return image.crop((0, 0, image.width, min(HEAD_HEIGHT, image.height)))


def changed_fraction(a, b) -> float:
    """How much of the row differs between the two frames, 0.0 to 1.0."""
    if a.size != b.size:
        return 1.0
    pa, pb = a.load(), b.load()
    width, height = a.size
    different = 0
    total = width * height
    for y in range(height):
        for x in range(width):
            ra, ga, ba = pa[x, y][:3]
            rb, gb, bb = pb[x, y][:3]
            if abs(ra - rb) + abs(ga - gb) + abs(ba - bb) > 40:
                different += 1
    return different / total if total else 0.0


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: head_shot.py <exe>", file=sys.stderr)
        return 2
    exe = os.path.abspath(sys.argv[1])
    if not os.path.exists(exe):
        print(f"error: no exe at {exe}", file=sys.stderr)
        return 2
    outdir = tempfile.mkdtemp(dir=os.environ.get("RUNNER_TEMP") or None)
    closed = capture(exe, outdir, "head-closed", head_open=False)
    opened = capture(exe, outdir, "head-open", head_open=True)

    band_closed, band_open = head_band(closed), head_band(opened)
    width, height = band_closed.width, band_closed.height
    # Two regions, because the two states differ in where the ink is: the button sits at the
    # left edge of the row, the four answers to its right. Both are measured as a fraction of
    # their own area, so a wide region is not called emptier just for being wide.
    button = (0, 0, min(100, width), height)
    answers = (min(100, width), 0, min(480, width), height)
    ink_button = shot.ink(band_closed, button)
    ink_closed_answers = shot.ink(band_closed, answers)
    ink_open_answers = shot.ink(band_open, answers)
    differ = changed_fraction(band_closed, band_open)
    print(f"head: closed - button {ink_button:.4f}, answers {ink_closed_answers:.4f}")
    print(f"head: open   - answers {ink_open_answers:.4f}")
    print(f"head: the two frames differ over {differ * 100:.2f}% of the row")

    problems = []
    if ink_button <= 0:
        problems.append("the closed row has no ink where the button is")
    if ink_closed_answers > 0.002:
        problems.append(f"the closed row carries {ink_closed_answers:.4f} ink where the answers "
                        "go: the four are visible with the row closed")
    if ink_open_answers <= ink_closed_answers:
        problems.append(f"opening the row did not add ink where the answers go "
                        f"({ink_closed_answers:.4f} -> {ink_open_answers:.4f})")
    if differ < 0.005:
        problems.append(f"the two frames differ over only {differ * 100:.2f}% of the row, so the "
                        "switch changed nothing and this frame proves nothing")
    if problems:
        print("FAIL: " + "; ".join(problems), file=sys.stderr)
        return 1
    print("ok: closed is the button alone, open carries the four, and the two frames differ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
