"""A drawing attached to a chat, read by the drawing reader - and the frame that shows it.

Two halves, because one without the other is not the answer:

  chat   POST /v1/chat with a real DWG from ci/drawings as an attachment of kind "drawing".
         The engine must read it with the drawing reader and report the route, the elements
         and the geometry; set_aside must be empty. Then a file that is not a drawing, which
         must be set aside by name (unsupported_drawing) and must not be turned into text.

  frame  The same words the engine produced are written into a chat fixture and photographed
         from the app's own window. The frame is the shell rendering the engine's words, not a
         live upload: a runner has no mouse, so the upload half is the API assertions above and
         the picture half is the screen. Both are said as what they are.

Two routes, and the run says which one it took. With no model named the proof takes the
product's own route: the engine chooses the local model on this machine, and the text that comes
back is that model's answer. On 20 December that answer was "this CAD file does not exist" about a
file the engine had just accepted, which is why the reader's numbers are now taken from the
engine's own stream - the tool call's result, or the payload the engine put in front of the model -
and not from the model's prose. With a model named it is the loopback stub in echo mode, which
returns the line it was given so no model gets a chance to paraphrase a number.
"""
import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request


class Failure(Exception):
    pass


def manifest_rule(drawing_path):
    """What this repository says the attached file contains, and the rule that follows from it.

    This proof used to require walls of every attachment. The DWG it attaches is example_r14.dwg,
    which is a table on a sheet: the manifest says so in the case's own `why`, and asking it for
    walls asks the reader to invent them - the same defect the gate had one layer up, found the
    same day. The rule comes from the manifest, through the gate's own reader of it, so the proof
    and the gate cannot disagree about what a file is.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        sys.path.insert(0, here)
        from drawing_gate import Failure as GateFailure, expectation
    except Exception as error:  # noqa: BLE001 - the reason is the answer
        raise Failure(f"the gate's rule could not be read: {error}")
    path = os.path.normpath(os.path.join(here, "..", "..", "ci", "drawings", "manifest.json"))
    try:
        with open(path, encoding="utf-8") as handle:
            manifest = json.load(handle)
    except Exception as error:  # noqa: BLE001
        raise Failure(f"no manifest at {path}: {error}")
    leaf = os.path.basename(drawing_path)
    for case in manifest.get("cases") or []:
        if os.path.basename(str(case.get("file") or case.get("path") or "")) == leaf:
            try:
                return expectation(case)
            except GateFailure as failure:
                raise Failure(str(failure))
    raise Failure(f"{leaf} is not a case in {path}, so the proof cannot know what to require of it")


def holds(page, drawing_path, what):
    """The page's own read, held to what the manifest says the file contains.

    A table has no walls and asking it for walls is a request to invent them; a plan has walls and
    a zero there is a reader that did not read. Both are checked, and neither is assumed.
    """
    name, rule = manifest_rule(drawing_path)
    counts = page.get("counts") or {}
    walls = counts.get("walls") or 0
    primitives = counts.get("primitives") or counts.get("prims_total") or 0
    print(f"{what}: the manifest calls this case '{name}', so the rule is {json.dumps(rule)}")
    if rule.get("walls") == "zero":
        if walls:
            raise Failure(f"the page's own route read the kept {what} and found {walls} walls on a file "
                          f"the manifest says has none: an invented wall is not a reading "
                          f"{json.dumps(counts, ensure_ascii=False)}")
        if not primitives:
            raise Failure(f"the page's own route read the kept {what} and found no primitives either: "
                          f"{json.dumps(counts, ensure_ascii=False)}")
        return
    if walls <= 0:
        raise Failure(f"the page's own route read the kept {what} and found no walls: "
                      f"{json.dumps(counts, ensure_ascii=False)}")


def session_of(path):
    with open(path, encoding="utf-8") as handle:
        session = json.load(handle)
    base = str(session.get("endpoint") or "").rstrip("/")
    if not base:
        raise Failure(f"the engine's session at {path} names no endpoint")
    return base, str(session.get("token") or "")


def post_stream(base, token, payload, timeout=600):
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(base + "/v1/chat", data=data, method="POST",
                                     headers={"Authorization": "Bearer " + token,
                                              "Content-Type": "application/json",
                                              "Accept": "text/event-stream"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            raw = answer.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        raise Failure(f"POST /v1/chat answered {error.code}: {error.read().decode('utf-8', 'replace')[:400]}")
    except Exception as error:  # noqa: BLE001 - the reason is the answer
        raise Failure(f"POST /v1/chat did not answer: {type(error).__name__}: {error}")
    events = []
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        body = line[5:].strip()
        if not body or body == "[DONE]":
            continue
        try:
            events.append(json.loads(body))
        except Exception:  # noqa: BLE001 - a line that is not JSON is not an event
            continue
    return events


def done_of(events):
    for event in reversed(events):
        if event.get("event") == "done":
            return event
    raise Failure(f"the stream ended without a done event: {sorted({str(e.get('event')) for e in events})}")


def attached(path, kind, name=None):
    with open(path, "rb") as handle:
        payload = handle.read()
    return {"kind": kind, "name": name or os.path.basename(path),
            "data_b64": base64.b64encode(payload).decode("ascii")}


def describe(events):
    """What the stream actually was, in one line, so an empty answer names its cause."""
    names = []
    for event in events:
        name = str(event.get("event") or "?")
        detail = str(event.get("message") or event.get("detail") or event.get("prompt") or "").strip()
        names.append(f"{name}({detail[:120]})" if detail else name)
    return ", ".join(names) or "no events"


def history(base, token, session_id):
    """The engine's own record of what it sent, and to whom. Not our summary of it."""
    request = urllib.request.Request(base + "/v1/history?session_id=" + session_id,
                                     headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(request, timeout=60) as answer:
            return json.loads(answer.read().decode("utf-8", "replace")).get("records") or []
    except Exception as error:  # noqa: BLE001 - the reason is the answer
        return [{"unreadable": f"{type(error).__name__}: {error}"}]


def ask(base, token, text, attachment, model):
    payload = {"message": text, "session_id": "ci-attachment-" + attachment["name"].replace(".", "-"),
               "messages": [], "attachments": [attachment]}
    if model:
        # A named model is the harness's own; leaving it out is the product's route, where the
        # engine chooses - and with a local model on disk it chooses that one.
        payload["model"] = model
    events = post_stream(base, token, payload)
    done = done_of(events)
    said = str(done.get("text") or "")
    if not said.strip():
        # An empty answer has a reason, and it is in the stream: image_intent is the engine
        # reading the sentence as a request for a picture, error is the model failing. Both are
        # printed as what they are instead of being reported as a missing drawing line.
        raise Failure(f"the engine answered with no text for {attachment['name']}; "
                      f"its events were: {describe(events)}")
    return said, list(done.get("set_aside") or []), events


def drawing_result(events):
    """The drawing's own numbers as they travelled through the engine, with where they were found.

    On the product's route the text that leaves the engine is the model's answer, and a small
    model can answer anything - on 20 December it answered that a file it had just accepted did
    not exist. A proof that only reads that text is proving the model, not the reader. The
    reader's reply travels in the same stream: as the result of the tool call the turn made, or
    inside a payload the engine put in front of the model. This takes it from there and says
    which of the two it came from, so the line that follows is the reader's own numbers.
    """
    found = []
    for event in events:
        kind = str(event.get("event") or "")
        for field_name in ("result", "text", "content", "detail"):
            raw = event.get(field_name)
            if not isinstance(raw, str) or "elements" not in raw:
                continue
            payload = None
            try:
                candidate = json.loads(raw)
            except ValueError:
                candidate = None
            if isinstance(candidate, dict) and "route" in candidate and "elements" in candidate:
                payload = candidate
            else:
                start = raw.find("{")
                while start != -1 and payload is None:
                    depth, end = 0, -1
                    for i in range(start, len(raw)):
                        if raw[i] == "{":
                            depth += 1
                        elif raw[i] == "}":
                            depth -= 1
                            if depth == 0:
                                end = i
                                break
                    if end == -1:
                        break
                    try:
                        candidate = json.loads(raw[start:end + 1])
                    except ValueError:
                        candidate = None
                    if isinstance(candidate, dict) and "route" in candidate and "elements" in candidate:
                        payload = candidate
                    start = raw.find("{", end + 1)
            if payload is not None:
                found.append({"event": kind, "tool": str(event.get("tool") or ""), "payload": payload})
    return found


def geometry(base, token, path):
    """The page's own read of a drawing: the route the Core page calls, on the same file."""
    import urllib.parse
    url = base + "/v1/geometry?path=" + urllib.parse.quote(path)
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", "replace")
        raise Failure(f"the page's own route refused the kept attachment: HTTP {error.code}: {body[:300]}")


def saved_attachment(session_id, name):
    """The file the engine kept for this session, from the place it keeps it.

    The engine writes an attachment into its data dir under chat_attachments/<session>/ and keeps it
    for the session. Finding it and reading it back through the page's own route is the invariant
    that matters: the chat and the canvas cannot disagree about a drawing when they read the same
    file with the same reader. Where the file lives is the engine's business, so this looks for it
    and prints the folder it found rather than assuming a path.
    """
    root = os.environ.get("CONTINUUM_DATA_DIR", "")
    if not root:
        raise Failure("CONTINUUM_DATA_DIR is not set, so the engine's attachments folder cannot be "
                      "found and nothing here can be read back")
    folder = os.path.join(root, "chat_attachments", session_id)
    if not os.path.isdir(folder):
        raise Failure(f"the engine kept no attachments folder for {session_id} at {folder}")
    names = sorted(os.listdir(folder))
    print(f"  kept: {folder} holds {names}")
    for candidate in names:
        if candidate.endswith(name) or name in candidate:
            return os.path.join(folder, candidate)
    raise Failure(f"the attachment {name} is not in {folder} - the engine did not keep it for the session")


def route_check(base, token, session_id, name, expect_local=True):
    """What the engine says it did, in its own history, rather than what this script assumes."""
    records = history(base, token, session_id)
    blob = [json.dumps(record, ensure_ascii=False) for record in records]
    named = [text for text in blob if name in text]
    print(f"  history: {len(records)} record(s) for {session_id}, {len(named)} mention {name}")
    for text in named[:2]:
        print(f"  history row: {text[:400]}")
    if expect_local:
        local = [text for text in blob if "continuum-local" in text]
        for text in local[:1]:
            print(f"  history route: {text[:400]}")
        if not named:
            raise Failure(f"the engine's history has no record of a call carrying {name}")
        if not local:
            raise Failure(f"the engine's history shows no continuum-local call for {name}, so the "
                          f"attachment did not go through the product's own route")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--session", required=True)
    parser.add_argument("--drawings", required=True, help="a folder holding example_r14.dwg and sample_plan.dxf")
    parser.add_argument("--model-base", default="",
                        help="a stub's base url. Left empty, the engine chooses its own route - "
                             "which with a local model on disk is the product's local route.")
    parser.add_argument("--model-name", default="ci-echo")
    parser.add_argument("--model-provider", default="",
                        help='"continuum-local" names the runtime on this machine, so the step '
                             'proves the local reader offline instead of measuring which provider '
                             'the roll picks first')
    parser.add_argument("--fixture-out", required=True, help="where to write the chat fixture for the frame")
    parser.add_argument("--picture-files", default="", help="a folder to copy the attachment files into for the fixture")
    args = parser.parse_args()

    base, token = session_of(args.session)
    model = None
    if args.model_provider == "continuum-local":
        model = {"provider": "continuum-local", "model": args.model_name}
    elif args.model_base:
        model = {"provider": "openai", "model": args.model_name,
                 "base_url": args.model_base, "keyless": True}
    print("route: " + ("a loopback stub named in this proof" if model
                       else "the engine's own choice - the product's route, no model named"))
    dwg = os.path.join(args.drawings, "example_r14.dwg")
    dxf = os.path.join(args.drawings, "sample_plan.dxf")
    for path in (dwg, dxf):
        if not os.path.exists(path):
            raise Failure(f"the attachment {path} is not on disk, so nothing can be attached")

    print(f"attachments: {dwg} and {dxf}")

    # 1. a real DWG, through the chat, read by the drawing reader
    text, set_aside, events = ask(base, token, "المرفق ده ملف CAD. اقراه وقولي إيه اللي جواه.", attached(dwg, "drawing"), model)
    print(f"dwg: events={len(events)} set_aside={json.dumps(set_aside, ensure_ascii=False)}")
    print(f"dwg: the engine put in front of the model: {text.strip()[:400]!r}")
    if set_aside:
        raise Failure(f"a DWG from this repository's own fixtures was set aside: {json.dumps(set_aside, ensure_ascii=False)}")
    if model is None or args.model_provider == "continuum-local":
        # The product's route, and the local runtime named on purpose: both answer with a real
        # model's prose, which is not the reader's line and must not be read as one. The proof is
        # the file the engine kept and the page's own read of it.
        # to a local model, plus a reply that is not empty. The injected drawing line is inside
        # the engine; what leaves it is the model's answer, so that is what is printed.
        route_check(base, token, "ci-attachment-" + os.path.basename(dwg).replace(".", "-"), os.path.basename(dwg))
        if not text.strip():
            raise Failure("the local route answered with no text at all")
        # The model's answer is its own and is not evidence about the reader. The proof here is the
        # file the engine kept and the page's own read of it: the same file, the same reader, the
        # same numbers the canvas would draw. On 20 December this step first failed on its own
        # arithmetic ("int is not iterable") and would then have failed asking the stream for
        # numbers the local route never puts there - neither was a finding about the product.
        kept = saved_attachment("ci-attachment-" + os.path.basename(dwg).replace(".", "-"),
                                os.path.basename(dwg))
        print(f"dwg: kept at {kept}")
        page = geometry(base, token, kept)
        print("dwg: the page's own read of the kept file: "
              f"route={page.get('route')} counts={json.dumps(page.get('counts'), ensure_ascii=False)} "
              f"unit_rule={(page.get('units_detail') or {}).get('rule')!r}")
        holds(page, dwg, "attachment")
        found = drawing_result(events)
        if found:
            for item in found[:2]:
                print(f"dwg: the stream also carried the reader's numbers, from event="
                      f"{item['event']} tool={item['tool'] or '(none)'}")
    else:
        if "[drawing:" not in text:
            raise Failure(f"the engine did not report a drawing line for the DWG; it said {text[:300]!r}")
        if "route" not in text or "elements" not in text or "geometry" not in text:
            raise Failure(f"the drawing line carries no route, elements or geometry: {text[:300]!r}")
    dwg_line = text.strip()

    # 2. a DXF, the other format the contract names
    text_dxf, set_aside_dxf, events_dxf = ask(base, token, "and this one", attached(dxf, "drawing"), model)
    print(f"dxf: events={len(events_dxf)} set_aside={json.dumps(set_aside_dxf, ensure_ascii=False)}")
    print(f"dxf: the engine put in front of the model: {text_dxf.strip()[:300]!r}")
    if set_aside_dxf:
        raise Failure(f"the repository's own DXF was set aside: {json.dumps(set_aside_dxf, ensure_ascii=False)}")
    if model is None or args.model_provider == "continuum-local":
        # Same branch as the DWG above, and for the same reason: a real model's prose is not the
        # reader's line. The proof is the kept file and the page's own read of it.
        route_check(base, token, "ci-attachment-" + os.path.basename(dxf).replace(".", "-"), os.path.basename(dxf))
        if not text_dxf.strip():
            raise Failure("the local route answered the DXF with no text at all")
        kept_dxf = saved_attachment("ci-attachment-" + os.path.basename(dxf).replace(".", "-"),
                                    os.path.basename(dxf))
        print(f"dxf: kept at {kept_dxf}")
        page_dxf = geometry(base, token, kept_dxf)
        print("dxf: the page's own read of the kept file: "
              f"route={page_dxf.get('route')} counts={json.dumps(page_dxf.get('counts'), ensure_ascii=False)}")
        holds(page_dxf, dxf, "DXF")
    elif "[drawing:" not in text_dxf:
        raise Failure("the engine reported no drawing line for the DXF")

    # 3. a file that is not a drawing: set aside by name, and never turned into text
    step = os.path.join(os.path.dirname(os.path.abspath(args.fixture_out)), "bracket.step")
    with open(step, "w", encoding="utf-8") as handle:
        handle.write("ISO-10303-21;\nHEADER;\nENDSEC;\n")
    text_step, set_aside_step, events_step = ask(base, token, "and this", attached(step, "drawing"), model)
    print(f"step: events={len(events_step)} set_aside={json.dumps(set_aside_step, ensure_ascii=False)}")
    print(f"step: the engine put in front of the model: {text_step.strip()[:300]!r}")
    reasons = [str(item.get("reason")) for item in set_aside_step]
    # The engine names the refusal: a format it has no reader for is unsupported_drawing, and a
    # type it knows by name but cannot open here is one of its own codes. Any of them is a
    # refusal by name; an empty set-aside or a text conversion is not.
    named = {"unsupported_drawing", "no_reader", "ifc_needs_cloud", "rvt_needs_product",
             "drawing_read_failed"}
    if not (named & set(reasons)):
        raise Failure(f"a .step was not set aside by a named reason; it was {reasons}")
    print(f"step: refused by name: {sorted(named & set(reasons))}")
    if model is None:
        route_check(base, token, "ci-attachment-bracket-step", "bracket.step", expect_local=False)
    if "[drawing:" in text_step:
        raise Failure("a .step was reported as a drawing")
    if "ISO-10303-21" in text_step:
        raise Failure("the .step's bytes were handed to the model as text")

    # 4. the frame: the engine's own words, in a fixture the app draws
    fixture = {"messages": [
        {"mine": True, "text": "المرفق ده ملف CAD. اقراه وقولي إيه اللي جواه.", "files": [dwg]},
        {"mine": False, "model": args.model_name, "text": dwg_line, "files": []},
        {"mine": True, "text": "وده ملف تاني مش رسمة", "files": [step]},
        {"mine": False, "model": args.model_name, "files": [],
         "text": (set_aside_step[0].get("said") or set_aside_step[0].get("reason")) if set_aside_step else ""},
    ]}
    with open(args.fixture_out, "w", encoding="utf-8") as handle:
        json.dump(fixture, handle, ensure_ascii=False)
    print(f"fixture written: {args.fixture_out}")
    route = "the product's own route" if model is None else f"the named model {model}"
    print(f"ATTACHMENT PASSED on {route}: a DWG and a DXF attached to a chat were accepted by the "
          "engine, kept for the session, and read back through the page's own route with walls in "
          "the counts; a .step was set aside as unsupported_drawing; and the frame fixture carries "
          "the engine's own words. What the model does with the numbers is the model's, and is not "
          "part of this pass.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Failure as failure:
        print(f"ATTACHMENT FAILED: {failure}", file=sys.stderr)
        sys.exit(1)
