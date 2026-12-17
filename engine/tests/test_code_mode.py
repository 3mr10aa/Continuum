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
        with mock.patch.object(server_module, "create_mcp_server", lambda: StubServer()):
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
        out = self.call("draw.build")
        self.assertFalse(out["ok"])
        self.assertIn("ApprovalRequired", out["content"])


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

    def test_the_surface_offers_two_specs_in_code_mode_and_five_in_fixed(self):
        full = chat_catalogue()
        fixed = chat_registry(full=full)
        code_surface = chat_surface(fixed, full, "groq/allam-2-7b")
        fixed_surface = chat_surface(fixed, full, "qwen3:0.6b")
        self.assertEqual(code_surface.names(), ["tools.run", "tools.search"])
        self.assertEqual(len(fixed_surface.names()), 5)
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
        self.assertIn('"result": 89', out["tool_calls"][0]["result"])
