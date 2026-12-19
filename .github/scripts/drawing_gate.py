"""The gate: a drawing of his must be drawn, not merely decoded.

Amr asked whether the app could take a drawing out of AutoCAD and bring it into Core,
and the answer that came back was 21,404 elements decoded, 265 classes, 0 unknown, and
zero geometry. Elements are not shapes, and "the data was read, the geometry is pending"
is the sentence that let that ship. This gate exists so it cannot ship again.

It asks the app's own route - the same GET /v1/geometry the Core page calls when a person
opens a file - for each drawing listed in ci/drawings/manifest.json, and fails when:

  * the manifest names no file for a version he owns, because a gate that skips a version
    is a gate over the versions that happened to be convenient;
  * the app refuses the file, and the refusal is printed with the version and the file;
  * the model carries no walls and no columns, which is the decoded-and-not-drawn case.

The picture is a separate proof and is taken by core_shot.py, which fails when the page
draws nothing where the drawing must be. Both are needed: a model with shapes that the
page cannot draw is the same empty screen to the person looking at it.

What this does not prove: that the shapes are the right shapes. Nobody has read his
drawing and compared it with the screen here. It proves something was drawn, in the
right number to be a drawing rather than a frame.
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request


class Failure(Exception):
    """A gate that did not pass, with the version and the file a person needs to fix it."""


def engine_call(session_path, drawing):
    with open(session_path, "r", encoding="utf-8") as handle:
        session = json.load(handle)
    base = str(session.get("endpoint") or "").rstrip("/")
    token = str(session.get("token") or "")
    if not base:
        raise Failure(f"the engine's session at {session_path} names no endpoint, so no drawing can be opened")
    url = base + "/v1/geometry?path=" + urllib.parse.quote(drawing)
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(request, timeout=180) as answer:
            return answer.status, json.load(answer)
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", "replace")
        try:
            return error.code, json.loads(body)
        except Exception:
            return error.code, {"message": body[:400]}
    except Exception as error:
        raise Failure(f"the engine could not be asked about {drawing}: {type(error).__name__}: {error}")


def check(session_path, case):
    version = str(case.get("acad_version") or "unstated")
    named = case.get("file")
    if not named:
        raise Failure(
            f"{version}: no drawing is named for this version in ci/drawings/manifest.json. "
            "The gate runs on his real drawings, one per version he owns, and it cannot run on "
            "a file it does not have. Nothing about this build is known until that file is there.")
    drawing = os.path.abspath(named)
    if not os.path.exists(drawing):
        raise Failure(f"{version}: {named} is in the manifest and is not in the tree, so the gate cannot open it")
    code, body = engine_call(session_path, drawing)
    name = os.path.basename(drawing)
    if code != 200:
        raise Failure(
            f"{version}, {name}: the app did not draw it ({code} {body.get('code', '')}) - "
            f"{body.get('message', '')}")
    counts = body.get("counts") or {}
    walls = int(counts.get("walls") or 0)
    columns = int(counts.get("columns") or 0)
    openings = int(counts.get("openings") or 0)
    print(f"{version}: {name} -> walls {walls}, columns {columns}, openings {openings}, "
          f"layers {len(body.get('layers') or [])}")
    if walls + columns <= 0:
        raise Failure(
            f"{version}, {name}: the drawing was decoded and nothing was drawn "
            f"(walls {walls}, columns {columns}). Elements are not shapes.")
    return walls + columns


def main():
    if len(sys.argv) < 2:
        print("usage: drawing_gate.py <session.json> [manifest.json]", file=sys.stderr)
        return 2
    session_path = sys.argv[1]
    manifest_path = sys.argv[2] if len(sys.argv) > 2 else "ci/drawings/manifest.json"
    try:
        with open(manifest_path, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
        cases = manifest.get("cases") or []
        if not cases:
            raise Failure(f"{manifest_path} lists no drawings, so the gate would check nothing")
        total = 0
        for case in cases:
            total += check(session_path, case)
        print(f"GATE PASSED: {len(cases)} drawing(s), {total} wall(s) and column(s) drawn")
        return 0
    except Failure as failure:
        print(f"GATE FAILED: {failure}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
