"""The gate's real question: does the frame show a drawing, or does it show a screen?

The old assertion was on numbers from the page route, and it passed a build that photographed a
canvas with one small rectangle on it. A route that answers with walls is not a screen that drew
them. So this reads two things and refuses unless both agree:

  the picture   baseline = the same app, same build, same view, with no drawing open
                coverage = the share of the canvas that differs from that baseline, so a surface
                           that belongs to the page cancels out and only the drawing is counted
                shapes   = connected regions of that difference, so one rectangle is one shape
                           and a plan is many

  the counters  the line the app prints for that same frame, from the same process:
                    gate counters: walls=N columns=N beams=N openings=N points=N
                It is not read off the picture - there is no OCR on this runner - and it is not
                recomputed here either: it is the app's own line about the counters it drew.

Thresholds, chosen from frames that exist rather than from taste:

  MIN_COVERAGE  1.0%  a single chip like the one photographed on 20 December covers well under
                      0.2% of the canvas, and every drawing the repository's fixtures draw covers
                      several percent. The gap is wide enough that the exact number does not
                      decide the verdict; 1.0% sits inside it.
  MIN_SHAPES    8     a drawing is many things; a canvas with one or two marks on it is not. The
                      fixtures produce tens of regions.

The counters must be present, must not be all zero, and must agree with the picture in both
directions: a frame with many shapes whose counters say zero fails, and so does a frame whose
counters count something the picture does not show. A frame the app printed no counters for
fails as "the app printed no counters" rather than passing quietly.
"""
import os
import re
import sys
from collections import deque

from PIL import Image

MIN_COVERAGE = 0.010
MIN_SHAPES = 8
TOP = 60
RIGHT = 1160
BOTTOM = 856
FIELDS = ("walls", "columns", "beams", "openings", "points")


def canvas(path):
    image = Image.open(path).convert("RGB")
    width, height = image.size
    return image.crop((0, TOP, min(RIGHT, width), min(BOTTOM, height)))


def differing(baseline, case):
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


def counters_for(frame):
    """The app's own counters line for this frame, or None when it printed none."""
    stem = frame[:-4] if frame.lower().endswith(".png") else frame
    sidecar = stem + ".counters"
    if not os.path.exists(sidecar):
        return None
    with open(sidecar, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if line.strip().startswith("gate counters:"):
                return line.strip()
    return None


def plan_for(frame):
    """The app's own plan numbers for this frame, when it printed them."""
    stem = frame[:-4] if frame.lower().endswith(".png") else frame
    sidecar = stem + ".plan"
    if not os.path.exists(sidecar):
        return None
    with open(sidecar, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if line.strip().startswith("gate plan:"):
                return line.strip()
    return None


def parse_counters(line):
    values = {}
    for name in FIELDS:
        found = re.search(rf"\b{name}=(\d+)", line)
        if not found:
            return None
        values[name] = int(found.group(1))
    return values


def main():
    if len(sys.argv) < 3:
        print("error: frame_gate.py <baseline.png> <case.png>...", file=sys.stderr)
        return 2
    baseline = canvas(sys.argv[1])
    baseline_counters = counters_for(sys.argv[1])
    baseline_problem = ""
    if not baseline_counters:
        baseline_problem = "the baseline printed no counters"
    else:
        values = parse_counters(baseline_counters)
        if values is None:
            baseline_problem = f"the baseline counters line is incomplete: {baseline_counters}"
        elif sum(values.values()) != 0:
            baseline_problem = f"the baseline is not empty: {baseline_counters}"
        else:
            print(f"  baseline counters: {baseline_counters}")
    failed = []
    for path in sys.argv[2:]:
        mask, size = differing(baseline, canvas(path))
        width, height = size
        ink = sum(sum(row) for row in mask)
        coverage = ink / (width * height)
        shapes = regions(mask, width, height)
        print(f"  frame {path}: coverage {coverage * 100:.2f}%, shapes {shapes}")

        plan = plan_for(path)
        if plan:
            print(f"    {plan}")

        line = counters_for(path)
        if line is None:
            failed.append(f"{path}: the app printed no counters")
            print("    counters: none - the app printed no gate counters line for this frame")
            continue
        values = parse_counters(line)
        if values is None:
            failed.append(f"{path}: the app printed no counters")
            print(f"    counters: '{line}' is missing one of {', '.join(FIELDS)}")
            continue
        total = sum(values.values())
        shown = ", ".join(f"{name} {values[name]}" for name in FIELDS)
        print(f"    counters: {line} ({shown}, total {total})")

        if coverage < MIN_COVERAGE:
            failed.append(f"{path}: frame shows no drawing (coverage {coverage * 100:.2f}% under {MIN_COVERAGE * 100:.1f}%)")
        if shapes < MIN_SHAPES:
            failed.append(f"{path}: frame shows no drawing (shapes {shapes} under {MIN_SHAPES})")
        if total == 0:
            failed.append(f"{path}: counters are all zero")
        if shapes >= MIN_SHAPES and total == 0:
            failed.append(f"{path}: the frame shows {shapes} shapes and the counters say zero")
        if total > 0 and shapes < MIN_SHAPES:
            failed.append(f"{path}: the counters say {total} and the frame shows {shapes} shape(s)")
    if baseline_problem:
        # A baseline that draws something measures every frame against another drawing, and a
        # frame can pass that comparison while showing nothing of its own. That is not a small
        # risk: it happened on 20 December with the page's own demo on screen and zeros printed
        # beside it. So the baseline's own counters have to say zero, and the run is red when
        # they do not, whatever the frames say.
        failed.insert(0, f"the baseline canvas is not empty ({baseline_problem})")
    if failed:
        for line in failed:
            print(f"GATE FAILED on the screen: {line}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
