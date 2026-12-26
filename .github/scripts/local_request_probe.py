"""Send the local model the exact request the engine sends, and print what comes back.

A 400 from the local server ended a whole turn as `keyless_none`, and the body that would have
named the cause was never read. Reading it after the fact needs a Windows runner and twenty
minutes; this asks the same question on any machine in seconds.

The request is not a copy of the engine's shape written out again: it is built by
`model_call`'s own sampling, so a field added there is a field this probe sends. That is the only
way the probe can answer "is this the request the engine sends" instead of "is this a request
that works".

    python .github/scripts/local_request_probe.py --base-url http://127.0.0.1:8080/v1 \
        --model qwen3-0.6b-q4_k_m [--payload package/py] [--no-tools]

Exits 0 when the server answered below 400, and 1 when it refused - printing the status, the
body, and what was asked (how many tools, their size, the payload's size).
"""
from __future__ import annotations

import argparse
import json
import sys


TOOLS = [
    {"type": "function", "function": {
        "name": "dwg.inspect",
        "description": "Read a drawing file and report what it contains.",
        "parameters": {"type": "object", "properties": {
            "dwg_path": {"type": "string", "description": "the drawing to read"}},
            "required": ["dwg_path"]}}},
    {"type": "function", "function": {
        "name": "run.status",
        "description": "Report what the engine is doing.",
        "parameters": {"type": "object", "properties": {}}}},
]

MESSAGES = [
    {"role": "system", "content": "أنت مساعد هندسي. بتقرا الرسومات وبتقول فيها إيه."},
    {"role": "user", "content": "افتح الملف example_r14.dwg وقولي فيه إيه."},
]


MINIMAL_TOOLS = [
    {"type": "function", "function": {"name": "dwg_inspect",
                                      "parameters": {"type": "object", "properties": {}}}},
]


def props(base_url, timeout=15.0):
    """What the server says its own context is, in its own numbers.

    `n_ctx` is the context it was started with, `n_ctx_train` the model's own maximum, and
    `total_slots` how many requests share it. Reading the number beats inferring it from a
    request that happened to be refused: a refusal says "too long", and this says how long is
    allowed.
    """
    import httpx
    url = base_url.rstrip("/").rstrip("/v1") + "/props"
    try:
        with httpx.Client(timeout=httpx.Timeout(timeout)) as client:
            answer = client.get(url)
        data = answer.json() if answer.status_code < 400 else {}
    except Exception as error:  # noqa: BLE001 - the reason is the answer
        print(f"props: {url} did not answer: {type(error).__name__}: {error}")
        return {}
    keep = {key: data.get(key) for key in ("n_ctx", "n_ctx_train", "total_slots", "model_path")
            if key in data}
    default = data.get("default_generation_settings") or {}
    if isinstance(default, dict) and "n_ctx" in default and "n_ctx" not in keep:
        keep["n_ctx"] = default["n_ctx"]
    print(f"props: {url} -> {json.dumps(keep, ensure_ascii=False)}")
    # The other half of the question: a context the machine could not afford is a smaller one.
    # n_ctx beside the memory the runner has is two numbers a reader can act on; n_ctx alone is
    # a number that says nothing about why it is that size.
    memory = {}
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as handle:
            for line in handle:
                name, _, rest = line.partition(":")
                if name in ("MemTotal", "MemAvailable"):
                    memory[name] = int(rest.strip().split()[0]) // 1024
    except Exception:  # noqa: BLE001 - a machine that cannot say is not a reason to fail
        memory = {}
    if memory:
        print(f"props: ram_total_mib={memory.get('MemTotal')} ram_available_mib={memory.get('MemAvailable')}")
    return keep


def ask(url, payload, timeout):
    """One request, and what came back. Returns (status, body)."""
    import httpx
    try:
        with httpx.Client(timeout=httpx.Timeout(timeout)) as client:
            with client.stream("POST", url, json=payload) as response:
                return response.status_code, (response.read() or b"")[:2000].decode("utf-8", "replace")
    except Exception as error:  # noqa: BLE001 - the reason is the answer
        return None, f"{type(error).__name__}: {error}"


