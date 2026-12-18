"""The server carries its own instructions, generated from the registry.

Amr's requirement, 10 December: permanent instructions inside the MCP so every model that
connects is aware of the commands. The protocol delivers them on initialize, so they live in
the `instructions` field - not in a README nobody reads.

Two things this test protects:

* the tool list the instructions are built from matches the tools that actually register, so
  the text cannot go stale when a tool is added or renamed;
* the text says the things a model must know before it calls anything: writes come back as
  questions, automation is the person's setting, and everything is logged locally.
"""

from __future__ import annotations

import ast
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.instructions import MAX_CHARS, build_instructions, group_of
from continuum_mcp.server import _TOOL_NAMES

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "continuum_mcp" / "server.py"


def registered_platform_tools() -> set:
    tree = ast.parse(SERVER.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for decorator in node.decorator_list:
                if isinstance(decorator, ast.Call) and getattr(decorator.func, "attr", "") == "tool":
                    explicit = next((kw.value.value for kw in decorator.keywords
                                     if kw.arg == "name" and isinstance(kw.value, ast.Constant)), None)
                    names.add(explicit or node.name)
    return names


def registered_drawing_tools() -> set:
    from continuum_mcp.drawing import DRAWING_TOOLS
    return set(DRAWING_TOOLS)


class InstructionTests(unittest.TestCase):
    def setUp(self):
        self.text = build_instructions(_TOOL_NAMES)

    def test_the_tool_list_is_exactly_what_registers(self):
        from continuum_mcp.programs.autodesk import AUTODESK_TOOLS
        from continuum_mcp.programs.unified import PROGRAM_TOOLS as UNIFIED_TOOLS
        expected = (registered_platform_tools() | registered_drawing_tools()
                    | set(AUTODESK_TOOLS) | set(UNIFIED_TOOLS))
        self.assertEqual(set(_TOOL_NAMES), expected,
                         "the instructions' tool list and the registered tools have drifted")

    def test_every_tool_lands_in_a_named_group(self):
        for name in _TOOL_NAMES:
            self.assertIn(group_of(name), self.text, f"{name} is in a group the instructions do not name")

    def test_it_states_that_writes_come_back_as_questions(self):
        self.assertIn("needs_answers", self.text)
        self.assertIn("ticket", self.text)
        self.assertIn("refusal", self.text.lower())

    def test_it_states_that_automation_is_the_persons_setting(self):
        self.assertIn("person's setting", self.text)
        self.assertIn("No tool call can grant it", self.text)

    def test_it_names_discover_as_the_cheap_way_to_list_everything(self):
        self.assertIn("`discover`", self.text)

    def test_it_says_where_the_record_lives(self):
        self.assertIn("run_log_read", self.text)
        self.assertIn("/v1/history", self.text)

    def test_it_fits_in_a_prompt_and_carries_no_machine_paths_or_secrets(self):
        self.assertLessEqual(len(self.text), MAX_CHARS)
        for needle in ("/home/", "/Users/", "C:\\\\", "/tmp/", "sk-", "gsk_", "Bearer "):
            self.assertNotIn(needle, self.text, f"the instructions carry {needle!r}")

    def test_it_has_no_unresolved_placeholders(self):
        self.assertFalse(re.search(r"\{[a-z_]+\}|TODO|FIXME", self.text))


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
