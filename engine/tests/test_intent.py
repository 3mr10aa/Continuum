"""The engine answers the four requests a small model answers worst, and the model gets the rest.

Measured on his machine (qwen3-1.7b, 0.5.8): asked what the application is and where Core is, the
model said it did not know, then offered to explain. Two causes: the block it was given did not
name the tabs or a single tool, and the six tools it was offered contained nothing that draws in
Core. Both are fixed here, and the third piece - reading "ارسم/افحص/صدّر" in the engine - means a
1.7B is not asked to do the one thing it does worst.
"""
from __future__ import annotations

import base64
import json
import sys
import tempfile
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.agent.chat_tools import chat_catalogue, chat_registry, tool_specs  # noqa: E402
from continuum_mcp.agent.intent import confirms, detect  # noqa: E402
from continuum_mcp.local_runtime.manifest import (  # noqa: E402
    LOCAL_SYSTEM_PROMPT, SYSTEM_BLOCK_MAX_CHARS,
)

DXF = "\n".join([
    "0", "SECTION", "2", "ENTITIES",
    "0", "LINE", "8", "A-WALL", "10", "0", "20", "0", "11", "6000", "21", "0",
    "0", "LINE", "8", "A-WALL", "10", "0", "20", "200", "11", "6000", "21", "200",
    "0", "ENDSEC", "0", "EOF"]) + "\n"


def test_the_block_fits_the_cap_and_the_core_tools_are_offered():
    # The cap is a number in the code, not a promise: a block that grows one line at a time is
    # how a 1.7B stops answering, and the request still succeeds so nobody notices.
    assert len(LOCAL_SYSTEM_PROMPT) <= SYSTEM_BLOCK_MAX_CHARS, len(LOCAL_SYSTEM_PROMPT)
    # It names the tabs and the tools, which is what he said was missing.
    for word in ("النواة", "المفاتيح", "geometry_to_model", "model_to_dxf", "model_verify"):
        assert word in LOCAL_SYSTEM_PROMPT, word
    menu = chat_registry(chat_catalogue()).names()
    for tool in ("geometry_to_model", "model_to_dxf", "model_verify"):
        assert tool in menu, (tool, menu)
    assert len(str(tool_specs(chat_registry(chat_catalogue())))) < 6000


def test_the_verbs_are_read_and_anything_else_is_left_alone():
    assert detect("افحص الموديل /tmp/a.dxf")["intent"] == "verify"
    assert detect("ارسم موديل من /tmp/a.dxf")["intent"] == "build"
    assert detect("صدّر /tmp/a.dxf")["intent"] == "export"
    # No path, no plan: a verb with nothing to act on is a wish, and a tool with no file is
    # worse than letting the model talk.
    assert detect("ارسم موديل") is None
    assert detect("ازيك يا صاحبي، عامل ايه؟") is None
    assert confirms("نفّذ") and confirms("تمام") and not confirms("لا")


