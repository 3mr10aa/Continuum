"""The gate: a drawing must be drawn, on both routes, on every version band.

A build reported 21,404 elements decoded, 265 classes, 0 unknown - and drew nothing.
Elements are not shapes, and "the data was read, the geometry is pending" is the
sentence that let that ship. This gate exists so it cannot ship again.

It runs two routes on the same file, because the failure happened on one of them and
the other one would have refused instead:

  page  GET /v1/geometry - the route the Core page calls when a person opens a file.
        It must answer with walls and columns, and the picture that goes with it is
        taken by core_shot.py.
  tool  the unified reader the element ledger belongs to: DWG through LibreDWG's
        dwg2dxf, then elements, then the model. It must produce elements AND
        elements that carry a footprint. Elements with no footprints are the exact
        shape of the defect: decoded, named, drawn nowhere.

The files are never Amr's in the repository. In CI they are LibreDWG's own test
drawings, fetched at run time and checked against the sha256 in the manifest. On his
machine they are his own, from a folder he names, never committed and never uploaded.

What each case must show is not one rule: it is what the case's own manifest entry says the file
contains. A drawing whose content is a table on a sheet has no walls, and a gate that asks it for
walls gets them from a reader that invents them - which is what happened, and why every green
before 24 December 2026 was a false green. So the rule is read per case, and a case whose entry
does not say what it contains is refused by name rather than given a default.

And a refusal is not a failure by itself: a refusal that names its reason is the answer a
no-walls case asks for - the reader saying what it will not do - so it passes, and the line says
so. A refusal with no code is not a refusal, it is a crash wearing one, and it stays a failure.
A gate that counts every refusal as a failure makes the correct refusal look like a fault, and
the next person removes the guard to turn the light green.

Every failure names the route, the version, the file and the source.
"""
import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import tempfile
import urllib.error
import urllib.parse
import urllib.request


class Failure(Exception):
    """A gate that did not pass, with the route, version, file and source a person needs."""


# What a case must show is read from the case's own `why`, because the rule is not one rule.
# A drawing whose content is a table on a sheet has no walls in it, and a gate that asks it for
# walls is asking the reader to invent them - which is exactly what it did: on 22 December 2026
# the page route answered 24 walls for example_r14.dwg and the gate called that a pass, and the
# same file answered 0 walls on 24 December and the gate called it a failure. Neither number was
# a measurement of whether the reader reads; the first was a measurement of whether it invents.
EXPECTATIONS = (
    ("no walls", "no walls - the content is a table on a sheet",
     {"walls": "zero", "primitives": "above_zero"}),
    ("a plan with walls", "a plan with walls - the content is architectural",
     {"walls": "above_zero"}),
    # A drawing whose content is a grid, a hatch and structural linework has no walls in it, and
    # asking it for walls is asking the reader to invent them. SLAB.DWG is that drawing: 465
    # brick-sized blocks on B, a column grid on CEN, 46 hatches on H and HH, and four incidental
    # wall faces on S. Before this rule the gate passed it on the four and failed it on zero,
    # which is the same number read as a fact in one run and as a regression in the next.
    ("a slab drawing", "a slab drawing - a column grid, hatch and structural linework, no rooms",
     {"walls": "any", "primitives": "above_zero"}),
)


def expectation(case):
    """The rule this case's own manifest entry states, or a refusal that names what is missing.

    A case may also pin exact numbers - `"expect": {"walls_exactly": 187}` - and those are merged
    over the phrase's rule. That is how a generated plan at a known size is held to its size: a
    reader that stops pairing wall faces fails on the count, not only on zero.
    """
    why = str(case.get("why") or "")
    extra = case.get("expect") if isinstance(case.get("expect"), dict) else {}
    # A case whose file states no unit may still be judged, but only with the reason written
    # down in the case itself: the frame gate reads this and prints it, so the pass says why
    # instead of passing quietly. A file with no unit and no reason is a failure, not a default.
    named_unknown = str(case.get("units_unknown_ok") or "").strip()
    for phrase, name, rule in EXPECTATIONS:
        if phrase in why:
            merged = {**rule, **extra}
            if named_unknown:
                merged["units_unknown_ok"] = named_unknown
            return name, merged
    raise Failure(
        f"{case.get('acad_version')} {case.get('file')}: the manifest's why does not say what this "
        "file contains, so the gate cannot know what to require of it. Say it in the case's own "
        "why - 'no walls' for a file whose content is a table, 'a plan with walls' for one whose "
        "content is architectural, 'a slab drawing' for one whose content is a grid and a hatch - "
        "content is architectural - and the gate holds the case to that and nothing else.")


class FetchFailed(Failure):
    """A file the gate needs did not arrive. Not a verdict on this build.

    `raw.githubusercontent.com` answered 503 Backend.max_conn reached 179 times in one run, and
    that turned the gate red for a reason that says nothing about the code. A file that did not
    arrive is a case that was not measured: the run says nothing about it, and saying nothing is
    not the same as saying it failed.
    """