def variants(model, sampling):
    """The same request with one thing changed at a time, so the refusal names its cause.

    A refusal that survives every variant is not about the schema: it is the server refusing
    tools at all for this model. A refusal that disappears when a keyword goes is the keyword.
    """
    base = {"model": model, "messages": MESSAGES, "stream": True, **sampling}
    out = []
    out.append(("tools, tool_choice auto", dict(base, tools=TOOLS, tool_choice="auto")))
    out.append(("tools, tool_choice required", dict(base, tools=TOOLS, tool_choice="required")))
    out.append(("tools, tool_choice none", dict(base, tools=TOOLS, tool_choice="none")))
    out.append(("minimal tools (name and empty parameters), tool_choice auto",
                dict(base, tools=MINIMAL_TOOLS, tool_choice="auto")))
    out.append(("no tools", dict(base)))
    # The server runs with -c 2048, and the engine's own turns carry a system prompt, the tool
    # list and the drawing question. A request that fits in a short probe and overflows in a real
    # turn is refused with the same 400 as a bad schema, so length is asked about directly: the
    # same tools, the same everything, and a message long enough to fill the context.
    long_messages = [MESSAGES[0], {"role": "user",
                                   "content": MESSAGES[1]["content"] + "\n" + ("تفاصيل إضافية عن الرسمة. " * 400)}]
    out.append((f"tools, auto, a long message ({len(long_messages[1]['content'])} chars)",
                dict(base, messages=long_messages, tools=TOOLS, tool_choice="auto")))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True, help="the model server's /v1 address")
    ap.add_argument("--model", required=True)
    ap.add_argument("--payload", default="", help="the payload's python folder, put first on sys.path")
    ap.add_argument("--no-tools", action="store_true", help="send it without the tool list")
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--props", action="store_true", help="print the server's own context numbers")
    ap.add_argument("--variants", action="store_true",
                    help="ask the same request with one thing changed at a time: tool_choice, a "
                         "minimal tool schema, and no tools at all")
    args = ap.parse_args()

    if args.payload:
        sys.path.insert(0, args.payload)
    tools = [] if args.no_tools else TOOLS
    try:
        # The engine's own request, field for field, from the code that builds it.
        from continuum_mcp.security.model_call import sampling_for
        sampling = sampling_for(MESSAGES, tools, 2048)
        payload = {"model": args.model, "messages": MESSAGES, "stream": True, **sampling}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        built_by = "continuum_mcp.security.model_call.sampling_for"
    except Exception as error:  # noqa: BLE001 - the probe still asks the question
        payload = {"model": args.model, "messages": MESSAGES, "stream": True}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        built_by = f"this file's own defaults, because the engine's sampler could not be imported ({type(error).__name__}: {error})"

    url = args.base_url.rstrip("/") + "/chat/completions"
    print(f"probe: POST {url}")
    print(f"probe: request built by {built_by}")
    print(f"probe: model={args.model} tools={len(tools)} "
          f"tools_chars={len(json.dumps(tools))} payload_chars={len(json.dumps(payload))} "
          f"stream={payload.get('stream')} tool_choice={payload.get('tool_choice')}")

    if args.props:
        props(args.base_url)
        return 0

    if args.variants:
        # One table, so the cause is the column that differs. Printed in full: the body of each
        # refusal is the server's own words about what it would not accept.
        worst = 0
        for label, body_in in variants(args.model, sampling):
            status, body = ask(url, body_in, args.timeout)
            worst = max(worst, 1 if (status is None or status >= 400) else 0)
            print(f"variant: {label}: status {status}, payload_chars {len(json.dumps(body_in))}")
            print(f"  body: {body[:600]!r}")
        if worst:
            print("PROBE FAILED: at least one variant was refused - the rows above say which "
                  "one, and the column that changes between them is the cause.")
            return 1
        print("PROBE PASSED: every variant was accepted.")
        return 0

    status, body = ask(url, payload, args.timeout)
    if status is None:
        print(f"probe: the server did not answer: {body}")
        return 1

    print(f"probe: status {status}")
    print(f"probe: body {body[:1200]!r}")
    if status >= 400:
        print("PROBE FAILED: the local server refused the engine's request. The status and the "
              "body above are its own words; the counts say what was asked.")
        return 1
    print("PROBE PASSED: the local server accepted the engine's request shape.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