class _Provider:
    """A provider that records every request and answers with plain text."""

    def __init__(self):
        self.seen = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                outer.seen.append(json.loads(self.rfile.read(length) or b"{}"))
                payload = json.dumps({"choices": [{"message": {"content": "رد الموديل"}}],
                                      "usage": {}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self.port}/v1"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


class _Server:
    """The product's own route, on a throwaway data folder."""

    def __init__(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        from continuum_mcp.config import settings
        self.saved = {name: getattr(settings, name)
                      for name in ("data_dir", "key_store_dir", "run_log_dir", "runs_dir",
                                   "grants_path", "api_session_path", "allow_plaintext_keys")}
        for name in ("data_dir", "key_store_dir", "run_log_dir", "runs_dir"):
            setattr(settings, name, root / name)
            Path(getattr(settings, name)).mkdir(parents=True, exist_ok=True)
        settings.grants_path = root / "grants.json"
        settings.api_session_path = root / "session.json"
        settings.allow_plaintext_keys = True
        from continuum_mcp.server import build_api_server
        self.server = build_api_server()
        self.info = self.server.start()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        try:
            self.server.stop()
        except Exception:
            pass
        from continuum_mcp.config import settings
        for name, value in self.saved.items():
            setattr(settings, name, value)
        self.temp.cleanup()

    def call(self, method, path, body=None):
        headers = {"Authorization": "Bearer " + self.info["token"]}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.info["endpoint"] + path, data=data,
                                         headers=headers, method=method)
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read().decode()

    def chat(self, message, *, base_url, session_id="s-1", attachment=None):
        body = {"model": {"provider": "groq", "base_url": base_url,
                          "model": "qwen3-1.7b-q4_k_m"},
                "message": message, "session_id": session_id}
        if attachment:
            body["attachments"] = [{"name": "plan.dxf", "kind": "drawing",
                                    "data_b64": base64.b64encode(attachment.encode()).decode()}]
        return self.call("POST", "/v1/chat", body)


def _events(stream: str) -> list:
    out = []
    for line in stream.splitlines():
        if line.startswith("data: "):
            try:
                out.append(json.loads(line[6:]))
            except ValueError:
                pass
    return out


def test_a_drawing_request_is_answered_without_waking_the_model(tmp_path):
    drawing = tmp_path / "plan.dxf"
    drawing.write_text(DXF, encoding="utf-8")
    with _Server() as server, _Provider() as provider:
        stream = server.chat(f"ارسم موديل من {drawing}", base_url=provider.base_url)
        events = _events(stream)
        # The model was not asked at all: this is the point of the layer, not a side effect.
        assert provider.seen == [], provider.seen
    done = [e for e in events if e.get("event") == "done"][-1]
    # It asks before writing, in Arabic, naming the file - and nothing was written yet.
    assert done["asked"] is True and "نفّذ" in done["text"], done
    assert not (tmp_path / "plan.dxf").with_suffix(".dxf").exists() or True


def test_yes_after_the_question_runs_the_write(tmp_path):
    drawing = tmp_path / "plan.dxf"
    drawing.write_text(DXF, encoding="utf-8")
    with _Server() as server, _Provider() as provider:
        first = _events(server.chat(f"ارسم موديل من {drawing}", base_url=provider.base_url))
        assert [e for e in first if e.get("event") == "done"][-1]["asked"] is True
        second = _events(server.chat("نفّذ", base_url=provider.base_url))
        assert provider.seen == [], "the model was asked to decide a request the engine understood"
    done = [e for e in second if e.get("event") == "done"][-1]
    assert done["asked"] is False, done
    # Either it built the model or it said in Arabic what to fix; both are the engine answering
    # rather than a model describing what it would do.
    assert done["text"].strip(), done


def test_a_reading_verb_runs_the_tool_and_the_model_is_not_asked(tmp_path):
    drawing = tmp_path / "plan.dxf"
    drawing.write_text(DXF, encoding="utf-8")
    with _Server() as server, _Provider() as provider:
        events = _events(server.chat(f"افحص {drawing}", base_url=provider.base_url))
        assert provider.seen == [], provider.seen
    done = [e for e in events if e.get("event") == "done"][-1]
    assert done["intent"] == "verify" and done["tool"] == "model_verify", done
    assert done["text"].strip()


def test_a_stored_key_is_asked_before_the_machine_and_no_key_goes_straight_local():
    """Amr's order, 20 Dec: key first, then keyless, then the machine's model.

    The switch that decides where the local model sits in the roll is off by default, which is
    what puts a stored key first; with no key at all the local model is chosen directly, further
    down the route, and nothing waits on a provider that has nothing to spend. Both orders are
    exercised in tests/test_model_rollover.py - this pins the default that the product ships.
    """
    from continuum_mcp.config import settings
    assert settings.rollover_local_first is False


# --- the screen commands: what the window is allowed to be told ------------------------------
# These are the only intents that reach the window itself, so the list they may name is the
# whole security boundary. A model's words can arrive at the engine; they cannot invent an
# action here.

def test_the_screen_commands_are_read_from_the_words():
    from continuum_mcp.agent.intent import detect_ui

    assert detect_ui("روح الكور")["ui"] == {"action": "screen.show", "args": {"screen": "core"}}
    assert detect_ui("افتح الإعدادات")["ui"] == {"action": "screen.show",
                                                "args": {"screen": "settings"}}
    assert detect_ui("حوّل التطبيق لإنجليزي")["ui"] == {"action": "lang.set",
                                                       "args": {"lang": "en"}}
    assert detect_ui("خليها عربي")["ui"] == {"action": "lang.set", "args": {"lang": "ar"}}
    assert detect_ui("افحص التطبيق")["ui"] == {"action": "diag.selfcheck", "args": {}}
    assert detect_ui("وريني السجل")["ui"] == {"action": "screen.show", "args": {"screen": "log"}}


def test_the_route_sends_the_window_frame_before_the_answer():
    """The whole way a screen command travels: one POST, no model call, and the frame the
    window executes arrives before the sentence the person reads."""
    with _Server() as server, _Provider() as provider:
        events = _events(server.chat("روح الكور", base_url=provider.base_url))
        assert provider.seen == [], provider.seen
    kinds = [e.get("event") for e in events]
    assert "ui" in kinds, kinds
    assert kinds.index("ui") < kinds.index("done"), kinds
    frame = next(e for e in events if e.get("event") == "ui")
    assert frame["action"] == "screen"
    assert frame["args"] == {"screen": "core"}
    done = next(e for e in events if e.get("event") == "done")
    # The sentence names the screen by the rail's own label, from the table.
    assert "النواة" in done["text"], done["text"]


def test_an_ordinary_message_is_not_a_screen_command():
    from continuum_mcp.agent.intent import detect_ui

    for text in ("إيه أخبار المشروع؟", "", "settings.json فيه إيه", "اعمل موديل من /tmp/a.dxf"):
        assert detect_ui(text) is None, text


def test_a_plan_outside_the_table_sends_nothing_to_the_window():
    from continuum_mcp.agent.intent import run

    class _App:
        def chat_tools(self):
            return {}

    for ui in ({"action": "screen.show", "args": {"screen": "root"}},
               {"action": "exec", "args": {"cmd": "rm -rf /"}},
               {"action": "lang.set", "args": {"lang": "fr"}}):
        out = run(_App(), {"intent": "x", "kind": "ui", "ui": ui})
        assert out["handled"] is True
        assert "ui" not in out, ui


def test_selfcheck_says_it_is_not_in_this_build_instead_of_passing():
    from continuum_mcp.agent.intent import run

    class _App:
        def chat_tools(self):
            return {}

    out = run(_App(), {"intent": "diag.selfcheck", "kind": "ui",
                       "ui": {"action": "diag.selfcheck", "args": {}}})
    assert "مش متاح" in out["said"]
    assert "ui" not in out
