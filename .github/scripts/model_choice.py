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
import json
import sys
import urllib.error
import urllib.request

SYSTEM = (
    "أنت Continuum، برنامج يرسم ويقرأ رسومات AutoCAD. عندك أدوات؛ استخدمها لما السؤال يحتاجها، "
    "ولو السؤال عادي جاوب على طول من غير أدوات. اختصر.\n"
    "You are Continuum, a program that reads and draws AutoCAD drawings. Use a tool when the "
    "question needs one; answer a plain question directly, with no tool."
)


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


def ask(base_url, model, tools, prompt, tool_choice="auto"):
    body = {"model": model, "messages": [{"role": "system", "content": SYSTEM},
                                         {"role": "user", "content": prompt}],
            "tools": tools, "tool_choice": tool_choice, "temperature": 0, "max_tokens": 512}
    answer = post(base_url, body)
    choices = answer.get("choices") or []
    if not choices:
        raise SystemExit(f"MODEL FAILED: the reply carried no choices: {json.dumps(answer)[:400]}")
    message = choices[0].get("message") or {}
    print("  the model's own message payload, verbatim:")
    for line in json.dumps(message, ensure_ascii=False, indent=1).splitlines():
        print("    " + line)
    return message


def called(message):
    return [str((call.get("function") or {}).get("name") or "") for call in (message.get("tool_calls") or [])]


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
    parser.add_argument("--tool-choice", default="auto",
                        help="auto (the product's own request) or required (can it call at all?)")
    parser.add_argument("--selftest", action="store_true",
                        help="require the plain prompt to call the tool, and fail when it does not")
    args = parser.parse_args()

    with open(args.tools, "r", encoding="utf-8") as handle:
        tools = json.load(handle)
    offered = [str((spec.get("function") or {}).get("name") or "") for spec in tools]
    print(f"model: {args.model} at {args.base_url}; tools offered: {offered}; "
          f"tool_choice {args.tool_choice}")

    drawing_prompt = f"افتح الملف {args.drawing} وقولي فيه إيه."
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
        message = ask(args.base_url, args.model, tools, drawing_prompt, tool_choice="required")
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

    for label, prompt, expect in (("drawing", drawing_prompt, "dwg.inspect"),
                                  ("plain", args.plain, "none")):
        print(f"case {label}: {prompt}")
        message = ask(args.base_url, args.model, tools, prompt)
        ok, detail = check(message, expect, prompt)
        print(f"  {label:7s} {'ok  ' if ok else 'FAIL'}  {detail}")
        if not ok:
            failures += 1
    if failures:
        print(f"MODEL FAILED: {failures} of 2 cases did not hold", file=sys.stderr)
        return 1
    print("MODEL PASSED: the model called dwg.inspect on the drawing and called nothing on the plain question")
    return 0


if __name__ == "__main__":
    sys.exit(main())
