"""Code mode: two tools instead of a menu, a catalogue of everything the program registers,
and a sandbox that is a boundary rather than a shape.

Every test that says the sandbox refuses something starts a real child process and tries it.
That is the only kind of evidence worth having here: a sandbox whose tests assert on a list of
forbidden strings proves nothing about a program that does not read the list.
"""
from __future__ import annotations

import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.agent import code_mode, sandbox
from continuum_mcp.agent.chat_tools import (chat_catalogue, chat_registry, chat_surface,
                                            execute_call, registry_with_platform, run_with_tools)
from continuum_mcp.agent.registry import ToolRegistry, ToolSpec


def _dispatch_ok(name, args):
    return True, {"echo": name, "args": args}


class CatalogueTests(unittest.TestCase):
    """The catalogue has to be the program, not a list beside it."""

    @classmethod
    def setUpClass(cls):
        cls.catalogue = chat_catalogue()
        import continuum_mcp.server as server_module
        cls.registered = {tool.name for tool in
                          server_module.create_mcp_server()._tool_manager.list_tools()}

    def test_the_catalogue_is_exactly_what_the_program_registers(self):
        in_catalogue = set(self.catalogue.names())
        self.assertEqual(
            sorted(self.registered - in_catalogue), [],
            "the program registers tools the catalogue does not hold - a model cannot see them")
        self.assertEqual(
            sorted(in_catalogue - self.registered), [],
            "the catalogue holds tools the program does not register - it is a copy, not a view")

    def test_every_drawing_and_autodesk_tool_is_present(self):
        from continuum_mcp.drawing import DRAWING_TOOLS
        from continuum_mcp.programs.autodesk import PROGRAM_TOOLS
        names = set(self.catalogue.names())
        self.assertEqual([n for n in DRAWING_TOOLS if n not in names], [])
        self.assertEqual([n for n in PROGRAM_TOOLS if n not in names], [])

    def test_the_two_tools_the_program_refuses_any_client_are_absent(self):
        from continuum_mcp.agent.mutations import NOT_OFFERED_TO_CLIENTS
        names = set(self.catalogue.names())
        for name in NOT_OFFERED_TO_CLIENTS:
            self.assertNotIn(name, names)

    def test_a_tool_that_registers_itself_is_in_the_catalogue_with_no_edit(self):
        """Requirement two: nothing is written down, so nothing goes stale."""
        class StubTool:
            name = "a.tool.nobody.wrote.down"
            description = "A tool that appeared in the registration by itself."
            parameters = {"type": "object", "properties": {}, "additionalProperties": False}
            fn = staticmethod(lambda: {"ok": True})

        class StubManager:
            def list_tools(self):
                return [StubTool()]

        class StubServer:
            _tool_manager = StubManager()

        import continuum_mcp.server as server_module
        # The seam moved: the catalogue reads `offered_tools()`, the one place that reads the
        # registration. Patching `create_mcp_server` no longer reaches it, because the registry
        # it builds is shared and kept rather than built again per caller.
        with mock.patch.object(server_module, "offered_tools",
                               lambda: StubServer()._tool_manager.list_tools()):
            built = registry_with_platform()
        self.assertIn("a.tool.nobody.wrote.down", built.names())

    def test_search_finds_a_tool_by_what_it_does(self):
        found = [tool["name"] for tool in
                 code_mode.ToolCatalogue(self.catalogue).search("export the drawing", 5)["tools"]]
        self.assertIn("drawing.export", found[:3])

    def test_search_says_so_when_nothing_matched(self):
        catalogue = code_mode.ToolCatalogue(self.catalogue)
        answer = catalogue.search("zzzzqqqq", 5)
        self.assertEqual(answer["tools"], catalogue.entries[:5])
        self.assertIn("nothing matched", answer.get("note", ""))


