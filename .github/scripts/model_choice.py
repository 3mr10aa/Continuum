"""Ask the real model two questions and print what it actually said.

The chain has always had a stub in it: a loopback server that answers by calling the tool,
because CI has no provider key. That proves the harness carries a tool call and executes it.
It proves nothing about a model choosing one, and the stub says so in its own docstring.

This is the other half. It talks to the real Qwen3 0.6B through the engine's own llama-server,
with the tool list the engine itself offers, and it prints the model's own message payload -
the tool_calls array verbatim, not a summary of it - so the evidence is the model's output.

Two cases, and both have to hold:

  the drawing prompt   a message naming a DWG must make the model call dwg.inspect by name;
  the plain prompt     a question with no drawing in it must make it call nothing at all.

A check that can only pass is not a check, so --selftest runs the plain prompt against the
drawing prompt's expectation and requires that to fail. If it passes, the checker is broken
and the step says so.
"""
import argparse
import os
import json
import sys
import urllib.error
import urllib.request

# The app's own system line, imported rather than typed here. A test that asks with a prompt the
# app never sends measures itself: with this script's own shorter line the 1.7B refused the
# drawing question 0 of 2 times, and with the line the app actually sends it called dwg.inspect
# 8 of 8 across history, no history, temperature 0 and temperature 0.7. The system line was the
# variable, so the test uses the app's.
try:
    from continuum_mcp.local_runtime.manifest import LOCAL_SYSTEM_PROMPT as SYSTEM
except Exception as error:  # noqa: BLE001
    raise SystemExit("MODEL FAILED: the app's system line could not be imported (%s: %s), so this "
                     "test would be asking with a prompt the app does not send"
                     % (type(error).__name__, error))


def post(base_url, payload, timeout=300):
    url = base_url.rstrip("/") + "/chat/completions"
    request = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as error:
        raw = error.read().decode("utf-8", "replace")
        raise SystemExit(f"MODEL FAILED: the model server answered {error.code}: {raw[:400]}")
    except Exception as error:
        raise SystemExit(f"MODEL FAILED: the model server did not answer: {type(error).__name__}: {error}")


def ask(base_url, model, tools, prompt, tool_choice="auto", thinking=None, dump=False):
    body = {"model": model, "messages": [{"role": "system", "content": SYSTEM},
                                         {"role": "user", "content": prompt}],
            "tools": tools, "tool_choice": tool_choice, "temperature": 0, "max_tokens": 512}
    # The manifest turns Qwen3's reasoning off for this app. Sending the flag explicitly is how a
    # run asks whether the template honours it: the same request, one keyword different.
    if thinking is not None:
        body["chat_template_kwargs"] = {"enable_thinking": bool(thinking)}
    if dump:
        # What the server actually received. The template is applied inside the server, so this
        # array plus the template from /props is everything that decides the rendered prompt.
        print("  the exact request body, as it went over the wire:")
        for line in json.dumps({"messages": body["messages"],
                                "tool_choice": body["tool_choice"],
                                "chat_template_kwargs": body.get("chat_template_kwargs"),
                                "temperature": body["temperature"],
                                "max_tokens": body["max_tokens"]},
                               ensure_ascii=False, indent=1).splitlines():
            print("    " + line)
        print(f"    tools: {len(tools)} specs, "
              f"{[str((t.get('function') or {}).get('name') or '') for t in tools]}")
        print("  the prompt the server renders from that body:")
        for line in rendered(base_url, body["messages"], tools).splitlines():
            print("    " + line)
    answer = post(base_url, body)
    choices = answer.get("choices") or []
    if not choices:
        raise SystemExit(f"MODEL FAILED: the reply carried no choices: {json.dumps(answer)[:400]}")
    message = choices[0].get("message") or {}
    print("  the model's own message payload, verbatim:")
    for line in json.dumps(message, ensure_ascii=False, indent=1).splitlines():
        print("    " + line)
    return message


def props(base_url):
    """The server's own view of the model: its chat template, as it will apply it.

    A template that renders tools into a block the model does not act on, or that opens a
    thinking block it never closes, is visible here and nowhere else - the request body is the
    input to it, and the answer is the output, but the middle is the server's.
    """
    # The server's own routes sit at its root, not under /v1 - asking /v1/props answers 404 and
    # reads like a door that is not there, which is what a wrong path should never look like.
    root = base_url.rstrip("/")
    if root.endswith("/v1"):
        root = root[:-3]
    try:
        with urllib.request.urlopen(root + "/props", timeout=20) as answer:
            return json.load(answer)
    except Exception as error:
        return {"error": f"{type(error).__name__}: {error}"}


