"""The chain, end to end: a message in, a drawing read, a model out, the page showing it.

One sentence from Amr is the whole point of this file: open the drawing and tell me what
is in it. So the proof starts where he starts - a chat message - and follows the answer
through the links that have to hold:

  chat     POST /v1/chat, one message naming the file, and the engine answers it
  tool     the model chose dwg.inspect, and the tool ran without an error
  read     the result came back through the libre route, with elements and geometry
  answer   the reply refers to what was read, rather than to nothing
  page     GET /v1/geometry on the same file, through the same route, with walls

A failure names the link that broke and quotes what came back at that link, because the
name of the broken link is the thing that decides what to tell him. Two shapes here are
the engine's, not mine, and getting them wrong is how a probe lies about a build:

  * /v1/chat answers a stream of `data: {"event": ...}` lines, not one JSON body. `done`
    carries the reply; `log` with event=tool_call carries each tool the turn ran.
  * dwg.inspect answers the MCP envelope - {"content":[{"type":"text","text":"{...}"}]} -
    and a refusal is a `status` with a `code`, with isError left false. So the verdict is
    read off `status` and `code`, never off isError.

The model is a loopback stub (stub_model.py) unless --model-base names another one: CI has
no provider key, and the engine sends no stored key to a loopback host, which is the
offline route. The stub decides nothing; it asks for the tool and then says what came back.
"""
import argparse
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

# The gate's rule, imported rather than copied: two copies of "what this file must show" is two
# answers the day one of them is edited. `--manifest` replaces the path; MANIFEST[0] is a list so
# a function can read it without declaring the module global everywhere.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from drawing_gate import Failure, expectation  # noqa: E402

MANIFEST = [os.path.join("ci", "drawings", "manifest.json")]

# A read that succeeded: the chosen route answered, or a fallback route did, or the drawing's
# content is all inside block definitions - counted and not placed. blocks_only is a read, not
# an empty file and not a no_geometry failure, so it is accepted here and asserted separately.
OK_STATUSES = ("ok", "ok-switched", "ok-fallback", "blocks_only")


class Link(Exception):
    """A link in the chain that did not hold, with what came back at that link."""


def session_of(session_path):
    with open(session_path, "r", encoding="utf-8") as handle:
        session = json.load(handle)
    base = str(session.get("endpoint") or "").rstrip("/")
    token = str(session.get("token") or "")
    if not base:
        raise Link(f"the engine's session at {session_path} names no endpoint")
    return base, token