def fetch(url, expected_sha, expected_bytes, destination):
    """The file at url, verified against the sha the manifest pins it to.

    A download is not the gate's subject. `raw.githubusercontent.com` answered `503 Backend.max_conn
    reached` 179 times in one run (52237437461), and that turned a run red for a reason that says
    nothing about this build. So: a copy already on disk with the right sha is used and the time it
    took is printed as `fetch: ... cached`; a download is tried four times with a short backoff,
    because a 503 is the server asking for a moment; and what the read costs is printed apart from
    what the fetch cost, so a slow network can never be read as a slow reader.
    """
    started = time.time()
    if os.path.exists(destination):
        with open(destination, "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()
        if digest == expected_sha:
            print(f"fetch: {os.path.basename(destination)} 0 ms cached")
            return destination
    payload = None
    last = None
    for attempt in range(4):
        request = urllib.request.Request(url, headers={"User-Agent": "continuum-gate"})
        try:
            with urllib.request.urlopen(request, timeout=300) as answer:
                payload = answer.read()
            break
        except Exception as error:  # noqa: BLE001 - retried below, and named if it never works
            last = error
            print(f"fetch: {os.path.basename(destination)} attempt {attempt + 1} failed: "
                  f"{type(error).__name__}: {error}")
            time.sleep(2 * (attempt + 1))
    if payload is None:
        raise FetchFailed(f"could not fetch {url} after 4 attempts: {type(last).__name__}: {last}")
    print(f"fetch: {os.path.basename(destination)} {int((time.time() - started) * 1000)} ms downloaded")
    digest = hashlib.sha256(payload).hexdigest()
    if expected_sha and digest != expected_sha:
        raise Failure(f"{url} hashes to {digest}, and the manifest pins {expected_sha}; the file changed under the gate")
    if expected_bytes and len(payload) != expected_bytes:
        raise Failure(f"{url} is {len(payload)} bytes, and the manifest pins {expected_bytes}")
    with open(destination, "wb") as handle:
        handle.write(payload)
    return destination


def resolve(case, manifest, workdir, drawings_dir):
    """Where the drawing for this case is, and where it came from."""
    source = case.get("source") or "libredwg-test-data"
    if case.get("path") and source == "repo-fixture":
        # A file the repository owns. Its sha256 is checked the same way a downloaded one is, so
        # the gate proves the bytes in the tree rather than whatever happens to be there.
        path = os.path.abspath(case["path"])
        if not os.path.exists(path):
            raise Failure(f"{case.get('acad_version')}: {case['path']} is named in the manifest and is not in the tree")
        with open(path, "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()
        if case.get("sha256") and digest != case["sha256"]:
            raise Failure(f"{case.get('acad_version')}: {case['path']} hashes to {digest}, and the manifest pins {case['sha256']}")
        return path, source
    if case.get("path"):
        path = os.path.abspath(case["path"])
        if not os.path.exists(path):
            raise Failure(f"{case.get('acad_version')}: {path} is named in the manifest and is not on this machine "
                          f"(source: {source}). The gate cannot run on a file it does not have.")
        return path, source
    named = case.get("file")
    if not named:
        raise Failure(f"{case.get('acad_version')}: the manifest names no file for this version (source: {source})")
    if drawings_dir:
        candidate = os.path.join(drawings_dir, named)
        if not os.path.exists(candidate):
            raise Failure(f"{case.get('acad_version')}: {named} is not in {drawings_dir} (source: {source})")
        return candidate, source
    base = (manifest.get("sources", {}).get(source) or {}).get("base") or ""
    if not base:
        raise Failure(f"{case.get('acad_version')}: the manifest names no download base for source {source}")
    return fetch(base + named, case.get("sha256"), case.get("bytes"), os.path.join(workdir, named)), source


def judge_page(counts, model, expect):
    """What the page route's own numbers say about the file, judged by the manifest's rule.

    Split out of `page_route` so the rule can be proved without an engine: a reader that invents
    a wall from a table must fail here, and the proof of that is in `selftest()`.
    """
    walls, columns = int(counts.get("walls") or 0), int(counts.get("columns") or 0)
    openings, beams = int(counts.get("openings") or 0), int(counts.get("beams") or 0)
    primitives = int(counts.get("primitives") or 0)
    # The same four numbers on every route's line: how much was decoded, how much was drawn, and
    # how many of those are walls. On the page route the objects it decoded are the objects it
    # draws - one model - so the two counts agree here, and that is a fact about this route rather
    # than a copy of the other line. The object count comes from the model itself when the answer
    # carries one, because the counts are a summary of the model and the model is what is drawn.
    objects = sum(len(model.get(key) or []) for key in ("walls", "columns", "openings")) or (
        walls + columns + openings + beams)
    shapes = walls + columns + openings + beams
    # Which reader answered is part of the number: below 2018 the route is libre first and native
    # as a fallback, so two files that disagree may have been read by two different readers, and a
    # line that omits the route cannot tell that apart from a reader that reads one file and
    # invents on another.
    answered = model.get("route") if isinstance(model, dict) else None
    summary = (f"route={answered or 'unstated'} elements={objects} shapes={shapes} walls={walls} "
               f"columns={columns} openings={openings} beams={beams} primitives={primitives}")
    if str(expect.get("walls")) == "any":
        # No claim about walls either way: what this file must do is decode and answer. A wall
        # here is not a failure and its absence is not one - the file's content is its grid,
        # its hatch and its linework, and the frame is what shows it drew.
        if primitives <= 0:
            return None, (f"read nothing: {primitives} primitives decoded, and this file's "
                          f"content is linework the route must at least decode ({summary})"), None
        return summary + " (no claim about walls: the file's content is its grid, hatch and linework)", None, summary
    if str(expect.get("walls")) == "zero":
        # The manifest says this file has no walls. Then a wall here is not a pass, it is the
        # reader inventing one, and the number of them is the size of the invention.
        if walls + columns > 0:
            return None, (f"answered {walls} walls and {columns} columns on a file the manifest "
                          f"declares has none: the reader invented a wall from a table ({summary})"), None
        if primitives <= 0:
            return None, (f"read nothing: {primitives} primitives decoded, and the manifest declares "
                          f"this file's content is a table that the route must at least decode "
                          f"({summary})"), None
        return summary + " (0 walls, as the manifest declares; the content decoded)", None, None
    # A case may pin the exact numbers its own file was generated with. Size is the thing a
    # reader loses first when it regresses: faces stop pairing, gaps stop reading, and the answer
    # is still a model with walls in it - so "some walls" is not the test, the count is.
    for key, counted, label in (("walls_exactly", walls, "walls"), ("openings_exactly", openings, "openings")):
        pinned = expect.get(key)
        if pinned is None:
            continue
        if int(counted) != int(pinned):
            return None, (f"answered {counted} {label} and this case's own file has {pinned}: the "
                          f"count is the case's, not a rule's, so a difference here is a reading "
                          f"that changed ({summary})"), None
    if walls + columns <= 0:
        return None, f"answered with a model and no shapes ({summary})", None
    # The page route's own answer about whether it drew. Returning two values and letting the
    # caller append a hard-coded None made "drew" true only for the tool route, so a green
    # page-only run counted zero and failed itself.
    return summary, None, summary


def judge_refusal(code, body, expect):
    """A refusal from the page route: a named one is the answer a table case asks for.

    The engine's failure body is {"ok": false, "error": {"code": ..., "message": ...}}. Reading
    code and message off the top level printed "(422 )" - a refusal with no reason, which is the
    one thing a gate must never print. And on a file the manifest declares has no walls, a reader
    that refuses it by name has done what the case asks: the refusal is the pass. An unnamed
    refusal is still a failure, because a gate cannot agree with a reason nobody gave.
    """
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        named = f"({code} {error.get('code', '')}): {error.get('message', '')}"
        if str(expect.get("walls")) == "zero" and str(error.get("code") or "").strip():
            return (f"the reader refused it by name {named} - the manifest declares this file has "
                    f"no walls, so a named refusal is what the case asks for"), None, None
        return None, f"refused it {named}", None
    return None, f"refused it ({code}): {json.dumps(body)[:300]}", None


def page_route(session_path, drawing, expect=None):
    """GET /v1/geometry: what the Core page asks for when a person opens a file.

    `expect` is what the manifest says this file contains, read from the case's own `why`. It is
    not one rule for every file: a drawing whose content is a table on a sheet has no walls, and a
    gate that asked it for walls got them until 24 December 2026 - the reader made 24 walls out of
    the table's 24 solids - so every green before that date was a false green. Asking a table for
    walls does not prove the reader reads; it proves it invents.
    """
    if expect is None:
        expect = {"walls": "above_zero"}
    with open(session_path, "r", encoding="utf-8") as handle:
        session = json.load(handle)
    base = str(session.get("endpoint") or "").rstrip("/")
    token = str(session.get("token") or "")
    if not base:
        raise Failure("the engine's session names no endpoint, so the page route cannot be asked anything")
    url = base + "/v1/geometry?path=" + urllib.parse.quote(drawing)
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(request, timeout=300) as answer:
            code, body = answer.status, json.load(answer)
    except urllib.error.HTTPError as error:
        text = error.read().decode("utf-8", "replace")
        try:
            body = json.loads(text)
        except Exception:
            body = {"message": text[:400]}
        code = error.code
    except Exception as error:
        raise Failure(f"the page route could not be asked: {type(error).__name__}: {error}")
    if code != 200:
        return judge_refusal(code, body, expect)
    return judge_page(body.get("counts") or {}, body.get("model") or {}, expect)


def reader_probe(payload, drawing):
    """What the reader itself says about the file, asked without this gate's own project.

    When the unified route produces nothing, two very different things are possible: the
    reader cannot read the file, or the project this gate hands it was not understood. This
    line tells them apart instead of leaving the next reader to guess.
    """
    if not str(drawing).lower().endswith(".dwg"):
        return ""
    try:
        from continuum_mcp.drawing.dwg_route import read_dwg
        record = read_dwg(drawing, include_geometry=False)
    except Exception as error:  # noqa: BLE001 - the reason is the answer
        return f"asked on its own, the reader raised {type(error).__name__}: {error}"
    return (f"asked on its own, the reader says route {record.get('path')}, "
            f"{record.get('elements', 0)} elements, {record.get('geometry_count', 0)} geometry"
            + (", blocks_only" if record.get("blocks_only") else ""))


def sources_note(counts):
    rows = []
    for row in (counts.get("sources") or {}).values():
        rows.append(f"{row.get('filename')}: verdict {row.get('verdict')}, "
                    f"records_in {row.get('records_in')}, read {row.get('records_read')}, "
                    f"{row.get('records_note') or row.get('refusal_reason') or 'no note'}")
    return "; ".join(rows) if rows else "the ledger carries no source at all"


def placements_note(document):
    rows = []
    for row in document.get("placements") or []:
        rows.append(f"source {row.get('source_id')}: {row.get('state')} ({row.get('reason') or 'no reason given'})")
    return "; ".join(rows) if rows else "the document carries no placement"


def blocks_only_note(payload, drawing):
    """Why a DWG drew nothing, when the reason is that its content sits inside blocks."""
    if not str(drawing).lower().endswith(".dwg"):
        return ""
    try:
        from continuum_mcp.drawing.dwg_route import read_dwg
        record = read_dwg(drawing, include_geometry=False)
    except Exception as error:  # noqa: BLE001 - the reason is the answer, not a crash
        return f"and the reader could not say why: {type(error).__name__}: {error}"
    if record.get("blocks_only"):
        return (f"blocks_only: {record.get('elements', 0)} entities inside block definitions, none "
                f"placed (read through {record.get('path') or 'the reader'})")
    return ""


def tool_route(payload, drawing, workdir):
    """The unified reader: DWG through dwg2dxf, then the element ledger, then the model."""
    if payload and payload not in sys.path:
        sys.path.insert(0, payload)
    try:
        from continuum_mcp.programs.unified.contract import ledger
        from continuum_mcp.programs.unified.server import Workspace
    except Exception as error:
        raise Failure(f"the tool route's own code could not be imported from {payload}: {type(error).__name__}: {error}")

    # The reader takes a project file, with the drawings beside it.
    root = tempfile.mkdtemp(dir=workdir, prefix="tool-")
    copied = os.path.join(root, os.path.basename(drawing))
    shutil.copyfile(drawing, copied)
    # A DWG converted to DXF declares no unit, and the builder does not place a drawing whose
    # unit is neither declared nor established by a rule - it says so and builds nothing. That
    # is the app being honest, not the reader failing: the rule below is the same statement a
    # person makes on the Core page when the drawing carries no unit of its own.
    project = {"name": "gate", "levels": [{"id": "L00", "name": "L00", "elevation": 0, "height": 3200}],
               "drawings": [{"file": os.path.basename(copied), "id": "gate", "discipline": "arch",
                             "level": "L00"}],
               "unit_rules": {"gate": "mm"},
               # The sample is a drawing of a table, on layers called TAVOLO - Italian for
               # table - and no built-in rule names that. Elements are built from classified
               # layers, so without this the builder makes objects and no elements, which is
               # what a person sees as a drawing that opens and measures nothing. This is the
               # statement a person makes on the Core page: these layers are areas.
               "layers": [{"match": r"TAVOLO", "category": "space", "discipline": "arch"}]}
    project_path = os.path.join(root, "project.json")
    with open(project_path, "w", encoding="utf-8") as handle:
        json.dump(project, handle)
    try:
        space = Workspace(root)
        built = space.unified_build_model("project.json")
    except Exception as error:
        raise Failure(f"the tool route failed: {type(error).__name__}: {error}")
    document, model = space.document, space.model
    counts = ledger(document)
    elements = model.get("elements") or []
    drawn = [e for e in elements if e.get("footprint")]
    wall_elements = sum(1 for e in elements if str(e.get("category") or "").lower() == "wall")
    summary = (f"elements={counts.get('elements')} shapes={len(drawn)} walls={wall_elements} "
               f"objects={counts.get('objects')} unclassified={counts.get('objects_unclassified')}")
    # A source the reader refused is not "nothing was decoded": the reason is the answer, and it
    # is the difference between a file with no drawing in it and a machine that cannot read one.
    # A refusal is the reader saying it would not read the file, and the reader now says it in
    # one word. Anything else it reports - "counted", "placed", "read" - is a verdict on how much
    # it understood, and treating those as refusals is how a working reader was called broken.
    refused = [f"{row.get('filename')}: {row.get('refusal_reason') or row.get('records_note') or row.get('verdict')}"
               for row in (counts.get("sources") or {}).values() if row.get("verdict") == "refused"]
    if refused:
        return None, "refused the file - " + "; ".join(refused), False
    if counts.get("elements", 0) <= 0 and len(elements) <= 0:
        return None, (f"decoded nothing: no elements and no objects ({sources_note(counts)}; "
                      f"placement: {placements_note(document)}; "
                      f"the builder returned {built.get('elements')} elements, {built.get('objects')} "
                      f"objects, unrecognized layers {built.get('unrecognized_layers')}, notes "
                      f"{built.get('notes')}; "
                      f"{reader_probe(payload, drawing) or 'the reader was not asked'})"), False
    notes = [f"{row.get('filename')}: {row.get('records_note')}" for row in (counts.get("sources") or {}).values()
             if row.get("records_note")]
    if not drawn:
        # Nothing was placed. Before this is called an empty file, ask the reader why: a drawing
        # whose content sits inside block definitions has content and places none of it, which is
        # a different sentence from a drawing that decoded to nothing.
        blocks = blocks_only_note(payload, drawing)
        if blocks:
            return blocks, None, False
        return None, (f"decoded and drew nothing ({summary}). Elements are not shapes: every element it "
                      "built carries no footprint, which is the defect this gate exists for"), False
    if notes:
        summary += " (" + "; ".join(notes) + ")"
    return summary, None, True


def selftest():
    """The counting, proved on the manifests that would have caught each of its wrong versions.

    A gate that fails a green run, or counts one case twice, is worse than a miscounted line: it
    decides whether a build ships. So the cases run in process, with no engine:

      two page cases that drew           -> passes, and says 2 of 2
      one case on both routes, both drew -> passes, and says 1 of 1 (not 2 of 1)
      two page cases, neither drew       -> fails

    And the rule that reads the manifest, proved on the case that flipped on 24 December: a file
    the manifest declares has no walls, where the page route answers with walls, is the reader
    inventing a wall from a table. That is a refusal, and the refusal is the success.
    """
    import contextlib
    global page_route, tool_route, resolve
    problems = []
    work = tempfile.mkdtemp(prefix="gate-selftest-")
    session_path = os.path.join(work, "session.json")
    with open(session_path, "w", encoding="utf-8") as handle:
        json.dump({"endpoint": "http://127.0.0.1:1", "token": "selftest"}, handle)
    real_page, real_tool, real_resolve = page_route, tool_route, resolve
    resolve = lambda case, manifest, workdir, drawings_dir: (case["file"], "selftest")

    def run(cases, page_answer, tool_answer=None):
        global page_route, tool_route
        page_route = lambda session, drawing, expect=None: page_answer(drawing, expect)
        tool_route = (lambda payload, drawing, workdir: tool_answer(drawing)) if tool_answer \
            else (lambda payload, drawing, workdir: (None, "no tool route", None))
        manifest_path = os.path.join(work, "manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as handle:
            json.dump({"cases": cases}, handle)
        argv = sys.argv
        sys.argv = ["drawing_gate.py", "--manifest", manifest_path, "--session", session_path,
                    "--payload", "", "--work", work]
        buffer = io.StringIO()
        try:
            with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
                code = main()
        finally:
            sys.argv = argv
        return code, buffer.getvalue()

    def drew(drawing, expect=None):
        return ("walls 4, columns 0", None, "walls 4, columns 0")

    def empty(drawing, expect=None):
        return (None, "answered with a model and no shapes (walls 0)", None)

    # A table on a sheet, judged by the rule the real page_route applies to the same numbers.
    TABLE = {"walls": 0, "columns": 0, "openings": 0, "beams": 0, "primitives": 256}
    TABLE_WHY = ("the converter and the page route on that format. LibreDWG's example files are a "
                 "drawing of a table - open line segments on layers called TAVOLO, no walls")
    PLAN_WHY = "a plan with walls, doors and glazing on A-WALL, A-DOOR and A-GLAZ"

    # A slab drawing: it must pass with no walls at all, and it must still fail when nothing was
    # decoded. A rule that only ever says yes is not a rule.
    SLAB = {"walls": 0, "columns": 0, "openings": 0, "beams": 0, "primitives": 4741}
    SLAB_RULE = {"walls": "any", "primitives": "above_zero"}
    _, slab_problem, _ = judge_page(SLAB, {}, SLAB_RULE)
    if slab_problem is not None:
        problems.append(f"a slab drawing with no walls must pass its own rule, and it failed: {slab_problem}")
    _, slab_problem, _ = judge_page(dict(SLAB, primitives=0), {}, SLAB_RULE)
    if slab_problem is None:
        problems.append("a slab drawing that decoded nothing must fail its own rule, and it passed")
    try:
        code, out = run([{"acad_version": "R14", "file": "a.dwg", "routes": ["page"], "why": PLAN_WHY},
                         {"acad_version": "2018", "file": "b.dwg", "routes": ["page"], "why": PLAN_WHY}], drew)
        if code != 0:
            problems.append("a page-only manifest where every case drew must pass, and it failed")
        elif "2 of 2" not in out:
            problems.append("two page cases that drew must count 2 of 2, and the line said: "
                            + out.strip().splitlines()[-1][:200])

        code, out = run([{"acad_version": "R14", "file": "both.dwg", "routes": ["page", "tool"],
                          "why": PLAN_WHY}], drew, drew)
        if code != 0:
            problems.append("a case proved on both routes must pass, and it failed")
        elif "1 of 1" not in out:
            problems.append("one case on two routes must count 1 of 1, and the line said: "
                            + out.strip().splitlines()[-1][:200])

        code, out = run([{"acad_version": "R14", "file": "a.dwg", "routes": ["page"], "why": PLAN_WHY},
                         {"acad_version": "2018", "file": "b.dwg", "routes": ["page"], "why": PLAN_WHY}], empty)
        if code == 0:
            problems.append("a page-only manifest where nothing drew must fail, and it passed")

        # The named case: a reader that invents a wall from a table. The manifest says the file
        # has no walls; the page route answers 24 of them; the gate must refuse it and say what
        # the number is, because on 22 December the same answer was called a pass.
        invented = judge_page(dict(TABLE, walls=24), {}, {"walls": "zero", "primitives": "above_zero"})
        if invented[1] is None:
            problems.append("a reader that invents a wall from a table was called a pass, and that "
                            "is the false green this gate exists to end")
        elif "invented a wall from a table" not in str(invented[1]):
            problems.append("an invented wall was refused without naming it: " + str(invented[1])[:200])
        elif "24" not in str(invented[1]):
            problems.append("the refusal did not carry the number it refused: " + str(invented[1])[:200])

        # And the same file read honestly passes: 0 walls, the content decoded.
        honest = judge_page(TABLE, {}, {"walls": "zero", "primitives": "above_zero"})
        if honest[1] is not None:
            problems.append("a table read with 0 walls and 256 primitives must pass on the rule "
                            "its manifest states, and it was refused: " + str(honest[1])[:200])

        # A reader that refuses a table by name has done what the case asks; an unnamed refusal
        # is not a reason the gate can agree with.
        named = judge_refusal(422, {"error": {"code": "WALLS_WITHOUT_OPENINGS",
                                              "message": "603 walls and not one opening"}},
                              {"walls": "zero", "primitives": "above_zero"})
        if named[1] is not None:
            problems.append("a named refusal of a table was called a failure: " + str(named[1])[:200])
        elif "refused it by name" not in str(named[0]):
            problems.append("a named refusal passed without saying it was a refusal: " + str(named[0])[:200])
        unnamed = judge_refusal(422, {"error": {"code": "", "message": "no"}},
                                {"walls": "zero", "primitives": "above_zero"})
        if unnamed[1] is None:
            problems.append("an unnamed refusal of a table was called a pass")
        plan_named = judge_refusal(422, {"error": {"code": "X", "message": "no"}},
                                   {"walls": "above_zero"})
        if plan_named[1] is None:
            problems.append("a named refusal of an architectural drawing was called a pass")

        # And a file that decodes nothing is not a pass just because it has no walls.
        nothing = judge_page(dict(TABLE, primitives=0), {}, {"walls": "zero", "primitives": "above_zero"})
        if nothing[1] is None:
            problems.append("a table that decoded 0 primitives must fail, and it passed")

        # A case whose why says nothing about its content is refused by name, not given a default.
        try:
            expectation({"acad_version": "R14", "file": "c.dwg", "why": "it is a drawing"})
            problems.append("a case whose why says nothing about its content was given a rule anyway")
        except Failure as failure:
            if "does not say what this file contains" not in str(failure):
                problems.append("an unstated case was refused without saying what to add: "
                                + str(failure)[:200])

        code, out = run([{"acad_version": "R14", "file": "a.dwg", "routes": ["page"],
                          "why": TABLE_WHY}], lambda drawing, expect: judge_page(TABLE, {}, expect or {}))
        if code == 0:
            problems.append("a manifest of one table and nothing that draws must fail, and it passed")
        elif "no version band drew a shape" not in out:
            problems.append("a table-only manifest failed without saying that nothing drew: "
                            + out.strip().splitlines()[-1][:200])

        # A table proved and a plan that draws: two cases, one of them drawing, both proved.
        code, out = run([{"acad_version": "R14", "file": "t.dwg", "routes": ["page"], "why": TABLE_WHY},
                         {"acad_version": "R12", "file": "p.dxf", "routes": ["page"], "why": PLAN_WHY}],
                        lambda drawing, expect: judge_page(
                            TABLE if drawing.endswith(".dwg") else dict(TABLE, walls=5),
                            {}, expect or {}))
        if code != 0:
            problems.append("a table and a plan, both judged by their own entry, must pass, and it "
                            "failed: " + out.strip().splitlines()[-1][:200])
        elif "2 of 2 case(s) proved" not in out or "1 of those drew a shape" not in out:
            problems.append("a table and a plan must count 2 proved and 1 drawing, and the line "
                            "said: " + out.strip().splitlines()[-1][:220])
    finally:
        page_route, tool_route, resolve = real_page, real_tool, real_resolve
    for line in problems:
        print(f"SELFTEST FAILED: {line}", file=sys.stderr)
    if problems:
        return 1
    print("SELFTEST PASSED: a green page-only run counts its cases, a case on both routes counts "
          "once, a run that drew nothing fails, a table read honestly passes, and a reader that "
          "invents a wall from a table is refused by name")
    return 0


def converter_report(cases, workdir, payload, failures):
    """What the converter makes of two DWG cases, printed where the gate runs.

    Six DWG cases read as elements=0, walls=0, primitives=256 on 26 December - the same three
    numbers for six files with six different hashes - while the DXF case drew 187 walls. The
    question is not whether those drawings are alike; it is whether the converter hands back one
    file for every file it is given, and whether it says so when it fails. Two conversions,
    printed with their exit codes, sizes, hashes and line counts, answer that without a picture.
    """
    converter = os.environ.get("DWG2DXF") or ""
    if not converter:
        for candidate in ("dwg2dxf.exe", os.path.join("libredwg", "dwg2dxf.exe"),
                          os.path.join("dwg", "dwg2dxf.exe")):
            path = os.path.join(payload or "", candidate)
            if os.path.exists(path):
                converter = path
                break
    if not converter or not os.path.exists(converter):
        print("converter: no dwg2dxf found (DWG2DXF unset and none in the payload), so nothing "
              "is converted here")
        return
    # Every DWG case, not the first two: the question is whether two of them come back the same,
    # and the two that mattered on 26 December (example_2000 and example_2018) were neither first
    # nor adjacent. Six conversions cost a few seconds and print a line each.
    every_dwg = [case for case in cases if str(case.get("file", "")).lower().endswith(".dwg")]
    dwgs = every_dwg[:8]
    # A case dropped by the ceiling is a case nobody looked at. It is said out loud even when
    # the number is zero, so a manifest that grows past eight cannot lose one in silence.
    print(f"converter: {len(every_dwg)} DWG case(s) in the manifest, {len(every_dwg) - len(dwgs)} "
          f"dropped by the ceiling of 8")
    if not dwgs:
        print("converter: no DWG case in this manifest, so nothing is converted here")
        return
    import hashlib
    import subprocess
    for case in dwgs:
        source = case.get("file")
        if not source or not os.path.exists(source):
            print(f"converter: {source!r} is not on disk, so it is not converted here")
            continue
        out = os.path.join(workdir, os.path.splitext(os.path.basename(source))[0] + ".converted.dxf")
        if os.path.exists(out):
            os.remove(out)
        done = subprocess.run([converter, "-y", "-o", out, source],
                              capture_output=True, text=True, errors="replace")
        for line in (done.stdout or "").splitlines() + (done.stderr or "").splitlines():
            print(f"dwg2dxf: {line}")
        if os.path.exists(out):
            data = open(out, "rb").read()
            print(f"converter: {os.path.basename(source)} ({os.path.getsize(source)} bytes) -> "
                  f"{len(data)} bytes, sha256 {hashlib.sha256(data).hexdigest()}, "
                  f"exit {done.returncode}, {data.count(bytes([10]))} lines")
        else:
            print(f"converter: {os.path.basename(source)} ({os.path.getsize(source)} bytes) -> "
                  f"no file written, exit {done.returncode}")
            continue
        # And what the reader makes of the converted file, on its own. The page route reads a
        # 1.4 MB DXF out of this converter and answers primitives=256, elements=0, while a plain
        # DXF on the same run answers 857 primitives and 296 elements. Reading the converted file
        # here, with no app in the way, says which of the two is where the number is lost.
        try:
            if payload and payload not in sys.path:
                sys.path.insert(0, payload)
            from continuum_mcp.programs.unified.dxf_reader import read_dxf
            got = read_dxf(out)
            # Small lists and dicts are printed whole: `unsupported` names the record types the
            # reader did not read, and a size alone says how many were skipped without saying
            # which - which is the difference between "this file uses a table object" and "this
            # reader does not read walls".
            sizes = {}
            for key, value in got.items():
                if isinstance(value, (list, dict)):
                    sizes[key] = value if len(value) <= 24 else f"{len(value)} entries"
                else:
                    sizes[key] = value
            print(f"reader: {os.path.basename(out)} -> {sizes}")
        except Exception as error:
            print(f"reader: {os.path.basename(out)} -> {type(error).__name__}: {error}")
        # Where the lines are. The reader answers 258 entities and 16 blocks for six files of
        # very different sizes, which is not a partial reading of each file but the same reading
        # of all of them. Counting the records inside each SECTION says whether the drawing is
        # in ENTITIES, where a reader that reads ENTITIES finds it, or inside BLOCKS, where it
        # does not.
        #
        # Four ways this count could print an answer that is not one, and each is handled:
        # a blank line or a BOM before the first `0/SECTION` would shift every pair and name
        # every section wrongly, so the scan starts at the first real `0/SECTION`; a binary DXF
        # would decode to rubbish and print `{}`, which is not the same as "no sections", so the
        # binary signature is named; `0/BLOCK` and `0/ENDBLK` both open a block, so blocks are
        # counted by `0/BLOCK` alone and the line says so; and a file with no records in either
        # section is a check that measured nothing, so it fails instead of printing zeroes.
        try:
            data = open(out, "rb").read()
            if data.startswith(b"AutoCAD Binary DXF"):
                print(f"sections: {os.path.basename(out)} -> binary DXF, so this count does not "
                      f"read it (the reader converts binary itself; this probe does not)")
            else:
                raw = data.decode("utf-8", "replace").splitlines()
                start_at = None
                for i in range(len(raw) - 1):
                    if raw[i].strip() == "0" and raw[i + 1].strip() == "SECTION":
                        start_at = i
                        break
                if start_at is None:
                    print(f"sections: {os.path.basename(out)} -> no `0/SECTION` record at all, "
                          f"so this file is not a DXF this probe can count")
                    failures.append(f"converter: {os.path.basename(out)} has no SECTION record")
                else:
                    sections, blocks, current = {}, 0, None
                    index = start_at
                    while index + 1 < len(raw):
                        code, value = raw[index].strip(), raw[index + 1].strip()
                        if code == "0" and value == "SECTION":
                            current = raw[index + 3].strip() if index + 3 < len(raw) else "?"
                            sections.setdefault(current, 0)
                            index += 4
                            continue
                        if code == "0" and value == "ENDSEC":
                            current = None
                            index += 2
                            continue
                        if current is not None and code == "0":
                            sections[current] += 1
                            if current == "BLOCKS" and value == "BLOCK":
                                blocks += 1
                        index += 2
                    print(f"sections: {os.path.basename(out)} -> {sections} "
                          f"(blocks counted by 0/BLOCK alone: {blocks})")
                    if not sections.get("ENTITIES") and not sections.get("BLOCKS"):
                        failures.append(
                            f"converter: {os.path.basename(out)} has no records in ENTITIES and "
                            f"none in BLOCKS, so this count measured nothing")
        except Exception as error:
            print(f"sections: {os.path.basename(out)} -> {type(error).__name__}: {error}")


def step_summary(line):
    """The line in the step summary too, when the step has one."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--selftest", action="store_true",
                        help="prove the counting on two page-only cases, with no engine")
    parser.add_argument("--manifest", default="ci/drawings/manifest.json")
    parser.add_argument("--session", default=os.environ.get("PROTO_SESSION", ""))
    parser.add_argument("--payload", default=os.path.join("package"))
    parser.add_argument("--drawings-dir", default=os.environ.get("CONTINUUM_GATE_DRAWINGS", ""))
    parser.add_argument("--work", default=os.path.join(tempfile.gettempdir(), "gate-drawings"))
    parser.add_argument("--routes", default="")
    parser.add_argument("--report", default="", help="where to write what each route did, for the frames")
    args = parser.parse_args()
    if args.selftest:
        return selftest()

    os.makedirs(args.work, exist_ok=True)
    with open(args.manifest, "r", encoding="utf-8") as handle:
        manifest = json.load(handle)
    routes = [r.strip() for r in (args.routes or ",".join(manifest.get("routes") or ["page", "tool"])).split(",") if r.strip()]
    cases = manifest.get("cases") or []
    if not cases:
        raise Failure(f"{args.manifest} lists no drawings, so the gate would check nothing")

    failures = []
    drew = []
    proven = []
    report = []
    unmeasured = []
    for case in cases:
        version = str(case.get("acad_version") or "unstated")
        try:
            drawing, source = resolve(case, manifest, args.work, args.drawings_dir)
        except FetchFailed as missing:
            # Named and set aside, not failed: the case was never read, so nothing is claimed.
            print(f"  fetch  ----  {version} {case.get('file')}: {missing}")
            unmeasured.append(f"{version} {case.get('file')}")
            report.append({"acad_version": version, "file": case.get("file"),
                           "source": case.get("source"), "measured": False, "why": str(missing)})
            continue
        name = os.path.basename(drawing)
        print(f"--- {version} {name} (source: {source})")
        row = {"acad_version": version, "file": drawing, "source": source}
        # A case may name the routes it is asked of. The DWG bands are proved on the page route:
        # their content is a table, and asking the element builder for a footprint would be asking
        # it to invent a wall. The plan in the tree is asked of both.
        case_routes = [r.strip() for r in (case.get("routes") or routes) if str(r).strip()]
        if case.get("why"):
            print(f"     why: {case['why']}")
        case_drew = False
        case_proved = False
        case_failed = False
        try:
            expect_name, expect = expectation(case)
            print(f"     expect: {expect_name}")
            row["expect"] = expect_name
        except Failure as failure:
            print(f"  expect FAIL  file={name} {failure}")
            failures.append(f"{version}, {name}, source {source}: {failure}")
            report.append(row)
            continue
        for route in case_routes:
            try:
                if route == "page":
                    if not args.session or not os.path.exists(args.session):
                        raise Failure("no engine session was given, so the page route cannot be asked")
                    summary, why, _drew = page_route(args.session, drawing, expect)
                elif route == "tool":
                    summary, why, _drew = tool_route(args.payload, drawing, args.work)
                else:
                    raise Failure(f"'{route}' is not a route this gate knows; it runs page and tool")
            except Failure as failure:
                why, summary, _drew = str(failure), None, None
            if _drew:
                # A flag, not an entry: a case proved on two routes is one case, and appending
                # inside this loop counted it twice - "10 of 9" on a manifest of nine.
                case_drew = True
            if why:
                line = f"{route} route, {version}, {name}, source {source}: {why}"
                print(f"  {route:5s} FAIL  file={name} route={route} {why}")
                failures.append(line)
                case_failed = True
                row[route] = {"ok": False, "why": why}
            else:
                print(f"  {route:5s} ok    file={name} route={route} {summary}")
                row[route] = {"ok": True, "summary": summary}
        if case_drew:
            drew.append(f"{version} {name}")
        if not case_failed:
            case_proved = True
            proven.append(f"{version} {name}")
        row["proved"] = case_proved
        report.append(row)
    # Before the verdict: the converter's own numbers, so a run that reads nothing from a DWG
    # says why in the same log the drawing numbers are in.
    converter_report(report, args.work, args.payload, failures)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as handle:
            json.dump({"passed": not failures, "routes": routes, "cases": report}, handle, indent=1)
    if not failures and not drew:
        failures.append("no version band drew a shape: every file read as blocks_only or as nothing, "
                        "so this gate proved nothing about drawing")
    if unmeasured:
        line = ("gate: fixtures not fetched: " + ", ".join(unmeasured)
                + " - those cases were not measured, so this run says nothing about them")
        print(line)
        step_summary(line)
    if failures:
        for line in failures:
            print(f"GATE FAILED: {line}", file=sys.stderr)
        return 1
    # The count that matters is how many cases proved what their own manifest entry says they
    # contain, and how many of those drew a shape. Printing len(cases) as "drawing(s) drawn"
    # reported a number nobody had measured, and it read as ten drawings on a run where the frames
    # were of one. Every number here is labelled with what it counts.
    print(f"GATE PASSED on the routes: {len(proven)} of {len(cases)} case(s) proved what their "
          f"manifest entry says they contain, and {len(drew)} of those drew a shape on "
          f"{', '.join(routes)} ({len(cases)} case(s) are what the manifest lists, not a count of "
          f"what proved)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
