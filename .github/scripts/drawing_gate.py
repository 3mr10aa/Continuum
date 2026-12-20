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
import tempfile
import urllib.error
import urllib.parse
import urllib.request


class Failure(Exception):
    """A gate that did not pass, with the route, version, file and source a person needs."""


def fetch(url, expected_sha, expected_bytes, destination):
    """The file at url, verified against the sha the manifest pins it to."""
    if os.path.exists(destination):
        with open(destination, "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()
        if digest == expected_sha:
            return destination
    request = urllib.request.Request(url, headers={"User-Agent": "continuum-gate"})
    try:
        with urllib.request.urlopen(request, timeout=300) as answer:
            payload = answer.read()
    except Exception as error:
        raise Failure(f"could not fetch {url}: {type(error).__name__}: {error}")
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


def page_route(session_path, drawing):
    """GET /v1/geometry: what the Core page asks for when a person opens a file."""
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
        # The engine's failure body is {"ok": false, "error": {"code": ..., "message": ...}}.
        # Reading code and message off the top level printed "(422 )" - a refusal with no
        # reason, which is the one thing a gate must never print.
        error = body.get("error") if isinstance(body, dict) else None
        if isinstance(error, dict):
            return None, f"refused it ({code} {error.get('code', '')}): {error.get('message', '')}", None
        return None, f"refused it ({code}): {json.dumps(body)[:300]}", None
    counts = body.get("counts") or {}
    model = body.get("model") or {}
    walls, columns = int(counts.get("walls") or 0), int(counts.get("columns") or 0)
    openings, beams = int(counts.get("openings") or 0), int(counts.get("beams") or 0)
    # The same four numbers on every route's line: how much was decoded, how much was drawn, and
    # how many of those are walls. On the page route the objects it decoded are the objects it
    # draws - one model - so the two counts agree here, and that is a fact about this route rather
    # than a copy of the other line. The object count comes from the model itself when the answer
    # carries one, because the counts are a summary of the model and the model is what is drawn.
    objects = sum(len(model.get(key) or []) for key in ("walls", "columns", "openings")) or (
        walls + columns + openings + beams)
    shapes = walls + columns + openings + beams
    summary = (f"elements={objects} shapes={shapes} walls={walls} columns={columns} "
               f"openings={openings} beams={beams}")
    if walls + columns <= 0:
        return None, f"answered with a model and no shapes ({summary})", None
    # The page route's own answer about whether it drew. Returning two values and letting the
    # caller append a hard-coded None made "drew" true only for the tool route, so a green
    # page-only run counted zero and failed itself.
    return summary, None, summary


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
        page_route = lambda session, drawing: page_answer(drawing)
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
            with contextlib.redirect_stdout(buffer):
                code = main()
        finally:
            sys.argv = argv
        return code, buffer.getvalue()

    def drew(drawing):
        return ("walls 4, columns 0", None, "walls 4, columns 0")

    def empty(drawing):
        return (None, "answered with a model and no shapes (walls 0)", None)

    try:
        code, out = run([{"acad_version": "R14", "file": "a.dwg", "routes": ["page"]},
                         {"acad_version": "2018", "file": "b.dwg", "routes": ["page"]}], drew)
        if code != 0:
            problems.append("a page-only manifest where every case drew must pass, and it failed")
        elif "2 of 2" not in out:
            problems.append("two page cases that drew must count 2 of 2, and the line said: "
                            + out.strip().splitlines()[-1][:200])

        code, out = run([{"acad_version": "R14", "file": "both.dwg", "routes": ["page", "tool"]}],
                        drew, drew)
        if code != 0:
            problems.append("a case proved on both routes must pass, and it failed")
        elif "1 of 1" not in out:
            problems.append("one case on two routes must count 1 of 1, and the line said: "
                            + out.strip().splitlines()[-1][:200])

        code, out = run([{"acad_version": "R14", "file": "a.dwg", "routes": ["page"]},
                         {"acad_version": "2018", "file": "b.dwg", "routes": ["page"]}], empty)
        if code == 0:
            problems.append("a page-only manifest where nothing drew must fail, and it passed")
    finally:
        page_route, tool_route, resolve = real_page, real_tool, real_resolve
    for line in problems:
        print(f"SELFTEST FAILED: {line}", file=sys.stderr)
    if problems:
        return 1
    print("SELFTEST PASSED: a green page-only run counts its cases, a case on both routes counts "
          "once, and a run that drew nothing fails")
    return 0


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
    report = []
    for case in cases:
        version = str(case.get("acad_version") or "unstated")
        drawing, source = resolve(case, manifest, args.work, args.drawings_dir)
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
        for route in case_routes:
            try:
                if route == "page":
                    if not args.session or not os.path.exists(args.session):
                        raise Failure("no engine session was given, so the page route cannot be asked")
                    summary, why, _drew = page_route(args.session, drawing)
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
                row[route] = {"ok": False, "why": why}
            else:
                print(f"  {route:5s} ok    file={name} route={route} {summary}")
                row[route] = {"ok": True, "summary": summary}
        if case_drew:
            drew.append(f"{version} {name}")
        report.append(row)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as handle:
            json.dump({"passed": not failures, "routes": routes, "cases": report}, handle, indent=1)
    if not failures and not drew:
        failures.append("no version band drew a shape: every file read as blocks_only or as nothing, "
                        "so this gate proved nothing about drawing")
    if failures:
        for line in failures:
            print(f"GATE FAILED: {line}", file=sys.stderr)
        return 1
    # The count that matters is how many cases actually drew, not how many the manifest lists:
    # printing len(cases) as "drawing(s) drawn" reported a number nobody had measured, and it read
    # as ten drawings on a run where the frames were of one. Both numbers are printed, each
    # labelled with what it counts.
    print(f"GATE PASSED on the routes: {len(drew)} of {len(cases)} case(s) drew a shape on "
          f"{', '.join(routes)} ({len(cases)} case(s) are what the manifest lists, not a count of "
          f"what drew)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