def get(session_path, route, timeout=600):
    base, token = session_of(session_path)
    request = urllib.request.Request(base + route, headers={"Authorization": "Bearer " + token,
                                                            "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            raw = answer.read().decode("utf-8", "replace")
            return answer.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as error:
        raw = error.read().decode("utf-8", "replace")
        try:
            return error.code, json.loads(raw)
        except Exception:
            return error.code, {"message": raw[:400]}
    except Exception as error:
        raise Link(f"GET {route} did not answer: {type(error).__name__}: {error}")


def post_stream(session_path, route, payload, timeout=900):
    """POST a body and read the engine's event stream back. Returns (status, events, raw)."""
    base, token = session_of(session_path)
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(base + route, data=data, method="POST",
                                     headers={"Authorization": "Bearer " + token,
                                              "Content-Type": "application/json",
                                              "Accept": "text/event-stream"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            status = answer.status
            raw = answer.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        raw = error.read().decode("utf-8", "replace")
        try:
            return error.code, [], json.loads(raw)
        except Exception:
            return error.code, [], {"message": raw[:600]}
    except Exception as error:
        raise Link(f"POST {route} did not answer: {type(error).__name__}: {error}")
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
        except Exception:
            continue
    return status, events, raw


def tool_calls(events):
    """Every tool the turn ran, as the engine logged it: name, ok, and the result it truncated.

    The engine builds each streamed payload as {"event": <name>} and then merges the fields
    into it, so a log line written as emit("log", {"event": "tool_call", ...}) reaches the
    wire as event == "tool_call", not "log". Reading for "log" is why a turn that ran the tool
    was reported as a model that chose nothing.
    """
    return [event for event in events
            if str(event.get("event")) == "tool_call" and str(event.get("tool") or "").strip()]


def reply_text(events):
    """The reply as `done` carries it; a `delta` fallback if the stream ended without one."""
    for event in reversed(events):
        if event.get("event") == "done":
            return str(event.get("text") or "")
    pieces = [str(e.get("text") or "") for e in events if e.get("event") == "delta"]
    return "".join(pieces)


def token_counts(events):
    """The token counts the stream carries, with the event that carried them.

    A prompt size is a number a person can check, so it belongs in the log rather than in a
    sentence about the log. Only keys named exactly are read, and the event that carried each
    one is kept: a count lifted out of a tool result would be a different number wearing the
    same name, and the event name is how a reader tells them apart.
    """
    wanted = ("prompt_tokens", "completion_tokens", "total_tokens")
    found = {}

    def walk(node, event_name):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in wanted and isinstance(value, (int, float)) and key not in found:
                    found[key] = (int(value), event_name)
                elif isinstance(value, (dict, list)):
                    walk(value, event_name)
        elif isinstance(node, list):
            for item in node:
                walk(item, event_name)

    for event in events:
        walk(event, str(event.get("event")))
    return found


CHAIN_STEPS = ("notice", "status", "model_attempt", "model_fallback",
               "model_rollover_skipped", "model_rollover_local_fallback", "model_rollover_capped",
               "model_call_failed", "context_budget", "prompt_shortened", "tools_dropped",
               "context_over")


def chain_steps(events):
    """Which row was tried, which was skipped, and why - the chain's own account of the turn."""
    out = []
    for event in events:
        name = str(event.get("event") or "")
        if name in CHAIN_STEPS or event.get("fell_back_from") or event.get("trying"):
            out.append(event)
    return out


def stub_said(asked):
    """What the stub model chose, and the message it read that path from.

    A reply about the wrong file has two possible authors - the engine put another file in front
    of the model, or the model picked another file out of what it was shown - and this line says
    which, from the stub's own record rather than from a reading of the reply.
    """
    path = os.environ.get("STUB_RECORD", "")
    if not path or not os.path.exists(path):
        return " (the stub kept no record of what it was shown)"
    rows = []
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
    except Exception as error:  # noqa: BLE001 - the reason is the answer
        return f" (the stub's record could not be read: {type(error).__name__}: {error})"
    chosen = [row for row in rows if row.get("path")]
    if not chosen:
        return " (the stub was shown no path at all)"
    last = chosen[-1]
    return (f" | the stub chose {last.get('path')!r} from the {last.get('role') or 'unknown'} message "
            f"and was asked about {asked!r}")


def refusal(events):
    for event in events:
        if event.get("event") == "error":
            return event
    return None


def field(text, name):
    """One field out of a JSON string that may have been cut in half by the engine's log line.

    Two shapes have to be undone first. The engine keeps the first 300 characters of a tool
    result, so a `json.loads` on it is a parse error on a perfectly good read. And the facts
    sit inside a JSON *string* inside the envelope, so they arrive escaped: \"status\": rather
    than "status":. Unescaping first makes one plain pattern read both, and reading the prefix
    with a pattern works whether or not the string was cut.
    """
    if not isinstance(text, str) or not text:
        return None
    flat = text.replace('\\"', '"').replace('\\\\', '\\')
    pattern = r'"' + re.escape(name) + r'"\s*:\s*("(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?|true|false|null)'
    found = re.search(pattern, flat)
    if not found:
        return None
    value = found.group(1)
    if value.startswith('"'):
        try:
            return json.loads(value)
        except Exception:
            return value.strip('"')
    if value in ("true", "false"):
        return value == "true"
    if value == "null":
        return None
    try:
        return int(value)
    except Exception:
        try:
            return float(value)
        except Exception:
            return value


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def start_stub():
    """A loopback model, so the message has something to answer it. Returns (process, base_url).

    The stub records every request to `STUB_RECORD`, so a reply that names the wrong file can be
    explained from the message the model was shown instead of guessed at afterwards.
    """
    stub = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stub_model.py")
    os.environ.setdefault("STUB_RECORD", os.path.join(tempfile.gettempdir(), "stub-model-record.jsonl"))
    port = free_port()
    process = subprocess.Popen([sys.executable, "-u", stub, "--port", str(port)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
    base = f"http://127.0.0.1:{port}/v1"
    for _ in range(60):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return process, base
        except OSError:
            if process.poll() is not None:
                raise Link("chat link: the stub model exited before it listened")
            time.sleep(0.1)
    raise Link(f"chat link: the stub model never listened on 127.0.0.1:{port}")


def expectation_for(drawing):
    """What the drawing's own manifest entry says it contains, and the rule that follows.

    The rule lives in one place - `drawing_gate.expectation` - so the gate and this chain cannot
    drift apart. A file the manifest does not name keeps the old requirement, and says so out
    loud: a drawing with walls in it still has to draw them.
    """
    name = os.path.basename(drawing)
    path = MANIFEST[0]
    try:
        with open(path, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
    except Exception as error:  # noqa: BLE001 - the reason is the answer
        return (f"no manifest at {path} ({type(error).__name__}: {error}), so the old rule applies",
                {"walls": "above_zero"})
    for case in manifest.get("cases") or []:
        if os.path.basename(str(case.get("file") or case.get("path") or "")) == name:
            try:
                return expectation(case)
            except Failure as failure:
                return str(failure), {"walls": "above_zero"}
    return (f"{name} is not in {path}, so the old rule applies", {"walls": "above_zero"})


def run(session, drawing, model_base, model_name):
    name = os.path.basename(drawing)
    print(f"chain: {name}")

    # 1. the message. The body is the shape the engine reads: the message, the session it
    # belongs to, and the model that answers it. keyless is set because a loopback model has
    # no key, and a key must never travel to a host the provider record does not name.
    payload = {
        "message": f"open {drawing} and tell me what is in it",
        "session_id": "ci-chain-" + re.sub(r"[^a-z0-9]+", "-", name.lower()),
        "model": {"provider": "openai", "model": model_name, "base_url": model_base, "keyless": True},
        "messages": [],
        "attachments": [],
    }
    status, events, raw = post_stream(session, "/v1/chat", payload)
    if status != 200:
        raise Link(f"chat link: POST /v1/chat answered {status}: {json.dumps(raw)[:500]}")
    if not events:
        raise Link(f"chat link: POST /v1/chat answered {status} with no events at all: {raw[:400]!r}")
    # Every row the chain tried and why each one stopped, before any assertion can throw: a turn
    # that ended in `keyless_none` said nothing about which provider was skipped, which was tried
    # and what each one answered, so the one fact worth having was the one the proof dropped.
    for event in chain_steps(events):
        print(f"  chain    {json.dumps(event, ensure_ascii=False)[:600]}")
    broken = refusal(events)
    if broken is not None:
        steps = chain_steps(events)
        said = ("; the chain's own steps: " + " | ".join(json.dumps(step, ensure_ascii=False)[:200]
                                                        for step in steps)) if steps else \
               " and the stream carried no step of the chain at all, so no row said why"
        raise Link(f"chat link: the engine answered the message with an error event: "
                   f"{json.dumps(broken)[:400]}{said}")
    if not any(e.get("event") == "done" for e in events):
        raise Link("chat link: the stream ended without a done event, so no reply was produced. "
                   f"Events seen: {sorted({str(e.get('event')) for e in events})}")
    print(f"  chat     ok    the engine answered a message ({len(events)} events)")

    # 2. the tool the model chose
    calls = tool_calls(events)
    # The numbers first, before any assertion can throw: one arm of an A/B is a set of counts,
    # and a step that dies before printing them costs a whole run to learn nothing.
    text = reply_text(events)
    cut_short = [e for e in events if str(e.get("event")) == "reply_cut_short"]
    counts = token_counts(events)
    if "prompt_tokens" in counts:
        prompt = f"{counts['prompt_tokens'][0]} (event {counts['prompt_tokens'][1]})"
    else:
        prompt = "absent (the stream carried no usage block)"
    print(f"  measure  tool_calls={len(calls)} "
          f"tools={[str(c.get('tool') or '') for c in calls]} "
          f"content_chars={len(text)} "
          f"prompt_tokens={prompt} "
          f"reply_cut_short={'yes' if cut_short else 'no'} "
          f"events={sorted({str(e.get('event')) for e in events})}")
    # The raw row, and the fields a reader would otherwise have to trust a derivation for: the
    # usage block the provider sent, and where the reply stopped. A line that only says
    # "prompt_tokens=2171 (event model_call)" asks the reader to believe the code that produced
    # it; the row itself does not.
    model_calls = [e for e in events if str(e.get("event")) == "model_call"]
    if not model_calls:
        print("  model_call  none in this stream")
    for event in model_calls:
        print(f"  model_call  {json.dumps(event, ensure_ascii=False)[:1200]}")
        usage = event.get("usage") if isinstance(event.get("usage"), dict) else {}
        finish = event.get("finish_reason")
        if finish is None and isinstance(event.get("choice"), dict):
            finish = event["choice"].get("finish_reason")
        print(f"  model_call  finish_reason={finish if finish is not None else 'absent'} "
              f"usage.prompt_tokens={usage.get('prompt_tokens', 'absent')} "
              f"usage.completion_tokens={usage.get('completion_tokens', 'absent')} "
              f"usage.total_tokens={usage.get('total_tokens', 'absent')}")
    print(f"  content  {text.strip()[:200]!r}")
    # Each call, and what the tool answered - because "the model chose nothing" and "the model
    # chose the tool and the tool refused" are two different findings that both end in no
    # tool_call reaching the page. The refusal's own code and message are the reason.
    for call in calls:
        result_text = str(call.get("result") or "")
        print(f"  toolcall  tool={call.get('tool')} ok={call.get('ok')} "
              f"status={field(result_text, 'status')} code={field(result_text, 'code')} "
              f"result_chars={len(result_text)}")
        print(f"  toolresult  {result_text[:300]!r}")
    if not calls:
        # A tool the intent layer ran leaves no tool_call: the engine answers the sentence itself
        # and says which tool it ran in the `done` event. That is the product working - the
        # choice was taken away from a model that gets it right five times in six - so it counts
        # as the tool having been chosen, and the line says which layer chose it.
        # The done event names the layer that read: route=intent, the tool it ran, and the
        # tool's own result. A done that carries the tool but no route is a build from before
        # the stream said which layer acted, and it is not evidence of the intent path.
        by_intent = [e for e in events
                     if str(e.get("event")) == "done" and str(e.get("tool") or "") == "dwg.inspect"
                     and str(e.get("route") or "") == "intent"]
        if by_intent:
            print(f"  tool     ok    dwg.inspect ran from the intent layer "
                  f"(route={by_intent[-1].get('route')!r}, intent={by_intent[-1].get('intent')!r}), "
                  f"not from the model's own choice")
            # The engine carries the reader's own result in the same event, so the numbers below
            # come from what the tool returned and not from a sentence about it.
            carried = by_intent[-1].get("result") or {}
            inner = carried.get("content") if isinstance(carried, dict) else None
            calls = [{"tool": "dwg.inspect",
                      "ok": bool(carried.get("ok", True)) if isinstance(carried, dict) else True,
                      "result": inner if isinstance(inner, str) else json.dumps(carried),
                      "by": "intent"}]
        else:
            done_seen = [e for e in events if str(e.get("event")) == "done"]
            raise Link("tool link: the model chose no tool at all and the intent layer did not "
                       "report a read. Events seen: "
                       f"{sorted({str(e.get('event')) for e in events})}. The done event carried: "
                       f"{ {k: done_seen[-1].get(k) for k in ('route', 'intent', 'tool')} if done_seen else 'no done' }")
    named = [c for c in calls if str(c.get("tool") or "") == "dwg.inspect"]
    if not named:
        raise Link(f"tool link: the model called {[c.get('tool') for c in calls]}, not dwg.inspect")
    call = named[0]
    if call.get("ok") is False:
        raise Link(f"tool link: dwg.inspect ran and failed: {str(call.get('result'))[:400]}")
    print("  tool     ok    dwg.inspect was chosen and ran")

    # 3. the read, out of the envelope. The engine keeps 300 characters of the result, so the
    # fields are read from the prefix; a field the prefix does not reach is reported as such
    # rather than treated as absent from the result.
    result = str(call.get("result") or "")
    cut = len(result) >= 300
    read_status = field(result, "status")
    read_code = field(result, "code")
    route = field(result, "route")
    elements = field(result, "elements")
    geometry = field(result, "geometry_count")
    from_reply = False
    if read_status is None or route is None or elements is None or geometry is None:
        # The prefix did not reach the numbers. The reply is the model's own reading of the
        # envelope it was handed, so the numbers are taken from there and said to be from there.
        from_reply = True
        for label, pattern in (("route", r"through\s+([A-Za-z]+)"), ("elements", r"(\d+)\s+elements"),
                               ("geometry", r"(\d+)\s+geometry")):
            found = re.search(pattern, text)
            value = found.group(1) if found else None
            if label == "route":
                route = route if route is not None else value
            elif label == "elements":
                elements = elements if elements is not None else (int(value) if value else None)
            else:
                geometry = geometry if geometry is not None else (int(value) if value else None)
        read_status = read_status if read_status is not None else field(text, "status")
        if re.search(r"not read|refus", text, re.I):
            read_status = "refused"
    if read_status is None:
        raise Link("read link: neither the tool result nor the reply carries a status. "
                   f"Result prefix: {result[:300]!r}; reply: {text[:200]!r}")
    if str(read_status) == "refused":
        raise Link(f"read link: dwg.inspect refused the file - code '{read_code}', "
                   f"and the reply says {text[:200]!r}")
    if str(read_status) not in OK_STATUSES:
        raise Link(f"read link: dwg.inspect answered status '{read_status}', which is not a read")
    if route is None or str(route).lower() != "libre":
        raise Link(f"read link: dwg.inspect read it through route '{route}', not through libre")
    try:
        elements_n = int(elements)
        geometry_n = int(geometry)
    except Exception:
        raise Link(f"read link: elements '{elements}' and geometry '{geometry}' are not counts")
    if elements_n <= 0:
        raise Link(f"read link: the tool read {elements_n} elements from {name}")
    blocks_only = str(read_status) == "blocks_only"
    if blocks_only:
        # Asserted on its own terms: the file has content and none of it is placed, which is a
        # different sentence from an empty file. The count is the proof it was read.
        print(f"  read     ok    blocks_only: {elements_n} entities inside block definitions, "
              f"none placed (route libre)")
    else:
        if geometry_n <= 0:
            raise Link(f"read link: {elements_n} elements and {geometry_n} geometry - decoded, not drawn")
        source = "the reply, because the engine's log keeps 300 characters" if from_reply else "the tool result"
        print(f"  read     ok    status {read_status}, route libre, {elements_n} elements, "
              f"{geometry_n} geometry (numbers from {source}{'; prefix cut' if cut else ''})")

    # 4. the answer refers to what was read
    if not text.strip():
        raise Link("answer link: the reply carried no text")
    said = text.replace(",", "")
    if str(elements_n) not in said and name not in text:
        raise Link(f"answer link: asked about {name}, and the reply neither names it nor the "
                   f"{elements_n} elements it read: {text[:300]}{stub_said(name)}")
    print(f"  answer   ok    {text.strip().splitlines()[0][:160]}")

    # 5. the page route on the same file, through the same reader
    status, model = get(session, "/v1/geometry?path=" + urllib.parse.quote(drawing))
    if status != 200:
        raise Link(f"page link: GET /v1/geometry answered {status}: {json.dumps(model)[:400]}")
    page_route = model.get("route") if isinstance(model, dict) else None
    counts = (model.get("counts") if isinstance(model, dict) else None) or {}
    walls = counts.get("walls")
    if walls is None and isinstance(model, dict):
        walls = model.get("walls")
    if page_route is not None and str(page_route).lower() != "libre":
        raise Link(f"page link: the page route read it through '{page_route}', not through libre")
    if walls is None:
        raise Link(f"page link: the model carries no walls. Keys: "
                   f"{sorted((model or {}).keys()) if isinstance(model, dict) else type(model).__name__}")
    # The same rule the drawing gate applies, from the same place: the file's own manifest entry
    # says what it contains, and a table on a sheet has no walls to find. Asking it for walls got
    # 24 of them on 22 December - invented out of the table's 24 solids - and a chain that calls
    # that a pass is a chain that rewards the invention.
    expect_name, expect = expectation_for(drawing)
    primitives = int(counts.get("primitives") or 0)
    if str(expect.get("walls")) == "zero":
        if int(walls) > 0:
            raise Link(f"page link: the reader invented a wall from a table - the manifest declares "
                       f"this file has no walls and the page route answered {walls} (primitives "
                       f"{primitives})")
        if primitives <= 0:
            raise Link(f"page link: read nothing - 0 walls as the manifest declares, and 0 "
                       f"primitives decoded, so the file was not read at all")
        print(f"  page     ok    route {page_route}, 0 walls as the manifest declares ({expect_name}), "
              f"{primitives} primitives decoded")
        return elements_n, geometry_n, 0
    if int(walls) <= 0 and not blocks_only:
        raise Link(f"page link: the page route answered with {walls} walls ({expect_name})")
    if int(walls) <= 0 and blocks_only:
        # The tool route said the content sits inside block definitions, so nothing is placed
        # for the page to draw. The page is still asserted: it answered a model, on this file,
        # through the same reader - and it is said out loud that the zero is the file's shape.
        print(f"  page     ok    route {page_route}, 0 walls - the file's content is inside blocks, "
              f"so nothing is placed to draw")
    else:
        print(f"  page     ok    route {page_route}, {walls} walls ({expect_name})")
    return elements_n, geometry_n, int(walls)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--session", default=os.environ.get("PROTO_SESSION", ""))
    parser.add_argument("--drawings", nargs="+", required=True)
    parser.add_argument("--model-base", default=os.environ.get("CONTINUUM_LOCAL_MODEL_URL", ""))
    parser.add_argument("--model-name", default="ci-stub")
    parser.add_argument("--stub", action="store_true", help="start a loopback stub model for this run")
    parser.add_argument("--require-model", action="store_true",
                        help="refuse to fall back to the loopback stub: a caller that meant to test "
                             "a real model gets a refusal instead of a green chain on a stub")
    parser.add_argument("--manifest", default=MANIFEST[0],
                        help="the drawing manifest whose per-case why says what each file contains")
    args = parser.parse_args()
    MANIFEST[0] = args.manifest
    if not args.session or not os.path.exists(args.session):
        print("CHAIN FAILED: chat link: no engine session was given, so no message can be sent",
              file=sys.stderr)
        return 1
    stub = None
    model_base = args.model_base
    if args.require_model and not model_base:
        print("CHAIN FAILED: --require-model was given and no --model-base was, so this run would "
              "have proved the chain with the loopback stub instead of a model. Nothing is claimed.",
              file=sys.stderr)
        return 1
    if args.stub or not model_base:
        try:
            stub, model_base = start_stub()
        except Link as link:
            print(f"CHAIN FAILED: {link}", file=sys.stderr)
            return 1
        print(f"chain: model base_url {model_base}")
    failures = 0
    for drawing in args.drawings:
        try:
            run(args.session, os.path.abspath(drawing), model_base, args.model_name)
        except Link as link:
            print(f"CHAIN FAILED: {link}", file=sys.stderr)
            failures += 1
    if stub is not None:
        stub.terminate()
    if failures:
        return 1
    print(f"CHAIN PASSED: {len(args.drawings)} drawing(s) opened from a message, read through the "
          "libre route with geometry, and drawn on the page")
    return 0


if __name__ == "__main__":
    sys.exit(main())