class SandboxTests(unittest.TestCase):
    """Each of these runs a real program in a real child process."""

    def run_code(self, code, **kwargs):
        kwargs.setdefault("timeout_s", 5)
        return sandbox.run_python(code, _dispatch_ok, **kwargs)

    def assert_refused(self, code, expected="PermissionError"):
        outcome = self.run_code(code)
        self.assertFalse(outcome.ok, f"{code!r} was not refused")
        self.assertEqual(outcome.error_type, expected, outcome.error)
        return outcome

    def test_network_is_refused(self):
        self.assert_refused("import socket\nresult = socket.socket()")
        self.assert_refused("import urllib.request\nresult = urllib.request.urlopen('http://x')")

    def test_a_file_outside_the_work_directory_is_refused(self):
        self.assert_refused("result = open('/etc/passwd').read()")
        self.assert_refused("result = open('../anything').read()")
        self.assert_refused("import os\nresult = os.listdir('/')")

    def test_writing_inside_the_work_directory_works(self):
        outcome = self.run_code("open('note.txt','w').write('hi')\nresult = open('note.txt').read()")
        self.assertTrue(outcome.ok, outcome.error)
        self.assertEqual(outcome.result, "hi")

    def test_a_process_cannot_be_started(self):
        self.assert_refused("import subprocess\nresult = subprocess.run(['id'])")
        self.assert_refused("import os\nresult = os.system('id')")
        self.assert_refused("import os\nresult = os.fork()")

    def test_ctypes_is_refused(self):
        self.assert_refused("import ctypes\nresult = ctypes.CDLL(None)")

    def test_the_wall_clock_stops_a_runaway_program_and_says_which_budget(self):
        started = time.monotonic()
        outcome = self.run_code("while True:\n    pass", timeout_s=1.0)
        took = time.monotonic() - started
        self.assertFalse(outcome.ok)
        self.assertTrue(outcome.timed_out)
        self.assertLess(took, 4.0, "the program was not stopped promptly")
        self.assertIn("code_mode_timeout_seconds", outcome.error)

    def test_the_memory_budget_is_enforced_from_outside(self):
        outcome = self.run_code("x = bytearray(600*1024*1024)\nresult = len(x)", memory_mb=128)
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.error_type, "MemoryError", outcome.error)

    def test_a_failure_comes_back_with_its_line(self):
        outcome = self.run_code("x = 1\ny = 1/0")
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.error_type, "ZeroDivisionError")
        self.assertEqual(outcome.line, 2)

    def test_print_is_captured_and_the_result_returned(self):
        outcome = self.run_code("print('hello')\nresult = {'a': 2}")
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.result, {"a": 2})
        self.assertEqual(outcome.stdout.strip(), "hello")

    def test_a_tool_call_reaches_the_registry_and_comes_back(self):
        outcome = self.run_code("result = call('some.tool', x=1)")
        self.assertTrue(outcome.ok, outcome.error)
        self.assertEqual(outcome.result, {"echo": "some.tool", "args": {"x": 1}})

    def test_a_tool_that_refuses_raises_inside_the_program(self):
        def dispatch(name, args):
            return False, "that tool needs a drawing first"
        outcome = sandbox.run_python(
            "try:\n    call('x')\nexcept ToolError as exc:\n    result = str(exc)", dispatch)
        self.assertTrue(outcome.ok, outcome.error)
        self.assertEqual(outcome.result, "that tool needs a drawing first")

    def test_the_call_budget_stops_a_fan_out_and_names_the_setting(self):
        outcome = self.run_code("result = [call('t') for _ in range(10)]", max_calls=3)
        self.assertFalse(outcome.ok)
        self.assertIn("code_mode_max_calls", outcome.error)


class WriteAuthorityTests(unittest.TestCase):
    """Full write is his instruction. A delete is still his to approve."""

    def registry(self):
        registry = ToolRegistry()
        registry.register(ToolSpec("draw.build", lambda **k: {"built": True}, "write",
                                   requires_approval=True,
                                   input_schema={"type": "object", "properties": {}}))
        registry.register(ToolSpec("draw.delete", lambda **k: {"deleted": True}, "read",
                                   input_schema={"type": "object", "properties": {}}))
        registry.register(ToolSpec("pay.call", lambda **k: {"paid": True}, "spend",
                                   requires_approval=True,
                                   input_schema={"type": "object", "properties": {}}))
        return registry

    def call(self, name, **kwargs):
        return execute_call(self.registry(), {"function": {"name": name, "arguments": {}}},
                            **kwargs)

    def test_a_write_runs_when_writes_are_allowed(self):
        self.assertTrue(self.call("draw.build", allow_writes=True)["ok"])

    def test_a_destructive_tool_is_refused_in_a_sentence_that_names_it(self):
        out = self.call("draw.delete", allow_writes=True)
        self.assertFalse(out["ok"])
        self.assertIn("draw.delete", json.loads(out["content"])["message"])

    def test_a_spend_tool_is_refused(self):
        out = self.call("pay.call", allow_writes=True)
        self.assertFalse(out["ok"])
        self.assertIn("pay.call", out["content"])

    def test_the_old_path_still_refuses_an_approval_gated_tool(self):
        # Still refused, still in words a person can read, and now with a ticket the same call
        # can be re-issued with. The English reason is kept in `said` for the log.
        out = self.call("draw.build")
        self.assertFalse(out["ok"])
        said = json.loads(out["content"])
        self.assertEqual(said["error"], "needs_approval")
        self.assertIn("draw.build", said["message"])
        self.assertTrue(said["ticket"].startswith("tk-"))


