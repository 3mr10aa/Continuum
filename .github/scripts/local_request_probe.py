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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True, help="the model server's /v1 address")
    ap.add_argument("--model", required=True)
    ap.add_argument("--payload", default="", help="the payload's python folder, put first on sys.path")
    ap.add_argument("--no-tools", action="store_true", help="send it without the tool list")
    ap.add_argument("--timeout", type=float, default=120.0)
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

    import httpx
    try:
        with httpx.Client(timeout=httpx.Timeout(args.timeout)) as client:
            with client.stream("POST", url, json=payload) as response:
                status = response.status_code
                body = (response.read() or b"")[:2000].decode("utf-8", "replace")
    except Exception as error:  # noqa: BLE001 - the reason is the answer
        print(f"probe: the server did not answer: {type(error).__name__}: {error}")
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
