"""The chain, end to end: a message in, a drawing read, a model out, the page showing it.

One sentence from Amr is the whole point of this file: open the drawing and tell me what
is in it. So the proof starts where he starts - a chat message - and follows the answer
through the four links that have to hold:

  chat     POST /v1/chat, one message naming the file
  tool     the model chose dwg.inspect and the tool ran
  read     the result came back through the libre route with elements and geometry
  answer   the reply refers to what was read, rather than to nothing
  page     GET /v1/geometry on the same file, through the same route, with walls

A failure names the link that broke and quotes what came back at that link, because the
name of the broken link is the thing that decides what to tell him.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request


class Link(Exception):
    """A link in the chain that did not hold, with what came back at that link."""


def request(session_path, method, route, payload=None, timeout=600):
    with open(session_path, "r", encoding="utf-8") as handle:
        session = json.load(handle)
    base = str(session.get("endpoint") or "").rstrip("/")
    token = str(session.get("token") or "")
    if not base:
        raise Link(f"the engine's session at {session_path} names no endpoint")
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    if data:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + route, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as answer:
            raw = answer.read().decode("utf-8", "replace")
            return answer.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as error:
        raw = error.read().decode("utf-8", "replace")
        try:
            return error.code, json.loads(raw)
        except Exception:
            return error.code, {"message": raw[:400]}
    except Exception as error:
        raise Link(f"{method} {route} did not answer: {type(error).__name__}: {error}")


def walk(node):
    """Every dict in the answer, wherever the engine nested it."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk(value)


def find_tool_call(answer):
    """The dwg.inspect call the model made, with whatever the engine hung off it."""
    for node in walk(answer):
        name = node.get("name") or node.get("tool") or node.get("tool_name")
        if isinstance(name, str) and name.strip() == "dwg.inspect":
            return node
    return None


def find_result(call):
    for key in ("result", "output", "response", "value", "returned"):
        value = call.get(key)
        if isinstance(value, (dict, list)):
            return value
        if isinstance(value, str) and value.strip().startswith("{"):
            try:
                return json.loads(value)
            except Exception:
                pass
    return call


def field(body, *names):
    """The first of these names anywhere in the body, and the keys it did have if none."""
    for node in walk(body):
        for name in names:
            if name in node:
                return node[name]
    seen = sorted({k for node in walk(body) for k in node.keys()})
    return None if not seen else _Missing(seen)


class _Missing:
    def __init__(self, keys):
        self.keys = keys


def answer_text(answer):
    for key in ("answer", "text", "message", "reply", "content"):
        value = answer.get(key) if isinstance(answer, dict) else None
        if isinstance(value, str) and value.strip():
            return value
    for node in walk(answer):
        for key in ("answer", "text", "content"):
            value = node.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return ""


def run(session, drawing):
    name = os.path.basename(drawing)
    print(f"chain: {name}")

    # 1. the message
    status, answer = request(session, "POST", "/v1/chat",
                             {"message": f"open {drawing} and tell me what is in it"})
    if status != 200:
        raise Link(f"chat link: POST /v1/chat answered {status}: {json.dumps(answer)[:400]}")
    print("  chat     ok    the engine answered a message")

    # 2. the tool
    call = find_tool_call(answer)
    if call is None:
        raise Link("tool link: the model did not choose dwg.inspect. The answer carried: "
                   + json.dumps(sorted({k for node in walk(answer) for k in node.keys()}))[:400])
    print("  tool     ok    dwg.inspect was called")

    # 3. the read
    result = find_result(call)
    route = field(result, "route")
    elements = field(result, "elements", "element_count")
    geometry = field(result, "geometry_count", "geometry")
    for label, value in (("route", route), ("elements", elements), ("geometry_count", geometry)):
        if isinstance(value, _Missing):
            raise Link(f"read link: the tool result carries no '{label}'. Its keys are: {value.keys}")
    if str(route).strip().lower() != "libre":
        raise Link(f"read link: dwg.inspect read it through route '{route}', not through libre")
    try:
        elements_n = int(elements)
        geometry_n = int(geometry) if not isinstance(geometry, (list, dict)) else len(geometry)
    except Exception:
        raise Link(f"read link: elements '{elements}' and geometry '{geometry}' are not counts")
    if elements_n <= 0:
        raise Link(f"read link: the tool read {elements_n} elements from {name}")
    if geometry_n <= 0:
        raise Link(f"read link: {elements_n} elements and {geometry_n} geometry - decoded, not drawn")
    print(f"  read     ok    route libre, {elements_n} elements, {geometry_n} geometry")

    # 4. the answer
    text = answer_text(answer)
    if not text:
        raise Link("answer link: the reply carried no text")
    said = text.replace(",", "").replace("٫", "")
    if str(elements_n) not in said and name not in text:
        raise Link(f"answer link: the reply neither names {name} nor the {elements_n} elements it read: "
                   f"{text[:300]}")
    print(f"  answer   ok    {text.strip().splitlines()[0][:160]}")

    # 5. the page route, same file, same route
    status, model = request(session, "GET", "/v1/geometry?path=" + urllib.parse.quote(drawing))
    if status != 200:
        raise Link(f"page link: GET /v1/geometry answered {status}: {json.dumps(model)[:400]}")
    page_route = field(model, "route")
    walls = field(model, "walls")
    if walls is None or isinstance(walls, _Missing):
        counts = model.get("counts") if isinstance(model, dict) else None
        walls = (counts or {}).get("walls")
    if page_route is not None and not isinstance(page_route, _Missing):
        if str(page_route).strip().lower() != "libre":
            raise Link(f"page link: the page route read it through '{page_route}', not through libre")
    if walls is None:
        raise Link(f"page link: the model carries no walls. Keys: {sorted((model or {}).keys())}")
    if int(walls) <= 0:
        raise Link(f"page link: the page route answered with {walls} walls")
    print(f"  page     ok    route libre, {walls} walls")
    return elements_n, geometry_n, int(walls)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--session", default=os.environ.get("PROTO_SESSION", ""))
    parser.add_argument("--drawings", nargs="+", required=True)
    args = parser.parse_args()
    if not args.session or not os.path.exists(args.session):
        print("CHAIN FAILED: chat link: no engine session was given, so no message can be sent", file=sys.stderr)
        return 1
    failures = 0
    for drawing in args.drawings:
        try:
            run(args.session, os.path.abspath(drawing))
        except Link as link:
            print(f"CHAIN FAILED: {link}", file=sys.stderr)
            failures += 1
    if failures:
        return 1
    print(f"CHAIN PASSED: {len(args.drawings)} drawing(s) opened from a message and drawn on the page")
    return 0


if __name__ == "__main__":
    sys.exit(main())