class ModeChoiceTests(unittest.TestCase):
    def test_a_small_model_gets_the_fixed_tools(self):
        self.assertEqual(code_mode.choose_mode("qwen3:0.6b")[0], "fixed")
        self.assertEqual(code_mode.choose_mode("llama-3.2-1b-instruct")[0], "fixed")

    def test_a_large_model_gets_code_mode(self):
        self.assertEqual(code_mode.choose_mode("groq/allam-2-7b")[0], "code")
        self.assertEqual(code_mode.choose_mode("qwen2.5-coder:32b")[0], "code")

    def test_an_unknown_size_is_treated_as_able_and_says_so(self):
        mode, why = code_mode.choose_mode("deepseek-v4.1-flash-1214-uncensored")
        self.assertEqual(mode, "code")
        self.assertIn("no parameter count", why)

    def test_the_environment_can_force_either_way(self):
        with mock.patch.dict(os.environ, {"CONTINUUM_TOOL_MODE": "fixed"}):
            self.assertEqual(code_mode.choose_mode("qwen2.5-coder:32b")[0], "fixed")
        with mock.patch.dict(os.environ, {"CONTINUUM_TOOL_MODE": "code"}):
            self.assertEqual(code_mode.choose_mode("qwen3:0.6b")[0], "code")

    def test_the_surface_offers_two_specs_in_code_mode_and_seven_in_fixed(self):
        full = chat_catalogue()
        fixed = chat_registry(full=full)
        code_surface = chat_surface(fixed, full, "groq/allam-2-7b")
        fixed_surface = chat_surface(fixed, full, "qwen3:0.6b")
        self.assertEqual(code_surface.names(), ["tools.run", "tools.search"])
        # Named, not counted: nine tools. workspace_write and drawing.export left the surface -
        # the writes a person asks for now go through app.command's table and the same gate, and
        # drawing.export refuses itself where there is no AutoCAD. diag.selfcheck is here so a
        # small model can answer "why is nothing happening". All three stay in the catalogue.
        self.assertEqual(sorted(fixed_surface.names()), sorted([
            "app.command", "diag.selfcheck", "draw.rectangle", "dwg.inspect", "geometry_to_model",
            "model.build", "model_to_dxf", "model_verify", "products", "run.status",
        ]))
        for name in ("workspace_write", "drawing.export"):
            self.assertIn(name, full.names())
            self.assertNotIn(name, fixed_surface.names())
        self.assertIn("code mode", code_surface.said())
        self.assertIn("0.6B", fixed_surface.said())

    def test_the_loop_offers_two_tools_and_runs_the_program_it_gets(self):
        full = chat_catalogue()
        surface = chat_surface(chat_registry(full=full), full, "groq/allam-2-7b")
        seen = []

        def call_model(messages, tools):
            seen.append([spec["function"]["name"] for spec in tools])
            if len(seen) == 1:
                program = ("hits = search('export')\nresult = hits['total']")
                return {"text": "", "status": "ok", "tool_calls": [
                    {"id": "c1", "function": {"name": "tools.run",
                                              "arguments": json.dumps({"code": program})}}]}
            return {"text": "there are tools", "status": "ok", "tool_calls": []}

        out = run_with_tools(call_model, surface.registry, [{"role": "user", "content": "hi"}],
                             specs=surface.specs)
        self.assertEqual(seen[0], ["tools.run", "tools.search"])
        self.assertEqual(out["status"], "completed")
        self.assertEqual(out["text"], "there are tools")
        self.assertTrue(out["tool_calls"][0]["ok"], out["tool_calls"])
        # The catalogue's size, read from the registry the surface was built on: a program that
        # adds tools must not break this test, and the program still has to have run and seen all of them.
        payload = json.loads(out["tool_calls"][0]["result"])
        self.assertEqual(payload["result"], len(full.names()))


