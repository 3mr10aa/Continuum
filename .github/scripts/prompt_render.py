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


def peak_rss_mib(pid):
    """The high-water mark of this child's working set, in MiB, or None if it cannot be read.

    The ceiling a model has to fit is about memory, not about bytes on disk, so the number that
    decides it is read from the process that answered rather than inferred from a file size.
    Windows: PeakWorkingSetSize from GetProcessMemoryInfo. Linux: VmHWM from /proc.
    """
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD),
                            ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t),
                            ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t),
                            ("PeakPagefileUsage", ctypes.c_size_t)]

            counters = Counters()
            counters.cb = ctypes.sizeof(Counters)
            kernel32 = ctypes.windll.kernel32
            psapi = ctypes.windll.psapi
            handle = kernel32.OpenProcess(0x1000 | 0x0400, False, int(pid))
            if not handle:
                return None
            try:
                if not psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                    return None
            finally:
                kernel32.CloseHandle(handle)
            return round(counters.PeakWorkingSetSize / (1 << 20))
        with open("/proc/%d/status" % int(pid), "r", encoding="utf-8") as status:
            for line in status:
                if line.startswith("VmHWM:"):
                    return round(int(line.split()[1]) / 1024)
    except Exception:
        return None
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True, help="the payload's llama-server")
    parser.add_argument("--model", required=True, help="the weights, absolute")
    parser.add_argument("--tools", required=True, help="the tool specs the engine offers")
    parser.add_argument("--drawing", required=True)
    parser.add_argument("--log", default="", help="where to keep the server's own output")
    parser.add_argument("--thinking", choices=("on", "off"), default="off")
    parser.add_argument("--plain-repeats", type=int, default=6)
    parser.add_argument("--matrix", "--arms", action="store_true", dest="matrix",
                        help="four arms that separate the schemas from the template's preamble")
    parser.add_argument("--pair", action="store_true",
                        help="two arms - the tools parameter and nothing - on the model under test")
    parser.add_argument("--cuts", action="store_true",
                        help="the same question with the tools block shrunk two ways, plus a control")
    parser.add_argument("--out", default="", help="where to write the arms' answers")
    parser.add_argument("--temperature", type=float, default=0.7,
                        help="the same for every arm; zero makes repeats copies of each other")
    parser.add_argument("--max-tokens", type=int, default=64)
    parser.add_argument("--unused", action="store_true",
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

        if args.pair:
            # Two arms, one variable: the model. The tools parameter as the app sends it, and no
            # tools at all - the same question, the same sampling, the same everything else. This
            # is the question tonight's data points at: is the Arabic damage a property of the
            # 1.7B at its size, or of the block itself?
            report = [f"model {args.model}, max_tokens {args.max_tokens}, temperature "
                      f"{args.temperature}, {args.plain_repeats} independent draws per arm "
                      f"(seed = repeat index), question: {PLAIN}"]
            print(report[0])
            for label, specs in (("tools parameter", tools), ("nothing", None)):
                characters = len(json.dumps(specs, ensure_ascii=False)) if specs else 0
                contaminated = 0
                for repeat in range(args.plain_repeats):
                    payload = {"model": "render",
                               "messages": [{"role": "system", "content": SYSTEM},
                                            {"role": "user", "content": PLAIN}],
                               "temperature": args.temperature,
                               "seed": repeat + 1,
                               "max_tokens": args.max_tokens,
                               "chat_template_kwargs": {"enable_thinking": args.thinking == "on"}}
                    if specs:
                        payload["tools"] = specs
                        payload["tool_choice"] = "auto"
                    again = post(base + "/v1/chat/completions", payload)
                    said = ((again.get("choices") or [{}])[0] or {}).get("message") or {}
                    text = str(said.get("content") or "")
                    bad = [ch for ch in text if ("a" <= ch.lower() <= "z")]
                    if bad:
                        contaminated += 1
                    line = (f"pair [{label}] tools-json {characters} chars, repeat {repeat + 1} "
                            f"seed {repeat + 1}: {'CONTAMINATED' if bad else 'clean'} :: {text[:200]}")
                    print("render: " + line)
                    report.append(line)
                summary = (f"pair [{label}]: tools-json {characters} characters, "
                           f"{contaminated} of {args.plain_repeats} contaminated")
                print("render: " + summary)
                report.append(summary)
            if args.out:
                with open(args.out, "w", encoding="utf-8") as handle:
                    handle.write("\n".join(report) + "\n")
                print(f"render: the pair written to {args.out}")

        if args.cuts:
            # A curve rather than a yes or no: the same question, the same sampling, and the
            # tools parameter every time - only how much non-Arabic text the block carries
            # changes. The template's own framing is used for every arm because the four-arm
            # run showed it is the least damaging way to deliver a block (1 of 6 against 5 of 6
            # for the same schemas pasted into the system message).
            def shorten(spec):
                copy = json.loads(json.dumps(spec))
                inner = copy.get("function") or {}
                description = str(inner.get("description") or "")
                first = description.split(". ")[0].strip()
                if len(first) > 90:
                    first = first[:87].rstrip() + "..."
                inner["description"] = first
                copy["function"] = inner
                return copy

            def named(spec):
                return str((spec.get("function") or {}).get("name") or "")

            keep = ("dwg.inspect", "model.build", "run.status")
            three = [spec for spec in tools if named(spec) in keep] or tools[:3]
            cuts = [
                ("six tools, full descriptions", tools),
                ("six tools, one-line descriptions", [shorten(spec) for spec in tools]),
                ("three tools, full descriptions", three),
                ("nothing", None),
            ]
            report = [f"model {args.model}, max_tokens {args.max_tokens}, temperature "
                      f"{args.temperature}, {args.plain_repeats} independent draws per arm "
                      f"(seed = repeat index), question: {PLAIN}"]
            print(report[0])
            for label, specs in cuts:
                characters = len(json.dumps(specs, ensure_ascii=False)) if specs else 0
                contaminated = 0
                for repeat in range(args.plain_repeats):
                    payload = {"model": "render",
                               "messages": [{"role": "system", "content": SYSTEM},
                                            {"role": "user", "content": PLAIN}],
                               "temperature": args.temperature,
                               "seed": repeat + 1,
                               "max_tokens": args.max_tokens,
                               "chat_template_kwargs": {"enable_thinking": args.thinking == "on"}}
                    if specs:
                        payload["tools"] = specs
                        payload["tool_choice"] = "auto"
                    again = post(base + "/v1/chat/completions", payload)
                    said = ((again.get("choices") or [{}])[0] or {}).get("message") or {}
                    text = str(said.get("content") or "")
                    bad = [ch for ch in text if ("a" <= ch.lower() <= "z")]
                    if bad:
                        contaminated += 1
                    line = (f"cut [{label}] tools-json {characters} chars, repeat {repeat + 1} "
                            f"seed {repeat + 1}: {'CONTAMINATED' if bad else 'clean'} :: {text[:200]}")
                    print("render: " + line)
                    report.append(line)
                summary = (f"cut [{label}]: tools-json {characters} characters, "
                           f"{contaminated} of {args.plain_repeats} contaminated")
                print("render: " + summary)
                report.append(summary)
            if args.out:
                with open(args.out, "w", encoding="utf-8") as handle:
                    handle.write("\n".join(report) + "\n")
                print(f"render: the cuts written to {args.out}")
            else:
                pass

        if args.matrix:
            # Four arms, and one variable per arm boundary. The point is that "the tools block"
            # is not one thing: when the tools parameter is sent, the chat template writes its
            # own function-calling preamble around the schemas - about four thousand characters
            # of instruction that the request never contained. So schemas and preamble are
            # separated here by sending each as plain text in the system message, with no tools
            # parameter at all:
            #
            #   tools parameter   the template's preamble and the schemas, as the app sends them
            #   schemas as text   the schemas only, no preamble
            #   preamble as text  the preamble only, no schemas
            #   nothing           the system message and the question, as the control
            #
            # Every arm: same model, weights, system message, question, max_tokens, temperature
            # and seed sequence. Repeats are independent draws - temperature is not zero and the
            # seed changes per repeat, because two greedy repeats are one observation twice.
            schema_lines = [json.dumps(spec, ensure_ascii=False) for spec in tools]
            schemas_text = "<tools>\n" + "\n".join(schema_lines) + "\n</tools>"
            preamble_text = (
                "# Tools\n\nYou may call one or more functions to assist with the user query.\n\n"
                "You are provided with function signatures within <tools></tools> XML tags.\n\n"
                "For each function call, return a json object with function name and arguments "
                "within <tool_call></tool_call> XML tags:\n<tool_call>\n"
                '{"name": <function-name>, "arguments": <args-json-object>}\n</tool_call>')
            arms = [
                ("tools parameter", SYSTEM, tools),
                ("schemas as text", SYSTEM + "\n\n" + schemas_text, None),
                ("preamble as text", SYSTEM + "\n\n" + preamble_text, None),
                ("nothing", SYSTEM, None),
            ]
            report = [f"model {args.model}, weights {os.path.basename(args.model)}, "
                      f"max_tokens {args.max_tokens}, temperature {args.temperature}, "
                      f"{args.plain_repeats} independent draws per arm (seed = repeat index), "
                      f"question: {PLAIN}"]
            print(report[0])
            for label, system_text, tool_specs in arms:
                contaminated = 0
                for repeat in range(args.plain_repeats):
                    payload = {"model": "render",
                               "messages": [{"role": "system", "content": system_text},
                                            {"role": "user", "content": PLAIN}],
                               "temperature": args.temperature,
                               "seed": repeat + 1,
                               "max_tokens": args.max_tokens,
                               "chat_template_kwargs": {"enable_thinking": args.thinking == "on"}}
                    if tool_specs:
                        payload["tools"] = tool_specs
                        payload["tool_choice"] = "auto"
                    again = post(base + "/v1/chat/completions", payload)
                    said = ((again.get("choices") or [{}])[0] or {}).get("message") or {}
                    text = str(said.get("content") or "")
                    bad = [ch for ch in text if ("a" <= ch.lower() <= "z")]
                    if bad:
                        contaminated += 1
                    line = (f"arm [{label}] repeat {repeat + 1} seed {repeat + 1}: "
                            f"{'CONTAMINATED' if bad else 'clean'} :: {text[:200]}")
                    print("render: " + line)
                    report.append(line)
                summary = f"arm [{label}]: {contaminated} of {args.plain_repeats} contaminated"
                print("render: " + summary)
                report.append(summary)
            if args.out:
                with open(args.out, "w", encoding="utf-8") as handle:
                    handle.write("\n".join(report) + "\n")
                print(f"render: the arms written to {args.out}")
        elif not (args.cuts or args.pair):
            prompt = f"افتح الملف {args.drawing} وقولي فيه إيه."
            body = {"model": "render", "messages": [{"role": "system", "content": SYSTEM},
                                                    {"role": "user", "content": prompt}],
                    "tools": tools, "tool_choice": "auto", "temperature": 0, "max_tokens": args.max_tokens,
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
        # Read before the process goes away: the peak is gone with it.
        peak = peak_rss_mib(process.pid)
        try:
            process.terminate()
            process.wait(timeout=30)
        except Exception:
            pass
        handle.close()

    # The footprint, printed with the file it belongs to and written into the artifact, so the
    # number that decides the ceiling travels with the run that measured it.
    if peak is None:
        print("footprint: not measured on %s - the peak working set could not be read"
              % os.path.basename(args.model))
    else:
        line = ("footprint: peak working set %d MiB on %s"
                % (peak, os.path.basename(args.model)))
        print(line)
        if args.out:
            with open(args.out, "a", encoding="utf-8") as handle:
                handle.write("\n" + line + "\n")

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
    if prompts and args.out:
        with open(args.out, "a", encoding="utf-8") as handle:
            handle.write("\n\n== the prompts the server built, in request order ==\n")
            for number, text in enumerate(prompts, 1):
                handle.write(f"\n--- request {number} ({len(text)} characters) ---\n{text}\n")
        print(f"render: the prompts appended to {args.out}")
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
