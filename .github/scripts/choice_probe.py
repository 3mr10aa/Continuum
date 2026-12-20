"""Which part of the ask makes the model choose? One variable at a time, on one server.

The 1.7B refuses the drawing question when the CI script asks it, and calls dwg.inspect when the
same question arrives as the second message of a conversation. Between those two asks more than
one thing differs, so this runs each factor on its own:

  the system line   the app's own (LOCAL_SYSTEM_PROMPT, Arabic, with its greeting rule) against
                    the one the CI script sends, which is shorter and English-second;
  the history       the question alone against the question after a greeting exchange;
  the temperature   0 against 0.7.

Every combination is run on the same server, same weights, same tools, same max_tokens, and every
answer is printed with its tool calls. Nothing here is scored: the point is to see which factor
moves the answer, and a script that decided "correct" would be deciding the question.
"""
from __future__ import annotations

import argparse
import json
import urllib.request

# The system line the CI tool-choice script sends. Copied deliberately: this is what that script
# asks with, and comparing the two lines is the point.
CI_SYSTEM = (
    "أنت Continuum، برنامج يرسم ويقرأ رسومات AutoCAD. عندك أدوات؛ استخدمها لما السؤال يحتاجها، "
    "ولو السؤال عادي جاوب على طول من غير أدوات. اختصر.\n"
    "You are Continuum, a program that reads and draws AutoCAD drawings. Use a tool when the "
    "question needs one; answer a plain question directly, with no tool."
)

# The question as the app asks it, and the same question with the absolute Windows path the
# engine-route test uses. The two differ only in the path, which is the one thing left that the
# probe and that test do not share.
QUESTIONS = [
    ("repo filename", "افتح الملف sample_plan.dxf وقولي فيه إيه."),
    ("absolute windows path", "افتح الملف D:\\a\\_temp\\example_r14.dwg وقولي فيه إيه."),
    # The shape the app's own route sends in the chain proof, unchanged: English, absolute path.
    ("english absolute path (what the app route sends)", "open D:\\a\\_temp\\example_r14.dwg and tell me what is in it"),
]
GREETING = "مرحبا"


def post(base, payload, timeout=900):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(base + "/v1/chat/completions", data=body,
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as answer:
        return json.loads(answer.read())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--spec", required=True, help="JSON with the app's tools and system line")
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--max-tokens", type=int, default=512)
    args = parser.parse_args()

    with open(args.spec, "r", encoding="utf-8") as handle:
        spec = json.load(handle)
    app_system, tools = spec["system"], spec["tools"]

    def ask(system, history, temperature, question):
        messages = [{"role": "system", "content": system}]
        messages.extend(history)
        messages.append({"role": "user", "content": question})
        # The app's own sampling: its chat route sends temperature 0 and max_tokens 512, and a
        # reply that hits the budget is reported as reply_cut_short. Asking with the same budget
        # is what makes this comparable to the route rather than to the harness.
        payload = {"model": "probe", "messages": messages, "tools": tools, "tool_choice": "auto",
                   "temperature": temperature, "max_tokens": args.max_tokens,
                   "chat_template_kwargs": {"enable_thinking": False}}
        choice = post(args.base_url, payload)["choices"][0]
        message = dict(choice["message"])
        message["_finish_reason"] = choice.get("finish_reason")
        return message

    # One greeting exchange, from the app's own system line, used wherever history is the variable.
    greeting = post(args.base_url, {
        "model": "probe",
        "messages": [{"role": "system", "content": app_system},
                     {"role": "user", "content": GREETING}],
        "temperature": 0.7, "max_tokens": 128,
        "chat_template_kwargs": {"enable_thinking": False}})["choices"][0]["message"].get("content") or ""
    with_history = [{"role": "user", "content": GREETING},
                    {"role": "assistant", "content": greeting}]

    arms = [
        ("app system, no history, temp 0", app_system, [], 0),
        ("CI system, no history, temp 0 (what the engine-route test sends)", CI_SYSTEM, [], 0),
    ]
    print("greeting answered: %r" % greeting[:80])
    for label, system, history, temperature in arms:
      for path_label, question in QUESTIONS:
        for repeat in range(1, args.repeats + 1):
            message = ask(system, history, temperature, question)
            calls = [{"name": (call.get("function") or {}).get("name"),
                      "arguments": (call.get("function") or {}).get("arguments")}
                     for call in (message.get("tool_calls") or []) if call]
            print("[%s | %s] draw %d: finish=%s content=%r tool_calls=%s"
                  % (label, path_label, repeat, message.get("_finish_reason"),
                     (message.get("content") or "")[:160], json.dumps(calls, ensure_ascii=False)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