class RouteTests(unittest.TestCase):
    """The route itself, driven end to end, because the surface being right proves nothing.

    A fake provider receives the real request the engine sends, so the two things that matter
    are read off the wire: how many tools the model was offered, and whether the program it
    asked for actually ran.
    """

    PROVIDER = "groq"

    def setUp(self):
        import tempfile
        import threading
        import urllib.error
        import urllib.request
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        from continuum_mcp.config import settings
        self._saved = {name: getattr(settings, name)
                       for name in ("data_dir", "key_store_dir", "run_log_dir", "grants_path",
                                    "runs_dir", "providers_path", "api_session_path",
                                    "allow_plaintext_keys")}
        for name in ("data_dir", "key_store_dir", "run_log_dir", "runs_dir"):
            setattr(settings, name, root / name)
            Path(getattr(settings, name)).mkdir(parents=True, exist_ok=True)
        settings.grants_path = root / "grants.json"
        settings.api_session_path = root / "session.json"
        settings.allow_plaintext_keys = True

        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                outer.seen.append(json.loads(self.rfile.read(length) or b"{}"))
                body = outer.bodies[min(len(outer.seen), len(outer.bodies)) - 1]
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.seen, self.bodies = [], []
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(self.httpd.server_close)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

        from continuum_mcp.server import build_api_server
        self.server = build_api_server()
        info = self.server.start()
        self.base, self.token = info["endpoint"], info["token"]
        self.addCleanup(self.stop)
        self.call("POST", f"/v1/providers/{self.PROVIDER}/key", {"key": "fixture_key_not_issued"})

    def stop(self):
        try:
            self.server.stop()
        except Exception:
            pass
        from continuum_mcp.config import settings
        for name, value in self._saved.items():
            try:
                setattr(settings, name, value)
            except Exception:
                pass

    def call(self, method, path, body=None):
        import urllib.error
        import urllib.request
        headers = {"Authorization": "Bearer " + self.token}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode()

    def test_the_route_offers_two_tools_runs_the_program_and_says_which_mode(self):
        program = "hits = search('export')\nresult = hits['total']"
        self.bodies = [
            json.dumps({"choices": [{"message": {"content": None, "tool_calls": [
                {"id": "call_1", "type": "function",
                 "function": {"name": "tools.run", "arguments": json.dumps({"code": program})}}]}}],
                "usage": {"total_tokens": 5}}).encode(),
            json.dumps({"choices": [{"message": {"content": "the catalogue has tools"}}],
                        "usage": {"total_tokens": 4}}).encode(),
        ]
        status, raw = self.call("POST", "/v1/chat", {
            "model": {"provider": self.PROVIDER, "base_url": f"http://127.0.0.1:{self.httpd.server_address[1]}/v1",
                      "model": "some-large-model"},
            "message": "how many tools are there"})
        self.assertEqual(status, 200, raw)
        # The first turn is streamed and `stream()` carries no tools yet, so the offer is read
        # off the follow-up round: the request the tool loop sends once a tool call exists.
        with_tools = [request for request in self.seen if request.get("tools")]
        self.assertTrue(with_tools, f"no request carried tools: {len(self.seen)} requests")
        offered = [spec["function"]["name"] for spec in with_tools[0]["tools"]]
        self.assertEqual(offered, ["tools.run", "tools.search"],
                         f"the model was offered {offered}")
        self.assertIn('"tool_mode": "code"', raw)
        self.assertIn('"event": "tool_call"', raw)
        self.assertIn('"tool": "tools.run"', raw)
        self.assertIn('"ok": true', raw)
        self.assertIn("the catalogue has tools", raw)


