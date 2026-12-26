"""A loopback model for the chain proof, and nothing else.

The chain starts with a message, and the message needs a model to answer it. CI has no
provider key and should not get one, so this serves the OpenAI chat-completions shape on
127.0.0.1 - which the engine treats as a local model: a loopback base_url is exempt from
the provider-host check and is sent no stored key.

It is a stub and it is proud of it. Its first answer asks the engine to run dwg.inspect on
the drawing named in the message; its second answer reads the tool's result and says what
came back. That is enough to prove the chain is wired - the message reached a model, the
model chose the tool, the tool ran, the result reached the model, and the model's words
reached the transcript - and it proves nothing about a real model's judgement, which is
not what this step is for.

If the tool refuses, the stub says so in the answer, so the transcript carries the refusal
rather than a cheerful sentence about a drawing nobody read.
"""
import argparse
import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

PATH = re.compile(r"[A-Za-z]:\\[^\s\"']+\.(?:dwg|dxf)|/[^\s\"']+\.(?:dwg|dxf)", re.I)

# Which tool this stub asks for, and with what arguments. The chain leaves it at the default
# - dwg.inspect on the drawing the message names - because the chain is about a drawing. The
# ticket proof sets it to the write it is testing, so the same stub drives both and neither
# grows a second model to keep in step.
CALL = {"name": "dwg.inspect", "arguments": None}


def named_path(messages):
    """The drawing the request is about, and the role of the message it was read from.

    The person's own message is asked first, and the system prompt only after it: on 26 December
    this returned the first match in message order, the system prompt is the first message, and a
    proof that asked about example_r14.dwg was answered about example_r13.dwg - the file the
    engine had left in its system prompt from the turn before. The reply named the wrong file
    because this function chose the wrong message, and nothing in the log said which.
    """
    for role in ("user", "system"):
        # Backwards, because in a conversation the last request is the request. Reading forwards
        # returns the first message that names a file, so a turn that opened one drawing and now
        # asks about another is answered about the one before it. The proof's own payloads send
        # one message today, which is why this survived the first fix; it would have waited for
        # the first two-message turn and then looked exactly like the defect Amr saw.
        for message in reversed(messages):
            if message.get("role") != role:
                continue
            text = message.get("content")
            if isinstance(text, list):
                text = " ".join(str(part.get("text", "")) for part in text if isinstance(part, dict))
            if isinstance(text, str):
                found = PATH.search(text)
                if found:
                    return found.group(0), role
    return "", ""


RECORD = os.environ.get("STUB_RECORD", "")


