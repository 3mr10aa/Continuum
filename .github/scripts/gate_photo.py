"""The gate's photographs, moved out of the workflow and into a file that can be read.

This is the block that used to sit inline in build-windows.yml, moved here with its commands,
its output names and its messages unchanged, because the workflow file is at 499,813 bytes
against a hard ceiling of 500,000 and the solid view's frame needs a line of its own. Nothing
in here decides anything: it takes the pictures, copies them beside the verdict, and prints
what it copied. The verdict belongs to frame_gate.py.

What it photographs, exactly as before:
  the empty canvas   ci/drawings/empty.dxf, the baseline every frame is measured against
  each drawn case    the cases whose page route drew, one frame each, from core_shot.py
and for each frame the three sidecars the app printed for it: .counters, .plan, .units.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

WINDOW = "core-plan-window.png"
COUNTERS = "core-plan-counters.txt"
PLAN = "core-plan-plan.txt"
UNITS = "core-plan-units.txt"
#: The file the app says it applied, with the hash of the file that was asked for.
SOURCE = "core-plan-source.txt"


class Failure(Exception):
    """A photograph that did not happen, with the reason the person reading the log needs."""


def frame_ink(frame_path, baseline_path):
    """How many pixels in the canvas differ from the empty page of the same build.

    The window is the whole application, so counting "not background" counts the toolbar, the
    layer panel and the counters line as drawing. The empty page - a frame of the same build with
    a drawing open and nothing in it - carries all of that too, so the difference between the two
    pictures in the canvas area is what the drawing itself added. Measured on run 733's own
    frames: his plan 71,117, its body 66,567, the section 11,080, and the section's body 0 -
    zero, which is the frame the gate had called photographed.
    """
    try:
        from PIL import Image, ImageChops
    except ImportError:
        return None, 0
    if not (os.path.exists(frame_path) and os.path.exists(baseline_path)):
        return None, 0
    try:
        frame = Image.open(frame_path).convert("RGB")
        baseline = Image.open(baseline_path).convert("RGB")
    except Exception:  # noqa: BLE001 - an unreadable picture is not a measured one
        return None, 0
    if frame.size != baseline.size:
        baseline = baseline.resize(frame.size)
    width, height = frame.size
    box = (int(width * 0.20), int(height * 0.25), int(width * 0.80), int(height * 0.75))
    difference = ImageChops.difference(frame.crop(box), baseline.crop(box))
    pixels = list(difference.getdata())
    ink = sum(1 for pixel in pixels if pixel[0] > 16 or pixel[1] > 16 or pixel[2] > 16)
    return ink, len(pixels)


#: The frames the gate carries of his own drawings, grouped by the file each one is a picture of.
#: The two names in a group are the plan view and the solid view of one drawing, which is why a
#: group is the unit that decides the third state below: a solid view with nothing in it is only
#: believable next to a plan view of the same file that drew.
DRAWINGS = (
    ("Overall_Plan.dwg", ("gate-user-drawing.png", "gate-user-drawing-3d.png")),
    ("Cross_Section.dwg", ("gate-user-drawing-hatch.png", "gate-user-drawing-hatch-3d.png")),
)

#: Below this many pixels of difference from the empty page, a frame has drawn nothing.
INK_FLOOR = 500


def counters_of(out, stem):
    """The counters line the app printed beside a frame, or "" when it printed none."""
    path = os.path.join(out, stem + ".counters")
    if not os.path.exists(path):
        return ""
    return read(path)


def counter_value(line, key):
    """`walls=740` out of `gate counters: walls=740 ...`, or None when the line does not say."""
    found = re.search(r"\b" + key + r"=(\d+)\b", line or "")
    return int(found.group(1)) if found else None


def loading_frame_state(loading_exists, skipped, loading_digest, frame_digest):
    """What the frame taken during the read turned out to be.

    skipped:  the drawing was already on screen when the picture was due, so none was written -
              the read was over before the frame, and there is nothing to compare.
    same:     a file was written and it is the finished frame byte for byte - the skip did not
              fire, and what exists is one picture under two names.
    distinct: a real loading frame, different from the finished one.
    missing:  nothing was written and nothing said why.
    """
    if loading_exists:
        return "same" if loading_digest == frame_digest else "distinct"
    return "skipped" if skipped else "missing"


def classify_frame(ink, region, counters, sibling_ink, ink_floor=INK_FLOOR):
    """DRAWN, EMPTY-NO-SOLIDS, BLANK or NOT-MEASURED, from what was measured and what the app said.

    The rule the user set on 28 December, and all three parts are needed together for the third
    state: the drawing's own counters say walls=0 and columns=0, another frame of the same drawing
    put ink on the page above the floor, and the counters are not unknown. Then the frame is empty
    because the file has no solids to show, and it says so by name instead of counting as a pass or
    a failure. A frame with no ink whose counters name walls is a failure, always - that is the
    case the guard was written for, and `gate-user-drawing-hatch-3d.png` is the case it found: a
    canvas of nothing that the gate had called photographed.
    """
    if ink is None or not region:
        return "NOT-MEASURED"
    if ink >= ink_floor:
        return "DRAWN"
    walls = counter_value(counters, "walls") if counters else None
    columns = counter_value(counters, "columns") if counters else None
    if walls == 0 and columns == 0 and (sibling_ink or 0) >= ink_floor:
        return "EMPTY-NO-SOLIDS"
    return "BLANK"


def frame_ink_report(args):
    """Every frame the gate carries, measured against the empty page of the same build.

    A frame that exists is not a frame with a drawing in it: `gate-user-drawing-hatch-3d.png` was
    a completely empty canvas and the gate called it photographed, because the file was there. The
    pixels that differ from the baseline in the canvas area are what the drawing added, and a
    frame that added nothing is named in the summary and in the marker the missing frames use -
    unless it is empty because its own file has nothing to show, which is a state of its own and
    is printed as one.
    """
    blank, empty_by_file = [], []
    for drawing, names in DRAWINGS:
        measured = {}
        for name in names:
            frame_path = os.path.join(args.out, name)
            if not os.path.exists(frame_path):
                continue
            measured[name] = frame_ink(frame_path, os.path.join(args.out, "gate-baseline.png"))
        # The counters belong to the file, not to the picture: the solid view prints none of its
        # own, so the group takes them from whichever frame of it printed them.
        counters = ""
        for name in names:
            counters = counters_of(args.out, os.path.splitext(name)[0]) or counters
        drew = max((ink for ink, _region in measured.values() if ink is not None), default=0)
        for name in names:
            if name not in measured:
                continue
            ink, region = measured[name]
            if ink is None:
                print(f"gate frame ink: {name} not_measured (no baseline to compare against)")
                summary(f"frame {name}: ink not_measured, no baseline frame in this run")
                continue
            state = classify_frame(ink, region, counters, drew)
            print(f"gate frame ink: {name} ink_px={ink} of {region} - {state}")
            summary(f"frame {name}: ink_px={ink} of {region} - {state} ({drawing})")
            if state == "EMPTY-NO-SOLIDS":
                empty_by_file.append(
                    f"{name} (ink_px={ink}; {drawing} counters say walls=0 columns=0, and the same "
                    f"file's other frame drew {drew})")
            elif state == "BLANK":
                blank.append(f"{name} (ink_px={ink})")
    if empty_by_file:
        line = ("EMPTY-NO-SOLIDS - a frame with nothing to draw, not a frame that failed: "
                + ", ".join(empty_by_file))
        print(line)
        summary(line)
        with open(os.path.join(args.out, "gate-user-frame.empty-no-solids"), "w",
                  encoding="utf-8") as handle:
            handle.write(line + "\n")
    if blank:
        line = ("GATE INCOMPLETE - frame shows no drawing: " + ", ".join(blank)
                + " - the canvas is the empty page, so the gate proves a picture was taken, not a drawing drawn")
        print(line)
        summary(line)
        with open(os.path.join(args.out, "gate-user-frame.missing"), "w", encoding="utf-8") as handle:
            handle.write(line + "\n")


def newest(root, name, after):
    """The newest file called `name` under `root` that was written after `after`.

    PowerShell's `Get-ChildItem -Recurse -Filter | Where LastWriteTime -gt | Sort | Select -Last 1`,
    with the filter matched case-insensitively as `-Filter` does on Windows.
    """
    found = []
    for base, _dirs, files in os.walk(root):
        for entry in files:
            if entry.lower() != name.lower():
                continue
            path = os.path.join(base, entry)
            try:
                stamp = os.path.getmtime(path)
            except OSError:
                continue
            if stamp > after:
                found.append((stamp, path))
    if not found:
        return None
    found.sort()
    return found[-1][1]


def read(path):
    with open(path, encoding="utf-8", errors="replace") as handle:
        return handle.read().strip()


def summary(line):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def run(command, what):
    done = subprocess.run(command, shell=isinstance(command, str))
    if done.returncode != 0:
        raise Failure(f"{what} (exit {done.returncode})")


def sidecar(out, name, suffix, found, label, none_line):
    """Copy a sidecar beside the frame, or write an empty one, and print the same line as before."""
    path = os.path.join(out, os.path.splitext(name)[0] + suffix)
    if found:
        shutil.copyfile(found, path)
        print(f"gate {label}: {name} {read(path)}")
    else:
        open(path, "w", encoding="utf-8").close()
        print(f"gate {label}: {name} {none_line}")


def app_logs(runner_temp, after):
    """Every `app.log` the shots wrote under `runner_temp` after `after`.

    `core_shot.py` runs the app with its output going to a log inside a directory it makes with
    `tempfile.mkdtemp(dir=RUNNER_TEMP)`, one per shot - not to the directory these frames are
    copied into. Reading `out/app.log` found nothing and refused every frame: the path was
    assumed, not checked, and the first run that carried the check failed on it.
    """
    found = []
    for base, _dirs, files in os.walk(runner_temp):
        for entry in files:
            if entry.lower() != "app.log":
                continue
            path = os.path.join(base, entry)
            try:
                stamp = os.path.getmtime(path)
            except OSError:
                continue
            if stamp > after:
                found.append(path)
    return sorted(found)


def app_gate_failures(runner_temp, after):
    """The app's own gate failures for the frames this run took, from the logs it wrote.

    The app prints `GATE FAIL: ...` and carries on, so a frame can be taken while the app itself
    says something on it is wrong. A frame is not evidence then - and the count the app prints on
    its way out is read when it is there, with the lines as the evidence when the harness
    terminated it instead.

    Missing evidence is not a pass. No log at all, no reader to read one, or no log that reached
    `page: applied` are each a refusal: a frame from an app that fell over before it drew anything
    has no failures to report and is not a photograph of anything.
    """
    logs = app_logs(runner_temp, after)
    if not logs:
        raise Failure(
            f"no app.log was written under {runner_temp} for these frames, so there is no evidence "
            f"that the app drew anything or that its gates ran; a frame without its log is not "
            f"evidence")
    try:
        from gate_log import gate_verdict_failures
    except ImportError as why:
        raise Failure(f"the gate's log reader could not be imported ({why}), so the app's own "
                      f"verdict cannot be read and these frames are not evidence")
    total = 0
    applied = []
    for path in logs:
        with open(path, encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()
        # The app prints this once, from the one place that gives the strip its numbers, and only
        # after the page holds a drawing. Without it the app never reached the drawing, and zero
        # gate failures would mean "it never got far enough to fail".
        if any("page: applied" in line for line in lines):
            applied.append(path)
        total += gate_verdict_failures(lines)
    if not applied:
        raise Failure(
            f"none of the {len(logs)} app logs under {runner_temp} printed `page: applied`: the app "
            f"never got as far as drawing a file, so its silence about gate failures says nothing "
            f"about these frames")
    return total


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", required=True, help="the app the setup installed")
    parser.add_argument("--report", required=True, help="drawing_gate.py --report")
    parser.add_argument("--out", default="out")
    parser.add_argument("--baseline", default=os.path.join("ci", "drawings", "empty.dxf"))
    parser.add_argument("--runner-temp", default=os.environ.get("RUNNER_TEMP") or ".")
    parser.add_argument("--manifest", default=os.path.join("ci", "drawings", "manifest.json"),
                        help="the case list that pins each file's sha256")
    args = parser.parse_args()

    # The clock starts here: the app logs this run reads are the ones its own shots write, and
    # they are found by being newer than this. It is a name of its own because `started` is
    # reused inside the per-case loops below, and the last case's clock would then hide every log
    # written before it.
    run_started = time.time()

    # The report says which cases drew; the manifest says what each file's hash is. The report's
    # cases carry no hash, so a frame that asked the report for one got "unstated" for every
    # file - and two frames of one picture then read as "unstated and unstated are two files",
    # which is a claim about files the line cannot support. The hash comes from the manifest.
    sha_by_file = {}
    if os.path.exists(args.manifest):
        with open(args.manifest, encoding="utf-8") as handle:
            for case in json.load(handle).get("cases") or []:
                if case.get("file") and case.get("sha256"):
                    sha_by_file[os.path.basename(case["file"])] = case["sha256"]

    drawn = []
    if os.path.exists(args.report):
        with open(args.report, encoding="utf-8") as handle:
            drawn = [case for case in (json.load(handle).get("cases") or [])
                     if (case.get("page") or {}).get("ok")]
    if not drawn:
        return 0

    # The screen the frames are taken on, at the size the frame check was proved at.
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Add-Type -AssemblyName System.Windows.Forms; "
                    "try { Set-DisplayResolution -Width 1920 -Height 1080 -Force -ErrorAction Stop } "
                    "catch { Write-Host ('Set-DisplayResolution did not run: ' + $_.Exception.Message) }"],
                   shell=False)
    time.sleep(3)
    run([sys.executable, "-m", "pip", "install", "--quiet", "pillow"], "pillow did not install")

    # The user's own drawing, photographed by the same call the page makes.
    #
    # Every other frame here is of a file this repository owns, and the rule the user set is
    # that his drawings count as open only when one of them is drawn in a picture somebody can
    # look at. The file is downloaded into the runner's temporary directory, never into the
    # tree, and only the picture leaves - the same road the sample step already takes.
    try:
        samples = os.path.join("ci", "dwg-sample-ids.json")
        # Two of the user's drawings: the plan, and the one whose fills are real - the hatch
        # census has four buckets and a total, and a drawing with no fill in it can show
        # neither. Cross_Section.dwg carries 960 hatch lines, every one of them inside an
        # element, which is what the buckets are for.
        # One name per drawing, the solid view included: the 3D picture used to be written to a
        # single name inside this loop, so the second drawing's solid view replaced the first's
        # and the report called it "the 3D of his plan" when it was the cross section's. A frame
        # under the wrong name is a claim nobody can check.
        for wanted, out_name, solid_name in (
                ("Overall_Plan.dwg", "gate-user-drawing.png", "gate-user-drawing-3d.png"),
                ("Cross_Section.dwg", "gate-user-drawing-hatch.png", "gate-user-drawing-hatch-3d.png")):
            if not os.path.exists(samples):
                break
            with open(samples, encoding="utf-8") as handle:
                entries = json.load(handle).get("files") or []
            chosen = [entry for entry in entries if entry.get("name") == wanted]
            if chosen:
                entry = chosen[0]
                target = os.path.join(args.runner_temp, wanted)
                if not os.path.exists(target):
                    import urllib.request

                    # The download is not what the gate is measuring. It is timed on its own line
                    # (`fetch: <file> N ms`), retried four times, and the read that follows is
                    # reported separately: a slow or failed download must never be read as a slow
                    # or failed read. `expected_sha` is the manifest's own hash where the file is
                    # one of the repository's, and the Drive id otherwise.
                    url = "https://drive.google.com/uc?export=download&id=" + entry["id"]
                    fetch_started = time.time()
                    payload = None
                    last = None
                    for attempt in range(4):
                        try:
                            with urllib.request.urlopen(url, timeout=180) as response:
                                payload = response.read()
                            break
                        except Exception as error:  # noqa: BLE001 - retried, then named
                            last = error
                            print(f"fetch: {wanted} attempt {attempt + 1} failed: "
                                  f"{type(error).__name__}: {error}")
                            time.sleep(2 * (attempt + 1))
                    if payload is None:
                        print(f"fetch: {wanted} not_measured after 4 attempts: "
                              f"{type(last).__name__}: {last}")
                        summary(f"his drawing {wanted}: fetch not_measured, so this run says "
                                "nothing about it")
                        raise Failure(f"the drawing {wanted} could not be fetched, so it was not read")
                    with open(target, "wb") as out:
                        out.write(payload)
                    print(f"fetch: {wanted} {int((time.time() - fetch_started) * 1000)} ms downloaded")
                size = os.path.getsize(target)
                if entry.get("bytes") and size != entry["bytes"]:
                    print(f"gate user drawing: {wanted} arrived {size} bytes, the list says {entry['bytes']}")
                else:
                    # The page opens a DWG through the converter the payload ships, and the
                    # frame step does not set that path. The gate's own DWG cases are handed to
                    # the page as DWG with the converter named on the environment, so the same
                    # road here: the file stays a DWG and the converter is what the page uses.
                    # Converting it first was tried and the page opened the DXF as nothing at
                    # all - "مفيش رسمة" and every counter zero - which is a worse frame than none.
                    converter = os.environ.get("DWG2DXF") or ""
                    if not converter or not os.path.exists(converter):
                        for root in ("package", "installer"):
                            for dirpath, _dirs, files in os.walk(root):
                                if "dwg2dxf.exe" in files:
                                    converter = os.path.join(dirpath, "dwg2dxf.exe")
                                    break
                            if converter and os.path.exists(converter):
                                break
                    drawing = target
                    if converter and os.path.exists(converter):
                        os.environ["CONTINUUM_DWG2DXF_PATH"] = converter
                        os.environ["DWG2DXF"] = converter
                        print(f"gate user drawing: converter {converter}")
                    else:
                        print("gate user drawing: no dwg2dxf found, the page is handed the DWG alone")
                    started_user = time.time()
                    run([sys.executable, os.path.join(".github", "scripts", "core_shot.py"),
                         args.exe, "plan", drawing],
                        "the user's drawing could not be photographed")
                    # The solid view of the same file: a plan that draws and a body that does not
                    # is the case the user refuses, so the same open is photographed twice.
                    try:
                        run([sys.executable, os.path.join(".github", "scripts", "core_shot.py"),
                             args.exe, "3d", drawing],
                            "the user's drawing could not be photographed in 3d")
                        solid = newest(args.runner_temp, "core-3d-window.png", started_user)
                        if solid is not None:
                            shutil.copyfile(solid, os.path.join(args.out, solid_name))
                            print(f"gate user drawing 3d: {os.path.basename(solid)} copied")
                    except Failure as error:
                        print(f"gate user drawing 3d: not photographed: {error}")
                    # The page while the drawing is still being read: the progress line is on
                    # the strip only during the read, so a frame taken after the load can never
                    # show it. This one is taken eight seconds in, on the same file, and it is
                    # not required - a read served from the engine's cache is over before the
                    # frame - but when it exists it is the only proof the line is drawn.
                    loading_skipped = False
                    try:
                        started_loading = time.time()
                        run([sys.executable, os.path.join(".github", "scripts", "core_shot.py"),
                             args.exe, "plan", drawing, "--during-load"],
                            "the loading frame could not be taken")
                        # Its own name, not the gate's: the frame taken during the read is
                        # evidence beside the gate's picture, never the picture itself.
                        loading = newest(args.runner_temp, "core-plan-window-loading.png", started_loading)
                        if loading is not None:
                            shutil.copyfile(loading, os.path.join(args.out, out_name.replace(".png", "-loading.png")))
                            print(f"gate user drawing loading: {out_name.replace('.png', '-loading.png')} copied")
                        elif newest(args.runner_temp, "loading-skipped.txt", started_loading) is not None:
                            # The shot looked and found the drawing already in: the read was over
                            # before the picture, so there was never a loading moment to record.
                            # Saying that is the fact; writing the finished page under the loading
                            # name and refusing it afterwards is what made run 52956278952 red for
                            # a reason nobody could act on.
                            loading_skipped = True
                            print("gate user drawing loading: skipped: the drawing was already on "
                                  "screen before the picture, so there was no read to photograph")
                            summary("his drawing: loading frame skipped - the drawing was already on "
                                    "screen before the picture, so there was nothing loading to "
                                    "photograph")
                        else:
                            print("gate user drawing loading: no frame was written while it read")
                    except Failure as error:
                        print(f"gate user drawing loading: not photographed: {error}")
                    shot = newest(args.runner_temp, WINDOW, started_user)
                    if shot is None:
                        print(f"gate user drawing: no frame was written for {wanted}")
                    else:
                        # Named into the upload's own pattern: the gate-frames artifact takes
                        # out/gate-*.png, and a picture written beside them under another name
                        # stayed on the runner - the frame existed and nobody could look at it.
                        picture = os.path.join(args.out, out_name)
                        shutil.copyfile(shot, picture)
                        with open(picture, "rb") as handle:
                            digest = hashlib.sha256(handle.read()).hexdigest()
                        print(f"gate user drawing: {wanted} {size} bytes sha256={digest} -> {picture}")
                        # The counters beside the frame, in the artifact: the solid view of a
                        # drawing prints none of its own, and whether a frame that drew nothing is
                        # empty or broken is decided from the counters of the file it belongs to.
                        # A decision whose evidence stays on the runner is a decision nobody can
                        # check.
                        beside_counters = shot.replace(WINDOW, "core-plan-counters.txt")
                        if os.path.exists(beside_counters):
                            shutil.copyfile(beside_counters,
                                            os.path.splitext(picture)[0] + ".counters")
                        for suffix in ("counters.txt", "plan.txt", "units.txt", "source.txt"):
                            beside = shot.replace(WINDOW, "core-plan-" + suffix)
                            if os.path.exists(beside):
                                with open(beside, encoding="utf-8", errors="replace") as handle:
                                    print(f"gate user drawing {suffix}: {handle.read().strip()[:400]}")
                        # The read's own duration, into the step summary: a gate that closes on a
                        # read five seconds under its wait has to say so where the verdict is
                        # read. A number that only exists in a log line is a number nobody sees.
                        # Always, in every case: a duration nobody printed is reported as not
                        # measured, because a silent line reads as a fast read.
                        beside = shot.replace(WINDOW, "core-plan-open.txt")
                        duration = "core open: not_measured (no sidecar beside the frame)"
                        if os.path.exists(beside):
                            with open(beside, encoding="utf-8", errors="replace") as handle:
                                duration = handle.read().strip() or duration
                        print(f"his drawing: {wanted} {duration}")
                        summary(f"his drawing: {wanted} {duration}")
                        # And the one check that settles whether the gate proved the drawing or
                        # the loading screen: the two pictures must not be the same picture.
                        loading_picture = os.path.join(args.out, out_name.replace(".png", "-loading.png"))
                        loading_exists = os.path.exists(loading_picture)
                        loading_digest = ""
                        if loading_exists:
                            with open(loading_picture, "rb") as handle:
                                loading_digest = hashlib.sha256(handle.read()).hexdigest()
                            print(f"gate user drawing loading sha256={loading_digest}")
                        state = loading_frame_state(loading_exists, loading_skipped,
                                                    loading_digest, digest)
                        if state == "same":
                            # Not "the gate would prove a page with no drawing": the page HAS the
                            # drawing, and that is exactly why the second file is the first one.
                            line = (f"GATE INCOMPLETE - no loading frame: {out_name} and "
                                    f"{out_name.replace('.png', '-loading.png')} are one picture "
                                    f"(sha256 {digest[:16]}), so the frame taken during the read "
                                    "is a photograph of the finished page")
                            print(line)
                            summary(line)
                            with open(os.path.join(args.out, "gate-user-frame.missing"), "w",
                                      encoding="utf-8") as handle:
                                handle.write(line + "\n")
                        elif state == "distinct":
                            print(f"gate user drawing loading: a different picture from {out_name}, "
                                  "so the frame the gate proves is a frame after the read")
                        elif state == "missing":
                            # No loading frame and no reason given: the guard did not run. Said out
                            # loud, because a silent line reads as a guard that ran and passed.
                            print("gate user drawing loading: not_measured, the two frames were not compared")
                            summary(f"his drawing: loading frame not_measured, so {out_name} was not "
                                    "checked against it")
    except Exception as error:  # noqa: BLE001 - the picture is recorded as missing, not thrown away
        print(f"gate user drawing: not photographed: {type(error).__name__}: {error}")
    # The rule the user set: his drawings count as open only when one of them is drawn in a
    # picture somebody can look at. So a gate that says PASSED cannot do it without these two
    # files. A missing one is named here, in the step summary, and in a marker the workflow turns
    # into the one red that means "the gate did not close" - a green gate with no picture is the
    # lie this block exists to stop, and it is how run 52178370000 reported success while his
    # drawing had produced nothing.
    missing = [name for name in ("gate-user-drawing.png", "gate-user-drawing-3d.png",
                                 "gate-user-drawing-hatch.png", "gate-user-drawing-hatch-3d.png")
               if not os.path.exists(os.path.join(args.out, name))]
    if missing:
        line = ("GATE INCOMPLETE - frame not photographed: " + ", ".join(missing)
                + " - the gate above proves this repository's files, not his")
        print(line)
        summary(line)
        with open(os.path.join(args.out, "gate-user-frame.missing"), "w", encoding="utf-8") as handle:
            handle.write(line + "\n")

    # The empty canvas: the same app and build with a drawing this repository owns whose ENTITIES
    # section is empty. "No file at all" leaves the page's own sample plan on the screen, and a
    # frame measured against that is measured against another drawing.
    started = time.time()
    run([sys.executable, os.path.join(".github", "scripts", "core_shot.py"),
         args.exe, "plan", args.baseline, "--baseline"],
        "GATE FAILED: the empty canvas could not be photographed, so no frame has anything to be "
        "compared against")
    empty = newest(args.runner_temp, WINDOW, started)
    if empty is None:
        raise Failure("GATE FAILED: no frame was written for the empty canvas")
    baseline = os.path.join(args.out, "gate-baseline.png")
    shutil.copyfile(empty, baseline)
    empty_counters = newest(args.runner_temp, COUNTERS, started)
    empty_line = "none printed by the app"
    if empty_counters:
        shutil.copyfile(empty_counters, os.path.join(args.out, "gate-baseline.counters"))
        empty_line = read(os.path.join(args.out, "gate-baseline.counters"))
    # The unit decision for the empty canvas too: the baseline's own reading, so the two frames
    # are compared knowing what each one was told its size was.
    empty_units = newest(args.runner_temp, UNITS, started)
    empty_units_line = "none printed by the app"
    if empty_units:
        shutil.copyfile(empty_units, os.path.join(args.out, "gate-baseline.units"))
        empty_units_line = read(os.path.join(args.out, "gate-baseline.units"))
    print(f"gate baseline: gate-baseline.png {os.path.getsize(baseline)} bytes - the same build "
          f"with nothing open, counters: {empty_line}, units: {empty_units_line}")
    # After the baseline, not before it: the first version of this check ran above the baseline and
    # reported `not_measured (no baseline to compare against)` for all four frames of run
    # 52252972961 - a guard that could not run, saying so in a line nobody had asked for. A frame
    # is measured against the empty page, so the empty page has to exist first.
    frame_ink_report(args)

    frames = []
    # The list of frames is opened here and appended to as each one lands, not written at the end.
    # A run that dies on its fourth case used to leave no list at all, so the three frames it did
    # take were in the directory and nothing said what they were: run 52928922510 uploaded a
    # 736-byte gate-frames artifact and no pictures.
    frames_file = open(os.path.join(args.runner_temp, "gate-frames.txt"), "w", encoding="utf-8")
    # The md5 of every frame this run has written, so a second frame with the same bytes is
    # compared with the first instead of passing quietly.
    seen = {}
    for case in drawn:
        leaf = os.path.basename(case["file"])
        print(f"photographing {case.get('acad_version')}: {leaf}")
        started = time.time()
        run([sys.executable, os.path.join(".github", "scripts", "core_shot.py"),
             args.exe, "plan", case["file"]],
            f"GATE FAILED on the screen, page route, {case.get('acad_version')}, {leaf}: "
            f"the model drew and the page did not")
        shot = newest(args.runner_temp, WINDOW, started)
        if shot is None:
            raise Failure(f"GATE FAILED: no frame was written for {case.get('acad_version')}, {leaf}")
        name = f"gate-{case.get('acad_version')}-{os.path.splitext(leaf)[0]}.png"
        path = os.path.join(args.out, name)
        shutil.copyfile(shot, path)
        frames.append(path)
        frames_file.write(path + "\n")
        frames_file.flush()
        # The frame says which file it came from, by the hash the manifest pins. Two frames with
        # one md5 and two source hashes is either the same geometry saved twice or one frame
        # copied for two files, and the only way to tell is to print the source beside the
        # frame. On 26 December gate-2013 and gate-2018 came out byte-identical from files whose
        # sha256 differ, and nothing in the log said which file each picture belonged to.
        # The app's own account of what it applied, from the process that drew this frame, and
        # the hash of the file that was asked for. The manifest's hash alone says what the file
        # should have been; this says what the app drew, and core_shot refuses to hand back a
        # frame whose app applied a different file.
        applied_line = ""
        source_file = newest(args.runner_temp, SOURCE, started)
        if source_file:
            applied_line = read(source_file).strip()
        source_sha = sha_by_file.get(leaf) or case.get("sha256") or "unstated"
        with open(os.path.join(args.out, name + ".source"), "w", encoding="utf-8") as handle:
            handle.write(f"file={leaf}\nsha256={source_sha}\n{applied_line}\n")
        print(f"gate frame: {name} {os.path.getsize(path)} bytes source {leaf} sha256 {source_sha} "
              f"applied {applied_line.replace(chr(10), ' ') if applied_line else 'unstated'}")
        # The counters the app printed for this same frame, from the same process. The gate
        # refuses a frame without them instead of reading the picture as an empty drawing.
        sidecar(args.out, name, ".counters", newest(args.runner_temp, COUNTERS, started),
                "counters", "none printed by the app")
        # The plan's own numbers, for a frame that draws a mark instead of a drawing: span,
        # centre, the plan's own box and the wall lengths, from the app, for this frame.
        sidecar(args.out, name, ".plan", newest(args.runner_temp, PLAN, started),
                "plan", "none printed by the app")
        # The unit the page read this drawing in, with the numbers the decision used: an
        # undeclared drawing's size comes from a rule, so the frame says which rule and
        # which numbers, next to the frame it applies to.
        sidecar(args.out, name, ".units", newest(args.runner_temp, UNITS, started),
                "units", "none printed by the app")

        # Two files, one picture. The frame is a claim that this file was drawn; when two frames
        # come out byte-identical, either the two files hold the same drawing (libredwg's
        # example_20xx family is one drawing saved in several versions) or one of them was never
        # drawn. The two are told apart by what the reader decoded, which is in the counters
        # sidecar: same bytes and the same counts is the first, and the log says so; same bytes
        # and different counts is a frame that belongs to another file, and that is a failure.
        digest = hashlib.md5(open(path, "rb").read()).hexdigest()
        counters_line = read(os.path.join(args.out, os.path.splitext(name)[0] + ".counters"))
        earlier = seen.get(digest)
        if earlier is not None:
            other, other_sha, other_counters = earlier
            if "unstated" in (source_sha, other_sha):
                # A frame with no source hash is a frame nobody can tie to a file. That is a
                # failure, not a line that passes: "unstated" in both places made the comparison
                # below true-for-never and the run went green on no evidence at all.
                raise Failure(
                    f"GATE FAILED: {name} and {other} are the same picture and the source hash "
                    f"is unstated for {name if source_sha == 'unstated' else other}; a frame "
                    f"without provenance is not evidence that this file was drawn")
            if source_sha == other_sha and counters_line != other_counters:
                # One file, one picture, two readings. That is a reader that does not answer the
                # same way twice, and a gate that passes it is a gate that cannot be trusted to
                # compare anything.
                raise Failure(
                    f"GATE FAILED: {name} and {other} are the same file ({source_sha[:12]}) "
                    f"with one picture between them and different counts "
                    f"({counters_line!r} and {other_counters!r}) - the reader is not "
                    f"deterministic on this drawing")
            if source_sha != other_sha and counters_line != other_counters:
                raise Failure(
                    f"GATE FAILED: {name} and {other} are the same bytes, but the files differ "
                    f"({source_sha[:12]} and {other_sha[:12]}) and the reader decoded different "
                    f"things from them ({counters_line!r} and {other_counters!r}) - one of these "
                    f"frames belongs to the other file")
            if "unstated" in (source_sha, other_sha):
                # Two frames of one picture, and the hashes that would say whether the two files
                # hold one drawing are not in hand. Say that, and nothing more.
                print(f"gate frame: {name} is the same picture as {other} "
                      f"({'the same counts' if counters_line == other_counters else 'no counts to compare'}"
                      f"; the source hash is unstated for {name if source_sha == 'unstated' else other}, "
                      f"so this line cannot say whether one drawing was saved twice)")
            else:
                print(f"gate frame: {name} is the same picture as {other} "
                      f"({'the same counts' if counters_line == other_counters else 'no counts to compare'}"
                      f"; {source_sha[:12]} and {other_sha[:12]} are two files holding one drawing)")
        seen[digest] = (name, source_sha, counters_line)
        summary(f"gate: {case.get('acad_version')} {leaf} drawn and photographed, {name}")

    frames_file.close()
    # The app's own gates decide last, after the shots: a frame whose app said GATE FAIL is not
    # evidence, whatever the ink and the counters say about it. Read here, because the logs this
    # reads are the ones the shots above just wrote - asking at the top of the run found none and
    # refused every frame for the wrong reason.
    failed = app_gate_failures(args.runner_temp, run_started)
    if failed:
        # A frame and a refusal for the same app run is a contradiction, and the run fails on it:
        # `gate_photo` is the only judge of a frame run - the harness terminates the app, so its
        # own `gate failures:` line is never printed - which means this check cannot be the
        # softer of the two. A frame this step accepted while the log of the same run says a gate
        # refused something is a frame nobody can stand behind.
        raise Failure(f"contradiction: these frames were photographed and accepted, and the log of "
                      f"the same run says the app's own gate failed on {failed} line(s) (logs under "
                      f"{args.runner_temp}); a frame and a refusal for one run cannot both stand")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Failure as failure:
        print(str(failure), file=sys.stderr)
        sys.exit(1)
