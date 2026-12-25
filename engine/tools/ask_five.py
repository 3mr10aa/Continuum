"""The five fixed questions, asked of a running engine, printed one per line.

A prompt change is not a feeling: the same five questions are asked before and after it,
and the answers are read side by side. The first pass on 25 December (before any prompt
change) came back 1 answered, 1 off-target in English, 3 failed with
`continuum-local ... stream failed: ConnectError`.

    python3 -m continuum_mcp.server --api-only &        # writes data/session.json
    python3 tools/ask_five.py

The questions are fixed on purpose. Changing them changes the measurement.
"""
from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

QUESTIONS = [
    "كام حيطة في الرسمة المفتوحة؟",
    "إيه اللي بترجعه أداة dwg.inspect؟",
    "إيه الفرق بين المتر والمليمتر؟",
    "إيه اسم الملف المفتوح دلوقتي؟",
    "اعمل فحص سريع وقولي فيه مشكلة ولا لأ",
]


def session() -> tuple[int, str]:
    path = Path("data/session.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    return int(data["port"]), str(data["token"])


def ask(port: int, token: str, question: str) -> dict:
    body = json.dumps({"message": question, "stream": True}).encode("utf-8")
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/chat", data=body,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    text, error = "", {}
    with urllib.request.urlopen(request, timeout=600) as response:
        for raw in response:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data: "):
                continue
            event = json.loads(line[6:])
            if event.get("event") == "delta":
                text += str(event.get("text") or "")
            elif event.get("event") == "done":
                text = str(event.get("text") or text)
            elif event.get("event") == "error":
                error = {"code": event.get("code"), "detail": event.get("detail")}
    return {"question": question, "answer": text, "error": error}


def main() -> int:
    port, token = session()
    out = Path("five_answers.txt")
    with out.open("w", encoding="utf-8") as handle:
        for index, question in enumerate(QUESTIONS, start=1):
            # A file that stays empty when the run fails measures nothing, so every line is
            # written and flushed as it happens: an interrupted run keeps what it got.
            try:
                result = ask(port, token, question)
            except Exception as exc:  # noqa: BLE001 - a question that throws is a result
                result = {"question": question, "answer": "", "error":
                          {"code": "exception", "detail": f"{type(exc).__name__}: {exc}"}}
            if result["error"]:
                line = f"q{index} ERROR {result['error']['code']}: {result['error']['detail']}"
            else:
                line = f"q{index} ANSWER {result['answer']!r}"
            handle.write(line + "\n")
            handle.flush()
            print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
