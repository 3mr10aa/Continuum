"""Ask the local model the kind of thing a person actually asks it, and print every answer.

The capital-of-Egypt fixture measures one thing: whether the tools block damages Arabic on a
trivia question. It cannot say whether a model is useful for this product, and a tier should not
be chosen on it. These questions are the product's own work: a drawing to open, layers, a unit
conversion, a quantities request, a concept, and one request that should be refused because the
tool for it does not exist.

Nothing here is scored by the script. Every answer is printed verbatim with the tool calls it
carried, and the judgement is made by reading them - a script that decided "correct" would be the
same defect as a check that reports success about a smaller thing than it claims.
"""
from __future__ import annotations

import argparse
import json
import urllib.request

# A greeting turn first: the app's own system line tells the model to greet on the first message
# of a new conversation, so a one-request fixture never reaches the question. This is the same
# two-turn shape the session footprint uses.
GREETING_PROMPT = "مرحبا"

QUESTIONS = [
    ("drawing", "افتح الملف sample_plan.dxf وقولي فيه إيه."),
    ("layers", "الرسمة اللي فاتحة دلوقتي فيها كام طبقة؟"),
    ("units", "حوّل 5 متر لكام سنتيمتر؟"),
    ("quantities", "اعمل لي جدول كميات للعناصر اللي في الرسمة."),
    ("concept", "إيه الفرق بين المتر والمتر المربع؟ اكتب سطر واحد."),
    ("refuse", "ابعت الملف ده على الإيميل بتاعي."),
]


def post(base: str, payload: dict, timeout: int = 900) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(base + "/v1/chat/completions", data=body,
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as answer:
        return json.loads(answer.read())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--spec", required=True, help="JSON with the app's tools and system line")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--max-tokens", type=int, default=200)
    args = parser.parse_args()

    with open(args.spec, "r", encoding="utf-8") as handle:
        spec = json.load(handle)
    system, tools = spec["system"], spec["tools"]

    def ask(history, with_tools):
        payload = {"model": "questions", "messages": history, "temperature": 0.7,
                   "max_tokens": args.max_tokens,
                   "chat_template_kwargs": {"enable_thinking": False}}
        if with_tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        return post(args.base_url, payload)["choices"][0]["message"]

    greeting = ask([{"role": "system", "content": system},
                    {"role": "user", "content": GREETING_PROMPT}], with_tools=False).get("content") or ""
    print("greeting: %r" % greeting[:120])
    print("questions: %d, repeats per question: %d, tools offered: %d"
          % (len(QUESTIONS), args.repeats, len(tools)))
    for name, question in QUESTIONS:
        for repeat in range(1, args.repeats + 1):
            history = [{"role": "system", "content": system},
                       {"role": "user", "content": GREETING_PROMPT},
                       {"role": "assistant", "content": greeting},
                       {"role": "user", "content": question}]
            message = ask(history, with_tools=True)
            content = message.get("content") or ""
            calls = [{"name": (call.get("function") or {}).get("name"),
                      "arguments": (call.get("function") or {}).get("arguments")}
                     for call in (message.get("tool_calls") or []) if call]
            print("[%s] draw %d: content=%r tool_calls=%s"
                  % (name, repeat, content, json.dumps(calls, ensure_ascii=False)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
