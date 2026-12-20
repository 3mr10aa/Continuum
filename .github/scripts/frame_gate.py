"""The gate's real question: does the frame show a drawing, or does it show a screen?

The old assertion was on numbers from the page route, and it passed a build that photographed a
canvas with one small rectangle on it. A route that answers with walls is not a screen that drew
them. So this reads the picture:

  baseline   the same app, same build, same view, with no drawing open - the empty canvas
  coverage   the share of the canvas that differs from the baseline, so a surface that is part
             of the page cancels out and only what the drawing put there is counted
  shapes     connected regions of that difference, so one rectangle is one shape and a plan is
             many

Two thresholds, both of them numbers chosen from frames that exist rather than from taste:

  MIN_COVERAGE  1.0%  a single chip like the one photographed on 20 December covers well under
                      0.2% of the canvas, and every drawing the repository's fixtures draw covers
                      several percent. The gap between them is wide enough that the exact number
                      does not decide the verdict; 1.0% sits inside it.
  MIN_SHAPES    8     a drawing is many things; a canvas with one or two marks on it is not. The
                      fixtures produce tens of regions.

The counters the app draws in its own header are NOT read here: they are glyphs, and there is no
OCR on this runner. That gap is named in the gate's log rather than papered over - a frame with
many shapes and zero counters would pass this check, and the next step is the app printing its
counts to the log in the same run.
"""
import sys
from collections import Counter, deque

from PIL import Image

MIN_COVERAGE = 0.010
MIN_SHAPES = 8
TOP = 60
RIGHT = 1160
BOTTOM = 856


def canvas(path):
    image = Image.open(path).convert("RGB")
    width, height = image.size
    return image.crop((0, TOP, min(RIGHT, width), min(BOTTOM, height)))


def differing(baseline, case):
    """Pixels of the case that are not the baseline's, as a mask."""
    if baseline.size != case.size:
        raise SystemExit(f"the baseline is {baseline.size} and the frame is {case.size}; "
                         "two different window sizes cannot be compared")
    left = list(baseline.getdata())
    right = list(case.getdata())
    return [[sum(abs(a - b) for a, b in zip(right[i], left[i])) > 24
             for i in range(y * case.width, (y + 1) * case.width)]
            for y in range(case.height)], case.size


def regions(mask, width, height):
    seen = [[False] * width for _ in range(height)]
    count = 0
    for y in range(height):
        for x in range(width):
            if not mask[y][x] or seen[y][x]:
                continue
            count += 1
            queue = deque([(x, y)])
            seen[y][x] = True
            while queue:
                cx, cy = queue.popleft()
                for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                    if 0 <= nx < width and 0 <= ny < height and mask[ny][nx] and not seen[ny][nx]:
                        seen[ny][nx] = True
                        queue.append((nx, ny))
    return count


def main():
    if len(sys.argv) < 3:
        print("error: frame_gate.py <baseline.png> <case.png>...", file=sys.stderr)
        return 2
    baseline = canvas(sys.argv[1])
    failed = []
    for path in sys.argv[2:]:
        mask, size = differing(baseline, canvas(path))
        width, height = size
        ink = sum(sum(row) for row in mask)
        coverage = ink / (width * height)
        shapes = regions(mask, width, height)
        verdict = "ok"
        if coverage < MIN_COVERAGE:
            verdict = f"frame shows no drawing (coverage {coverage * 100:.2f}% under {MIN_COVERAGE * 100:.1f}%)"
            failed.append(f"{path}: {verdict}")
        elif shapes < MIN_SHAPES:
            verdict = f"frame shows no drawing (shapes {shapes} under {MIN_SHAPES})"
            failed.append(f"{path}: {verdict}")
        print(f"  frame {path}: coverage {coverage * 100:.2f}%, shapes {shapes} -> {verdict}")
    print("  the counters the app draws in its own header are not read: no OCR on this runner")
    if failed:
        for line in failed:
            print(f"GATE FAILED on the screen: {line}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
