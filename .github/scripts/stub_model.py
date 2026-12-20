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
    for message in messages:
        text = message.get("content")
        if isinstance(text, list):
            text = " ".join(str(part.get("text", "")) for part in text if isinstance(part, dict))
        if message.get("role") in ("user", "system") and isinstance(text, str):
            found = PATH.search(text)
            if found:
                return found.group(0)
    return ""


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
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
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
        path = named_path(messages)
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