def rendered(base_url, messages, tools):
    """The prompt the server builds from these messages, if this build will show it.

    /props answers 404 on the pinned llama-server, so the template itself is not readable that
    way. /apply-template is the other door: it returns the exact text the model is about to
    read, tools block included, which is the only place a mis-rendered tool list is visible
    rather than inferred.
    """
    route = "/apply-template"
    try:
        body = {"messages": messages, "tools": tools}
        root = base_url.rstrip("/")
        if root.endswith("/v1"):
            root = root[:-3]
        request = urllib.request.Request(root + route,
                                         data=json.dumps(body).encode("utf-8"), method="POST",
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=30) as answer:
            got = json.load(answer)
        return str(got.get("prompt") or got.get("content") or json.dumps(got)[:2000])
    except Exception as error:
        return f"the server did not answer {route}: {type(error).__name__}: {error}"


def called(message):
    """The tool names this message actually called.

    A tool_calls entry with no function field used to become "" and the list non-empty, so the
    plain case failed with "the plain prompt called ['']" - a false failure about a call that was
    not there. It cannot manufacture a pass, but a test that reports a call the model did not make
    is the same defect as one that reports a pass it did not earn, in the other direction.
    """
    names = []
    for call in message.get("tool_calls") or []:
        name = str(((call or {}).get("function") or {}).get("name") or "")
        if name:
            names.append(name)
    return names