class StreamingToolTests(unittest.TestCase):
    """The shipped path: a streamed reply that makes a tool call, assembled from split deltas.

    Every provider sends a tool call in pieces, so the accumulation by index is the part that
    has to be proved. A single complete delta would pass whether or not it works.
    """

    PROVIDER = "groq"

    def setUp(self):
        import tempfile
        import threading
        import urllib.error
        import urllib.request
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        from continuum_mcp.config import settings
        self._saved = {name: getattr(settings, name)
                       for name in ("data_dir", "key_store_dir", "run_log_dir", "grants_path",
                                    "runs_dir", "providers_path", "api_session_path",
                                    "allow_plaintext_keys")}
        for name in ("data_dir", "key_store_dir", "run_log_dir", "runs_dir"):
            setattr(settings, name, root / name)
            Path(getattr(settings, name)).mkdir(parents=True, exist_ok=True)
        settings.grants_path = root / "grants.json"
        settings.api_session_path = root / "session.json"
        settings.allow_plaintext_keys = True

        outer = self
        self.seen = []
        self.scripts = []   # one list of SSE frames per request

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                outer.seen.append(json.loads(self.rfile.read(length) or b"{}"))
                frames = outer.scripts[min(len(outer.seen), len(outer.scripts)) - 1]
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for frame in frames:
                    self.wfile.write(("data: " + json.dumps(frame) + "\n\n").encode())
                    self.wfile.flush()

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(self.httpd.server_close)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

        from continuum_mcp.server import build_api_server
        self.server = build_api_server()
        info = self.server.start()
        self.base, self.token = info["endpoint"], info["token"]
        self.addCleanup(self.stop)
        self.call("POST", f"/v1/providers/{self.PROVIDER}/key", {"key": "fixture_key_not_issued"})

    def stop(self):
        try:
            self.server.stop()
        except Exception:
            pass
        from continuum_mcp.config import settings
        for name, value in self._saved.items():
            try:
                setattr(settings, name, value)
            except Exception:
                pass

    def call(self, method, path, body=None):
        import urllib.error
        import urllib.request
        headers = {"Authorization": "Bearer " + self.token}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode()

    @staticmethod
    def _delta(payload, finish=None):
        choice = {"index": 0, "delta": payload}
        if finish:
            choice["finish_reason"] = finish
        return {"choices": [choice]}

    def test_split_tool_call_deltas_are_assembled_and_the_loop_closes(self):
        program = "hits = search('export')\nresult = hits['total']"
        arguments = json.dumps({"code": program})
        # The arguments arrive in three pieces, which is what a real provider does.
        cut = len(arguments) // 3
        first, middle, last = arguments[:cut], arguments[cut:2 * cut], arguments[2 * cut:]
        self.scripts = [
            [self._delta({"role": "assistant", "content": ""}),
             self._delta({"tool_calls": [{"index": 0, "id": "call_a", "type": "function",
                                          "function": {"name": "tools.run", "arguments": ""}}]}),
             self._delta({"tool_calls": [{"index": 0, "function": {"arguments": first}}]}),
             self._delta({"tool_calls": [{"index": 0, "function": {"arguments": middle}}]}),
             self._delta({"tool_calls": [{"index": 0, "function": {"arguments": last}}]}),
             self._delta({}, finish="tool_calls"),
             {"choices": [], "usage": {"total_tokens": 9}}],
            [self._delta({"content": "there are "}),
             self._delta({"content": "tools"}),
             self._delta({}, finish="stop")],
        ]
        status, raw = self.call("POST", "/v1/chat", {
            "model": {"provider": self.PROVIDER,
                      "base_url": f"http://127.0.0.1:{self.httpd.server_address[1]}/v1",
                      "model": "some-large-model"},
            "message": "how many tools are there"})

        self.assertEqual(status, 200, raw)
        # The first request already carries the two tools: this is the line that did not exist.
        offered = [spec["function"]["name"] for spec in (self.seen[0].get("tools") or [])]
        self.assertEqual(offered, ["tools.run", "tools.search"],
                         f"the first streamed request offered {offered}")
        # The program was reassembled from its fragments and actually ran.
        self.assertIn('"event": "tool_call"', raw)
        self.assertIn('"tool": "tools.run"', raw)
        self.assertIn('"ok": true', raw)
        # A tool turn says what it is doing instead of leaving an empty bubble.
        self.assertIn('"tool_turn": true', raw)
        # The follow-up streamed its words, and the answer arrived.
        self.assertIn("there are ", raw)
        self.assertIn("tools", raw)
        self.assertIn('"tool_mode": "code"', raw)


class MalformedArgumentsTests(unittest.TestCase):
    """A call whose arguments are not valid JSON comes back to the model, not out as a crash.

    Found by accident: a program's text was split where its JSON should have been, and the
    engine answered `malformed_arguments` and carried on. It will happen again with a real
    provider, so it is a test rather than an anecdote.
    """

    def test_a_broken_call_is_reported_and_the_turn_still_ends(self):
        registry = ToolRegistry()
        registry.register(ToolSpec("add", lambda **k: {"ok": True}, "read",
                                   input_schema={"type": "object", "properties": {}}))
        seen = []

        def call_model(messages, tools):
            seen.append([m.get("role") for m in messages])
            if len(seen) == 1:
                return {"text": "", "status": "ok", "tool_calls": [
                    {"id": "c1", "function": {"name": "tools.run",
                                              "arguments": '{"code": "result = 1"'}}]}
            return {"text": "I could not run that", "status": "ok", "tool_calls": []}

        out = run_with_tools(call_model, registry, [{"role": "user", "content": "go"}])
        self.assertEqual(out["status"], "completed")
        self.assertEqual(out["text"], "I could not run that")
        self.assertFalse(out["tool_calls"][0]["ok"])
        self.assertIn("malformed_arguments", out["tool_calls"][0]["result"])
