"""What the model actually reads: the prompt llama-server builds, taken from its own log.

Every other probe in this tree sees two ends - the request body we send and the answer that
comes back - and infers the middle. The middle is the chat template: it decides whether the
system message survives, whether the tool list is rendered at all, and whether the thinking
tags are balanced. A model that answers with a stray close-think tag, or with a word from a
language nobody asked for, is describing a prompt we have never looked at.

So this starts a second llama-server beside the app's, with the same binary, the same weights
and the same template flags the app passes, plus -v, sends it one request, and prints the
region of the server's own log where it writes the formatted prompt. The app's server is not
touched: its flags are the app's flags, and this one differs by verbosity and by a port.

It also asks the two doors that would show the template without a log - /props and
/apply-template - and prints what each answers, so the next person knows which of them exists
on this build rather than reading a 404 as a finding about the template.

And it asks the plain Arabic sentence twice, because "العاصمة của مصر هي القاهرة" carried a
Vietnamese word into an Arabic answer, and one occurrence is not enough to say whether that is
systematic.
"""
import argparse
import json
import re
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from model_choice import SYSTEM  # the same system message the choice proof sends  # noqa: E402

PLAIN = "ما هي عاصمة مصر؟ اكتب سطر واحد."


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def get(url, timeout=20):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as answer:
            return answer.status, answer.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")[:400]
    except Exception as error:
        return 0, f"{type(error).__name__}: {error}"


def post(url, payload, timeout=600):
    request = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as error:
        return {"error": f"HTTP {error.code}: {error.read().decode('utf-8', 'replace')[:400]}"}
    except Exception as error:
        return {"error": f"{type(error).__name__}: {error}"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True, help="the payload's llama-server")
    parser.add_argument("--model", required=True, help="the weights, absolute")
    parser.add_argument("--tools", required=True, help="the tool specs the engine offers")
    parser.add_argument("--drawing", required=True)
    parser.add_argument("--log", default="", help="where to keep the server's own output")
    parser.add_argument("--thinking", choices=("on", "off"), default="off")
    parser.add_argument("--plain-repeats", type=int, default=2)
    parser.add_argument("--matrix", action="store_true",
                        help="the plain question twice with the tools block and twice without it")
    args = parser.parse_args()

    with open(args.tools, "r", encoding="utf-8") as handle:
        tools = json.load(handle)

    port = free_port()
    log_path = args.log or os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "render-server.log")
    argv = [args.binary, "-m", args.model, "-c", "4096", "-a", "127.0.0.1", "--port", str(port),
            "--jinja", "--chat-template-kwargs",
            json.dumps({"enable_thinking": args.thinking == "on"}), "-v"]
    print("render: the flags this server is started with, which are the app's plus -v:")
    print("    " + " ".join(argv[2:]))
    handle = open(log_path, "w", encoding="utf-8", errors="replace")
    process = subprocess.Popen(argv, stdout=handle, stderr=subprocess.STDOUT, text=True)
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.time() + 240
        up = False
        while time.time() < deadline:
            if process.poll() is not None:
                break
            status, _ = get(base + "/health", timeout=3)
            if status == 200:
                up = True
                break
            time.sleep(0.5)
        if not up:
            print("render: the server never answered /health; its log so far:")
            handle.flush()
            for line in open(log_path, encoding="utf-8", errors="replace").read().splitlines()[-40:]:
                print("    " + line)
            return 1

        for door in ("/props", "/apply-template"):
            if door == "/props":
                status, body = get(base + door)
            else:
                status, body = 0, ""
                answer = post(base + door, {"messages": [{"role": "user", "content": "x"}],
                                            "tools": tools}, timeout=30)
                status, body = (200, json.dumps(answer, ensure_ascii=False)) if "error" not in answer else (0, answer["error"])
            print(f"render: {door} answered {status}: {str(body)[:200]!r}")

        if args.matrix:
            # Two arms, one difference: the tools block. Same model, same weights, same system
            # message, same question, same sampling. If the foreign word appears only with the
            # tools block, the block is what breaks the answer; if it appears in both, the
            # tokenizer is doing it and the tools block is innocent.
            for label, with_tools in (("plain with tools", True), ("plain without tools", False)):
                for repeat in range(args.plain_repeats):
                    payload = {"model": "render",
                               "messages": [{"role": "system", "content": SYSTEM},
                                            {"role": "user", "content": PLAIN}],
                               "temperature": 0, "max_tokens": 64,
                               "chat_template_kwargs": {"enable_thinking": args.thinking == "on"}}
                    if with_tools:
                        payload["tools"] = tools
                        payload["tool_choice"] = "auto"
                    again = post(base + "/v1/chat/completions", payload)
                    said = ((again.get("choices") or [{}])[0] or {}).get("message") or {}
                    print(f"render: {label}, run {repeat + 1}: {json.dumps(said, ensure_ascii=False)[:300]}")
        else:
            prompt = f"افتح الملف {args.drawing} وقولي فيه إيه."
            body = {"model": "render", "messages": [{"role": "system", "content": SYSTEM},
                                                    {"role": "user", "content": prompt}],
                    "tools": tools, "tool_choice": "auto", "temperature": 0, "max_tokens": 256,
                    "chat_template_kwargs": {"enable_thinking": args.thinking == "on"}}
            answer = post(base + "/v1/chat/completions", body)
            message = ((answer.get("choices") or [{}])[0] or {}).get("message") or {}
            print("render: the drawing case answered:")
            print("    " + json.dumps(message, ensure_ascii=False)[:600])

            for i in range(args.plain_repeats):
                again = post(base + "/v1/chat/completions",
                             {"model": "render", "messages": [{"role": "system", "content": SYSTEM},
                                                              {"role": "user", "content": PLAIN}],
                              "temperature": 0, "max_tokens": 64,
                              "chat_template_kwargs": {"enable_thinking": args.thinking == "on"}})
                said = ((again.get("choices") or [{}])[0] or {}).get("message") or {}
                print(f"render: plain case {i + 1} answered: {json.dumps(said, ensure_ascii=False)[:300]}")
    finally:
        try:
            process.terminate()
            process.wait(timeout=30)
        except Exception:
            pass
        handle.close()

    # Every prompt the server built, decoded from its own log record. One per request: the
    # record carries "prompt" as the exact string it handed the model, which is the only place
    # the template's work is visible.
    raw = open(log_path, encoding="utf-8", errors="replace").read()
    prompts = []
    for match in re.finditer(r'"prompt":"', raw):
        start = match.end() - 1
        end = raw.find('","generated"', start)
        if end < 0:
            continue
        try:
            prompts.append(json.loads(raw[start:end + 1]))
        except Exception:
            continue
    for number, text in enumerate(prompts, 1):
        print(f"render: the prompt the server built for request {number} ({len(text)} characters), verbatim:")
        for line in text.splitlines():
            print("    " + line)
        print("render: --- end of prompt ---")
    if prompts:
        return 0

    # Nothing decoded: fall back to the region around the formatted prompt in the log.
    lines = raw.splitlines()
    marks = [i for i, line in enumerate(lines) if "<|im_start|>" in line or "chat template" in line.lower()]
    if marks:
        start = max(0, marks[0] - 5)
        end = min(len(lines), marks[-1] + 10)
        print(f"render: the server's own log, lines {start + 1}-{end} of {len(lines)} - "
              f"the formatted prompt and the template it applied:")
        for line in lines[start:end]:
            print("    " + line)
    else:
        print(f"render: the server's log carries no formatted prompt ({len(lines)} lines); "
              f"its last 40 lines:")
        for line in lines[-40:]:
            print("    " + line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