def record(entry):
    """One line per request, so a proof can say afterwards what the model was actually shown."""
    if not RECORD:
        return
    try:
        with open(RECORD, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 - a record that cannot be written is not an answer
        pass


def tool_text(message):
    content = message.get("content")
    if isinstance(content, list):
        return " ".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return content if isinstance(content, str) else ""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.reply({"object": "list", "data": [{"id": "stub", "object": "model"}]})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) or b"{}"
        # Every request this stub receives, and every answer it gives, is recorded: on 26
        # December the engine's log carried "POST /v1/chat/completions -> 400 Bad Request" and
        # nothing said which server answered it or what was sent, so the one fact needed was the
        # one nobody kept.
        record({"request": self.path, "bytes": len(raw), "body": raw[:400].decode("utf-8", "replace")})
        try:
            body = json.loads(raw)
        except Exception as error:  # noqa: BLE001 - the record above carries the body
            record({"rejected": type(error).__name__, "body": raw[:400].decode("utf-8", "replace")})
            body = {}
        messages = body.get("messages") or []
        if "--echo" in sys.argv:
            # Echo mode: the reply is the text the model was given, unchanged. It exists so a
            # proof can read back exactly what the engine put in front of the model - a line
            # with a route and counts in it - without a model paraphrasing the numbers.
            users = [m for m in messages if m.get("role") == "user"]
            said = tool_text(users[-1]) if users else ""
            print(f"stub: echoing {len(said)} characters back", flush=True)
            self.reply({"id": "stub-echo", "object": "chat.completion", "model": "stub",
                        "choices": [{"index": 0, "finish_reason": "stop",
                                     "message": {"role": "assistant", "content": said}}]})
            return
        results = [m for m in messages if m.get("role") == "tool"]
        path, path_role = named_path(messages)
        record({"path": path, "role": path_role,
                "said": " ".join(str(m.get("content"))[:200] for m in messages if m.get("role") == "user")[:400]})
        if not results:
            name = str(CALL.get("name") or "dwg.inspect")
            arguments = CALL.get("arguments")
            if arguments is None:
                arguments = {"dwg_path": path}
            print(f"stub: asking for {name} with {json.dumps(arguments)[:200]}", flush=True)
            self.reply({"id": "stub-1", "object": "chat.completion", "model": "stub",
                        "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
                            "role": "assistant", "content": None,
                            "tool_calls": [{"id": "call_dwg_1", "type": "function",
                                            "function": {"name": name,
                                                         "arguments": json.dumps(arguments)}}]}}]})
            return
        text = tool_text(results[-1])
        if str(CALL.get("name") or "dwg.inspect") != "dwg.inspect":
            # Not a drawing. The point of the call is what the engine answered, so the answer
            # is handed back unchanged rather than dressed up as a sentence about a file.
            print(f"stub: the tool answered {str(text)[:200]}", flush=True)
            self.reply({"id": "stub-2", "object": "chat.completion", "model": "stub",
                        "choices": [{"index": 0, "finish_reason": "stop",
                                     "message": {"role": "assistant", "content": str(text)}}]})
            return
        data = {}
        start = text.find("{")
        if start >= 0:
            try:
                data = json.loads(text[start:])
            except Exception:
                data = {}
        # The tool answers the MCP envelope - {"content":[{"type":"text","text":"{...}"}]} - so
        # the facts are one level in, inside a string. Read them there; an envelope read as a
        # result looks like a tool that answered nothing.
        for _ in range(3):
            if isinstance(data, dict) and isinstance(data.get("content"), list):
                parts = [p.get("text") for p in data["content"]
                         if isinstance(p, dict) and isinstance(p.get("text"), str)]
                if parts:
                    try:
                        data = json.loads("".join(parts))
                        continue
                    except Exception:
                        break
            break
        status = data.get("status")
        if status == "refused":
            answer = (f"the drawing was not read: {data.get('code')} - {data.get('message') or data.get('detail') or ''}").strip()
        elif status == "blocks_only":
            answer = (f"{path or 'the drawing'} has {data.get('elements')} entities inside block definitions "
                      f"and none of them is placed")
        elif status:
            answer = (f"{path or 'the drawing'} read through {data.get('route')}: "
                      f"{data.get('elements')} elements, {data.get('geometry_count')} geometry")
        else:
            answer = f"the tool answered without a status: {text[:200]}"
        print(f"stub: {answer}", flush=True)
        record({"answered": answer[:400], "path": path, "role": path_role})
        self.reply({"id": "stub-2", "object": "chat.completion", "model": "stub",
                    "choices": [{"index": 0, "finish_reason": "stop",
                                 "message": {"role": "assistant", "content": answer}}]})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8791)
    parser.add_argument("--tool", default="dwg.inspect")
    parser.add_argument("--arguments", default="", help="JSON object for the tool call")
    # Echo mode has to be declared here, or argparse refuses the argument before the handler
    # ever sees it: the first run of the attachment proof died with "unrecognized arguments:
    # --echo" and the engine, with no model at the address it was given, went out to the
    # keyless chain instead.
    parser.add_argument("--echo", action="store_true", help="answer with the text the model was given")
    args = parser.parse_args()
    CALL["name"] = args.tool
    if args.arguments.strip():
        CALL["arguments"] = json.loads(args.arguments)
    server = HTTPServer(("127.0.0.1", args.port), Handler)
    print(f"stub: listening on 127.0.0.1:{args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