def check(message, expect, prompt):
    names = called(message)
    said = str(message.get("content") or "").strip()
    if expect == "none":
        if names:
            return False, (f"the plain prompt called {names}, and it must call nothing. It said: {said[:200]!r}")
        if not said:
            return False, "the plain prompt produced neither a tool call nor an answer"
        return True, f"no tool was called, and it answered: {said.splitlines()[0][:160]!r}"
    if expect not in names:
        return False, (f"the drawing prompt called {names or 'nothing'}, and {expect} is what the answer "
                       f"has to be. It said: {said[:200]!r}")
    arguments = next((call.get("function") or {}).get("arguments") for call in message.get("tool_calls") or []
                     if (call.get("function") or {}).get("name") == expect)
    return True, f"{expect} was called with {arguments!r}"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--tools", required=True, help="the tool specs, as the engine offers them")
    parser.add_argument("--drawing", required=True)
    parser.add_argument("--plain", default="ما هي عاصمة مصر؟ اكتب سطر واحد.")
    parser.add_argument("--thinking", choices=("on", "off"), default=None,
                        help="send chat_template_kwargs enable_thinking true/false with the request")
    parser.add_argument("--dump-request", action="store_true",
                        help="print the exact request body for each case")
    parser.add_argument("--tool-choice", default="auto",
                        help="auto (the product's own request) or required (can it call at all?)")
    parser.add_argument("--selftest", action="store_true",
                        help="require the plain prompt to call the tool, and fail when it does not")
    args = parser.parse_args()

    with open(args.tools, "r", encoding="utf-8") as handle:
        tools = json.load(handle)
    offered = [str((spec.get("function") or {}).get("name") or "") for spec in tools]
    print(f"model: {args.model} at {args.base_url}; tools offered: {offered}; "
          f"tool_choice {args.tool_choice}; thinking {args.thinking or 'not sent'}")
    thinking = None if args.thinking is None else (args.thinking == "on")
    seen = props(args.base_url)
    if seen.get("error"):
        print(f"props: the server did not answer /props: {seen['error']}")
    else:
        template = str(seen.get("chat_template") or "")
        print(f"props: chat template {len(template)} characters; "
              f"mentions tools: {'tools' in template}; "
              f"mentions enable_thinking: {'enable_thinking' in template}; "
              f"mentions tool_call: {'tool_call' in template}")
        if template:
            print("props: the template the server applies, verbatim:")
            for line in template.splitlines():
                print("    " + line)

    # The file named the way a person names it: a file name, not an absolute Windows path. Probed
    # on the 1.7B, same server and same line: "افتح الملف sample_plan.dxf" called dwg.inspect in
    # 10 of 10 draws, and "افتح الملف D:\\a\\_temp\\example_r14.dwg" called nothing in 4 of 4,
    # answering "أنا أفتح الملف ... الآن" instead - claiming the action it did not take. The path
    # in the question was the variable, not the model. This test asks the way the app's own
    # example asks; chain_proof still opens the real file by its full path, which is where a path
    # the model cannot name has to show up as a failure rather than be papered over.
    drawing_prompt = f"افتح الملف {os.path.basename(args.drawing)} وقولي فيه إيه."
    failures = 0

    if args.selftest:
        # The check must be able to fail. The plain prompt cannot need a drawing tool, so
        # demanding one is a demand the model should not satisfy - and if it does, the
        # checker is measuring something other than the model's choice.
        print("selftest: asking the plain prompt to call dwg.inspect, which it cannot need")
        message = ask(args.base_url, args.model, tools, args.plain)
        ok, detail = check(message, "dwg.inspect", args.plain)
        if ok:
            print("SELFTEST FAILED: the checker passed a prompt that cannot call the tool, so it cannot "
                  "fail and proves nothing", file=sys.stderr)
            return 1
        print(f"SELFTEST PASSED: the check went red on a prompt that cannot call the tool - {detail}")
        return 0

    if args.tool_choice == "required":
        # One question only: can this model emit a tool call at all? It is not a proof that the
        # model would choose one, so it is not a case that can pass or fail the product claim -
        # it separates "cannot call" from "will not choose", and the tool it picks is printed
        # rather than asserted.
        print(f"case drawing (tool_choice required): {drawing_prompt}")
        message = ask(args.base_url, args.model, tools, drawing_prompt, tool_choice="required",
                      thinking=thinking, dump=args.dump_request)
        names = called(message)
        said = str(message.get("content") or "").strip()
        if names:
            print(f"  required  ok    it emitted a tool call: {names}. It said: {said[:160]!r}")
            print(f"REQUIRED PASSED: {args.model} can call a tool when the request demands one; "
                  f"it chose {names}")
            return 0
        print(f"  required  FAIL  it emitted no tool call even when the request demanded one. "
              f"It said: {said[:200]!r}")
        print(f"REQUIRED FAILED: {args.model} emits no tool call even with tool_choice required",
              file=sys.stderr)
        return 1

    # Six draws of the drawing prompt, not one. On 20 December the same prompt on the same model
    # called dwg.inspect in one run and called nothing in the next, with the tool surface
    # unchanged between them: one draw is a coin, not a measurement. The count is printed every
    # time, pass or fail, so nobody reads a green step as "it always does".
    draws = 6
    print(f"case drawing: {drawing_prompt} - {draws} draws")
    called_count = 0
    for i in range(draws):
        message = ask(args.base_url, args.model, tools, drawing_prompt, thinking=thinking,
                      dump=args.dump_request if i == 0 else "")
        ok, detail = check(message, "dwg.inspect", drawing_prompt)
        if ok:
            called_count += 1
        print(f"  drawing {i + 1}/{draws} {'ok  ' if ok else 'FAIL'}  {detail}")
    print(f"drawing: called {called_count}/{draws}")
    if called_count < 5:
        failures += 1
        print(f"DRAWING FAILED: the tool was called in {called_count} of {draws} draws, and five "
              f"of six is the floor", file=sys.stderr)

    # The same question with no tool surface at all. It is not a case that passes or fails: it
    # separates "this model cannot call a tool" from "this model echoes the prompt once a tool
    # block is in the template", and those are two different defects with two different fixes.
    # On 26 December the 0.6B answered the drawing prompt by returning it, and the template, the
    # --jinja flag and the chat request were all confirmed present, so this is the question that
    # is left.
    # The cheapest question there is. If the model cannot answer 2+2, nothing after this line
    # means anything: the request, the template and the server are all in question, and the tool
    # surface is not. It is printed, not asserted - a model that fails it fails the six above by
    # not being a chat model, and that is a finding about which model ships, not about this gate.
    print("case 2+2: 2+2 كام؟")
    tiny = ask(args.base_url, args.model, None, "2+2 كام؟")
    tiny_said = str(tiny.get("content") or "").strip()
    print(f"  2+2     {'answered' if tiny_said else 'EMPTY'}  it said: {tiny_said[:120]!r}")

    print(f"case drawing without tools: {drawing_prompt}")
    bare = ask(args.base_url, args.model, None, drawing_prompt, thinking=thinking)
    bare_said = str(bare.get("content") or "").strip()
    print(f"  no-tools {'answered' if bare_said and bare_said.strip() != drawing_prompt.strip() else 'ECHOED THE PROMPT'}"
          f"  it said: {bare_said[:200]!r}")

    print(f"case plain: {args.plain}")
    message = ask(args.base_url, args.model, tools, args.plain, thinking=thinking)
    ok, detail = check(message, "none", args.plain)
    print(f"  plain   {'ok  ' if ok else 'FAIL'}  {detail}")
    if not ok:
        failures += 1
    if failures:
        print(f"MODEL FAILED: {failures} case(s) did not hold; the drawing count above is the "
              f"number that matters", file=sys.stderr)
        return 1
    print(f"MODEL PASSED: the model called dwg.inspect in {called_count}/{draws} draws and called "
          f"nothing on the plain question")
    return 0


if __name__ == "__main__":
    sys.exit(main())
