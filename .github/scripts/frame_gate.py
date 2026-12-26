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

Except where the drawing's own manifest entry says there is nothing to count. A drawing of a
table has no walls, so a frame of it draws the table and its counters say zero - and on 24
December the screen gate failed eight such frames with "the frame shows 239 shapes and the
counters say zero", which is the file being read correctly. So the rule is read per case, from
the same place the drawing gate reads it (`drawing_gate.expectation`): for a no-walls case the
frame must show a drawing, and zero counters is the expected answer rather than a failure. Every
line says which rule it applied, so a frame judged by the default can be told apart from one
judged by its own entry.
"""
import json
import os as _os_for_manifest
import os
import re
import sys
from collections import deque

from PIL import Image

# The pass rests on the counters agreeing with the frame, and on the frame holding a drawing's
# worth of separate shapes. Coverage is a secondary signal and only a floor against a blank frame:
# the thinnest correct drawing in this repository (the DXF plan) clears a genuinely empty baseline
# at 1.88%, so a floor of 0.5% sits well under it - a quarter of it - and a filled 3D view at 57%
# is not evidence of anything, which is why coverage cannot be the thing that decides.
MIN_COVERAGE = 0.005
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


# A frame with no case in the manifest cannot be held to a content rule, and asking it for walls
# is not a neutral default: on 24 December 2026 a slab drawing - 465 brick-sized blocks, a column
# grid, 46 hatches and 4 incidental wall faces - was measured against "walls above zero", which
# passes on a drawing that has almost none and would pass on a text table that had a few. So an
# unnamed frame is held to what the frame itself proves: ink that differs from the empty canvas,
# and enough of it to be a drawing. Nothing is claimed about what the file contains, because
# nothing measured it.
UNNAMED_RULE = ("a drawing with no case in the manifest - the frame must show ink, and the gate "
                "claims nothing about what the file contains")


def expectation_for(frame, manifest_path):
    """What the manifest says the drawing in this frame contains, and where it said it.

    The frame names the case when it can: `gate-R14-example_r14.png` carries the file's stem, and
    the installed frame carries a `.case` sidecar written by installed_shot.py. A frame nobody can
    name keeps the default rule, and says so.
    """
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from drawing_gate import Failure, expectation
    except Exception as error:  # noqa: BLE001 - the reason is the answer
        return (UNNAMED_RULE, {"walls": "any"},
                f"the gate's rule could not be read: {error}")
    stem = frame[:-4] if frame.lower().endswith(".png") else frame
    sidecar = stem + ".case"
    named = ""
    if os.path.exists(sidecar):
        named = open(sidecar, encoding="utf-8", errors="replace").read().strip()
    base = os.path.basename(named) if named else os.path.basename(frame)
    try:
        manifest = json.load(open(manifest_path, encoding="utf-8"))
    except Exception as error:  # noqa: BLE001
        return UNNAMED_RULE, {"walls": "any"}, f"no manifest at {manifest_path}: {error}"
    for case in manifest.get("cases") or []:
        leaf = os.path.basename(str(case.get("file") or case.get("path") or ""))
        if leaf and (leaf == base or os.path.splitext(leaf)[0] in base):
            try:
                name, rule = expectation(case)
                return name, rule, ""
            except Failure as failure:
                return UNNAMED_RULE, {"walls": "any"}, str(failure)
    return UNNAMED_RULE, {"walls": "any"}, f"{base} is not a case in {manifest_path}"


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


def units_for(frame):
    """The app's own line about the unit it read this frame in, or None when it printed none."""
    stem = frame[:-4] if frame.lower().endswith(".png") else frame
    sidecar = stem + ".units"
    if not os.path.exists(sidecar):
        return None
    with open(sidecar, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if line.strip().startswith("gate units:"):
                return line.strip()
    return None


def units_established(line):
    """Whether this frame's drawing has a size at all: a scale, and the rule that chose it.

    A drawing measured in the wrong unit is not the drawing: on 25 December a 58.5 metre sheet
    was read as 58.5 millimetres, every word on it fell under one pixel, and the gate passed the
    frame because it had ink. Ink is not the question this gate exists to answer on its own -
    `unit_rule.scale_to_mm=(not stated)` means the number on the screen is nobody's measurement.
    """
    if not line:
        return False, "the app printed no units line for this frame"
    if units_unknown_stated(line) is None:
        # Two different failures, said apart. A line with no `units_detail` at all is an app that
        # said nothing about the unit; a line whose object is there but has no `unit_unknown` is
        # an app that stopped answering this question while still answering others. Neither is
        # read as the next field along: a gate that certifies a smaller claim than it prints is
        # the gate that let a 58.5 metre sheet through as 58.5 millimetres.
        if units_detail_of(line) is None:
            return False, "units not established (the app printed no units_detail for this frame)"
        return False, "units not established (the app did not say whether the unit is unknown)"
    detail = units_detail_of(line) or {}
    scale = ""
    for name in ("scale_to_mm", "applied_mm"):
        value = detail.get(name)
        if isinstance(value, (int, float)):
            scale = repr(float(value))
            break
    if not scale:
        found = re.search(r"(?:scale_to_mm|scale_mm)=(\(not stated\)|[^\s]+)", line)
        scale = found.group(1) if found else ""
    if not scale or scale.startswith("(not"):
        return False, f"units not established (scale_to_mm {scale or 'missing'})"
    try:
        if float(scale) <= 0.0:
            return False, f"units not established (scale_to_mm {scale})"
    except ValueError:
        return False, f"units not established (scale_to_mm {scale})"
    rule = re.search(r'rule="(.*)"', line)
    if rule is not None and not rule.group(1).strip():
        return False, "units not established (the app stated no rule for the unit)"
    return True, ""


def units_detail_of(line):
    """The reader's own decision, as the JSON the app prints beside its scale.

    The app states what it decided in `units_detail` - one object, its own names - and prints it
    on the units line. Reading it as text was reading the shape of the sentence rather than the
    value: on 26 December the field was there, inside the object, and the gate failed the frame
    for not finding the word.
    """
    found = re.search(r"units_detail=(\{.*?\})\s+scale_mm=", line or "")
    if not found:
        return None
    try:
        detail = json.loads(found.group(1))
    except Exception:  # noqa: BLE001 - a line that will not parse says nothing, and says so
        return None
    return detail if isinstance(detail, dict) else None


def units_unknown_stated(line):
    """What the app itself says about the unit: 'true', 'false', '(not stated)', or None.

    Read as the field it is, never inferred from a missing scale. The field lives inside
    `units_detail` now, so the object is read first and the bare field is only a fallback for a
    line written before that object existed. A line that carries neither says nothing, and
    silence is not a no.
    """
    detail = units_detail_of(line)
    if detail is not None:
        value = detail.get("unit_unknown")
        if isinstance(value, bool):
            return "true" if value else "false"
        return None
    found = re.search(r"unit_unknown=(\(not stated\)|true|false)", line or "")
    return found.group(1) if found else None


def units_note(line):
    """The three fields the app states about the unit, printed in every verdict.

    `unit_unknown` is required and its absence fails the frame. `source` and `confidence` are
    printed whether or not they are there, and a missing one says `not stated` in the verdict
    rather than going quiet: a reader of the log must be able to tell "the app said nothing"
    from "the gate did not look".
    """
    bits = []
    for name in ("unit_unknown", "source", "confidence"):
        found = re.search(rf'{name}="([^"]*)"', line or "") or re.search(rf"{name}=(\S+)", line or "")
        value = found.group(1).strip() if found else ""
        if not value or value.startswith("(not"):
            bits.append(f"{name}: not stated")
        elif name == "unit_unknown":
            bits.append(f"{name}={value}")
        else:
            bits.append(f'{name}="{value}"')
    return ", ".join(bits)


def parse_counters(line):
    values = {}
    for name in FIELDS:
        found = re.search(rf"\b{name}=(\d+)", line)
        if not found:
            return None
        values[name] = int(found.group(1))
    return values


def selftest():
    """The rule, proved on frames built for the purpose, so it cannot be tuned by accident.

    Three frames over one empty baseline:
      a thin plan   twelve separate lines, about 0.9% of the canvas - thinner than the thinnest
                    correct drawing in this repository (1.88%), so it must pass, and it would
                    have failed the 1.0% floor this replaces
      a thumbnail   one small rectangle, the shape his file drew when the walls were one unit:
                    it must fail
      a blank page  the baseline itself with counters that say zero: it must fail
    """
    import tempfile
    from PIL import ImageDraw

    work = tempfile.mkdtemp(prefix="frame-selftest-")
    width, height = RIGHT, BOTTOM
    problems = []

    def frame(name, ink, counters, units=None):
        image = Image.new("RGB", (width, height), (12, 12, 14))
        draw = ImageDraw.Draw(image)
        ink(draw)
        path = os.path.join(work, name + ".png")
        image.save(path)
        with open(os.path.join(work, name + ".counters"), "w", encoding="utf-8") as handle:
            handle.write(counters + "\n")
        if units is None:
            units = ('gate units: declared=false unit_unknown=false source="derived" '
                     "confidence=\"high\" scale_to_mm=1000 extent=58.5 as_mm_m=0.0585 "
                     "as_m_m=58.5 rule=\"one unit is 1000 mm - m from the file own numbers\"")
        with open(os.path.join(work, name + ".units"), "w", encoding="utf-8") as handle:
            handle.write(units + "\n")
        return path

    def thin(draw):
        for index in range(12):
            x = 100 + index * 60
            draw.line([(x, 150), (x + 40, 700)], fill=(200, 200, 205), width=1)

    def thumbnail(draw):
        draw.rectangle([520, 400, 540, 430], fill=(210, 210, 215))

    def nothing(draw):
        return

    baseline = frame("baseline", nothing,
                     "gate counters: walls=0 columns=0 beams=0 openings=0 points=0")
    cases = [
        (frame("thin", thin, "gate counters: walls=5 columns=4 beams=0 openings=4 points=72"), True,
         "a thin but correct plan"),
        (frame("thumb", thumbnail, "gate counters: walls=4 columns=0 beams=0 openings=0 points=20"),
         False, "one small rectangle"),
        (frame("blank", nothing, "gate counters: walls=0 columns=0 beams=0 openings=0 points=0"),
         False, "a blank page with zero counters"),
        # Ink is not a measurement: the same frame as `thin`, with the unit nobody established.
        # This is the before-frame of 25 December - 4,131 primitives drawn, 39.61% coverage, and
        # a 58.5 metre sheet printed as 58.5 millimetres under it.
        (frame("nounit", thin, "gate counters: walls=5 columns=4 beams=0 openings=4 points=72",
               units='gate units: declared=(not stated) unit_unknown=false scale_to_mm=(not stated) '
                     'extent=(not stated) as_mm_m=(not stated) as_m_m=(not stated) rule=""'),
         False, "a frame drawn in a unit nobody established"),
        # A line that stopped carrying the field, with a scale and a rule that look complete.
        # The gate must not read the next field along and certify a smaller claim than it prints.
        (frame("nofield", thin, "gate counters: walls=5 columns=4 beams=0 openings=4 points=72",
               units='gate units: declared=false scale_to_mm=1000 extent=58.5 as_mm_m=0.0585 '
                     'as_m_m=58.5 rule="one unit is 1000 mm - m from the file own numbers"'),
         False, "a frame whose units line stopped stating unit_unknown"),
    ]
    for path, should_pass, what in cases:
        argv = sys.argv
        sys.argv = ["frame_gate.py", baseline, path]
        try:
            code = main()
        finally:
            sys.argv = argv
        if should_pass and code != 0:
            problems.append(f"{what} must pass, and the check failed it")
        if not should_pass and code == 0:
            problems.append(f"{what} must fail, and the check passed it")

    # The same ink again, with the app saying out loud that the file states no unit. Two frames
    # that differ only in whether a case names why it may still be judged: the named one passes
    # and prints its reason, the unnamed one fails. A pass here is never quiet.
    unknown_units = ('gate units: declared=false unit_unknown=true source="unknown" confidence="" '
                     'scale_to_mm=1 extent=3411857 as_mm_m=3411.857 as_m_m=3411857 '
                     'rule="read as mm from the walls"')
    named = frame("unknownok", thin, "gate counters: walls=5 columns=4 beams=0 openings=4 points=72",
                  units=unknown_units)
    unnamed = frame("unknownanon", thin, "gate counters: walls=5 columns=4 beams=0 openings=4 points=72",
                    units=unknown_units)
    named_manifest = os.path.join(work, "manifest.json")
    with open(named_manifest, "w", encoding="utf-8") as handle:
        json.dump({"cases": [{
            "acad_version": "R14",
            "file": "unknownok.dwg",
            "why": "a plan with walls - the content is architectural",
            "units_unknown_ok": "table on a sheet, units not stated - judged on ink only",
        }]}, handle)
    for path, extra, should_pass, what in [
        (named, [f"--manifest={named_manifest}"], True,
         "a frame whose file states no unit, with a reason named in the manifest"),
        (unnamed, [], False,
         "a frame whose file states no unit and no case names why"),
    ]:
        argv = sys.argv
        sys.argv = ["frame_gate.py", baseline, path] + extra
        try:
            code = main()
        finally:
            sys.argv = argv
        if should_pass and code != 0:
            problems.append(f"{what} must pass, and the check failed it")
        if not should_pass and code == 0:
            problems.append(f"{what} must fail, and the check passed it")
    for line in problems:
        print(f"SELFTEST FAILED: {line}", file=sys.stderr)
    if problems:
        return 1
    print("SELFTEST PASSED: a thin correct plan passes, a thumbnail fails, a blank page fails, "
          "a frame drawn in a unit nobody established fails however much ink it has, "
          "a frame whose units line stopped stating unit_unknown fails even with a scale and a rule, "
          "a file that states no unit passes only when its case names why and the verdict says so, "
          "and the same frame with no named reason fails")
    return 0


def main():
    if "--selftest" in sys.argv:
        return selftest()
    if len(sys.argv) < 3:
        print("error: frame_gate.py <baseline.png> <case.png>...", file=sys.stderr)
        return 2
    global manifest_path
    manifest_path = os.path.join("ci", "drawings", "manifest.json")
    for arg in sys.argv[1:]:
        if arg.startswith("--manifest="):
            manifest_path = arg.split("=", 1)[1]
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
    # The baseline speaks too: a check whose pass is silence cannot be audited, and a reader
    # cannot tell "the pixels were compared against an empty canvas" from "nothing ran".
    print(f"  baseline {sys.argv[1]}: counters="
          f"{baseline_counters or 'none printed by the app'} -> "
          f"{'PASS' if not baseline_problem else 'FAIL: ' + baseline_problem}")

    failed = []
    for path in [p for p in sys.argv[2:] if not p.startswith("--")]:
        reasons = []
        mask, size = differing(baseline, canvas(path))
        width, height = size
        ink = sum(sum(row) for row in mask)
        coverage = ink / (width * height)
        shapes = regions(mask, width, height)

        plan = plan_for(path)
        if plan:
            print(f"    {plan}")

        line = counters_for(path)
        values = parse_counters(line) if line else None
        units_line = units_for(path)
        units_ok, units_problem = units_established(units_line)
        # Printed for every frame, pass or fail, so the verdict always carries what the app said
        # about the unit - including the fields it did not state.
        print(f"    units: {units_note(units_line)}")
        total = sum(values.values()) if values else None
        rule_name, rule, rule_note = expectation_for(path, manifest_path)
        no_walls = str(rule.get("walls")) == "zero"
        any_walls = str(rule.get("walls")) == "any"
        if rule_note:
            print(f"    rule: {rule_name} ({rule_note})")
        else:
            print(f"    rule: {rule_name}")
        if line is None:
            reasons.append("the app printed no counters")
            counters_shown = "none"
        elif values is None:
            reasons.append("the app printed no counters")
            counters_shown = f"incomplete ({line})"
        else:
            counters_shown = ", ".join(f"{name} {values[name]}" for name in FIELDS) + f", total {total}"
            if not units_ok:
                # Before the ink: a frame with a size nobody measured is the failure this gate
                # exists for, and it must not be reachable by having drawn something.
                reasons.append(units_problem)
            elif units_unknown_stated(units_line) == "true":
                # The app says, in its own words, that it does not know this file's unit. A frame
                # drawn in a unit the file never stated is not a measurement of anything, however
                # much ink it has. A case may still be judged - but only when the case itself
                # names why, and the verdict prints that reason instead of passing quietly.
                named = str(rule.get("units_unknown_ok") or "").strip()
                if named:
                    print(f"    units: the file states no unit (unit_unknown=true) - "
                          f"accepted for a named reason: {named}")
                else:
                    reasons.append("units not established (the app says unit_unknown=true, and "
                                   "the manifest names no reason for this file)")
            if coverage < MIN_COVERAGE:
                reasons.append(f"frame shows no drawing (coverage {coverage * 100:.2f}% under "
                               f"{MIN_COVERAGE * 100:.1f}%)")
            if shapes < MIN_SHAPES:
                reasons.append(f"frame shows no drawing (ink_regions {shapes} under {MIN_SHAPES})")
            if any_walls:
                # No case, no claim: the coverage and shape floors above are the whole rule, and
                # the counters are printed beside the verdict for the person reading it.
                pass
            elif no_walls:
                # The manifest says this file has no walls: the frame must show the drawing, and
                # zero counters is the answer the file earns, not a failure.
                if total > 0:
                    reasons.append(f"the counters say {total} on a file the manifest declares has "
                                   f"none: the model invented elements for a table")
            else:
                if total == 0:
                    reasons.append("counters are all zero")
                if shapes >= MIN_SHAPES and total == 0:
                    reasons.append(f"the frame shows {shapes} shapes and the counters say zero")
                if total > 0 and shapes < MIN_SHAPES:
                    reasons.append(f"the counters say {total} and the frame shows {shapes} shape(s)")

        # `ink_regions`, not `shapes`: the app's own line prints `shapes=0` for a drawing whose
        # model has no shapes, and this number is the connected regions of ink that differ from
        # the empty canvas. Two different things were printed under one word on the same screen,
        # and a reader comparing them sees a contradiction that is not there.
        print(f"  frame {path}: coverage {coverage * 100:.2f}%, ink_regions {shapes}, "
              f"counters={counters_shown} -> "
              f"{'PASS' if not reasons else 'FAIL: ' + '; '.join(reasons)}")
        failed.extend(f"{path}: {reason}" for reason in reasons)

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
    print(f"GATE PASSED on the screen: {len(sys.argv) - 2} frame(s) measured against an empty "
          f"baseline, each with its counters")
    return 0


if __name__ == "__main__":
    sys.exit(main())
