"""The Autodesk program is inside the application, on its one tool surface.

The product owner's instruction on 11 December: "سيرفر رسم الريفت ومنصة ال MCP لازم يكونوا
جوا التطبيق" - the drawing server and the MCP platform are one application. The Autodesk
tool set is the third piece of the same sentence: forty tools that used to be a standalone
server and are now `continuum_mcp.programs.autodesk`.

This file is the mechanical statement of that, the same way `test_one_tool_surface.py` is
for the drawing server. It fails if:

* the forty tools are not on the same FastMCP instance as the platform's thirty;
* a name collides, so a client would see one tool where there are two;
* a tool that writes does not open the same question ticket a platform write opens;
* an Autodesk call does not reach the same collector;
* a tool exists that nobody classified as reading or writing;
* the compatibility package `autodesk_mcp` is a second copy of the code rather than the
  same modules under another name.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import continuum_mcp.server as server_module
from continuum_mcp.collector import Collector
from continuum_mcp.drawing import DRAWING_TOOLS
from continuum_mcp.programs.autodesk import (AUTODESK_TOOLS, PROGRAM_TOOLS,
                                             autodesk_tool_table, questions_for,
                                             register_autodesk_tools)
from continuum_mcp.security import questions as question_module
from continuum_mcp.security.questions import QuestionBook

PLATFORM_TOOLS = 31

#: Two parallel walls of a 5 x 4 m room, the shape the program's own suite uses.
ROOM = [
    {"type": "LINE", "layer": "A-WALL", "pts": [[0, 0], [5000, 0]]},
    {"type": "LINE", "layer": "A-WALL", "pts": [[0, 200], [5000, 200]]},
]


class RecordingMCP:
    """The smallest thing `create_mcp_server` needs: a tool surface that records names."""

    def __init__(self, *a, **k):
        self.tools, self.prompts, self.resources = {}, {}, {}

    def tool(self, name=None, description=None):
        def decorate(fn):
            key = name or fn.__name__
            if key in self.tools:
                raise AssertionError(f"duplicate tool name {key!r}: one surface cannot hold two tools with one name")
            self.tools[key] = fn
            return fn
        return decorate

    def prompt(self, name=None, description=None):
        def decorate(fn):
            self.prompts[name or fn.__name__] = fn
            return fn
        return decorate

    def resource(self, uri, **k):
        def decorate(fn):
            self.resources[uri] = fn
            return fn
        return decorate


class ProgramOnOneSurfaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "workspace").mkdir()
        self.data = self.root / "data"
        self.data.mkdir()
        self.mcp = RecordingMCP()

        def factory(*a, **k):
            return self.mcp

        self._patches = [
            mock.patch.object(server_module, "FastMCP", factory),
            mock.patch.object(server_module, "Context", type("Context", (), {})),
            mock.patch.object(server_module.settings, "workspace_roots", str(self.root / "workspace")),
            mock.patch.object(server_module.settings, "data_dir", self.data),
            mock.patch.object(question_module, "_DEFAULT", QuestionBook()),
        ]
        for patch in self._patches:
            patch.start()
        server_module.create_mcp_server()
        self.tools = self.mcp.tools

    def tearDown(self):
        for patch in reversed(self._patches):
            patch.stop()
        self.tmp.cleanup()

    def test_ninety_tools_on_one_registry_with_no_collision(self):
        self.assertEqual(len(self.tools), PLATFORM_TOOLS + len(DRAWING_TOOLS) + len(PROGRAM_TOOLS),
                         f"expected {PLATFORM_TOOLS} platform + {len(DRAWING_TOOLS)} drawing + "
                         f"{len(PROGRAM_TOOLS)} Autodesk tools")

    def test_every_autodesk_tool_is_present(self):
        for name in PROGRAM_TOOLS:
            self.assertIn(name, self.tools, name)

    def test_no_autodesk_name_collides_with_the_drawing_server(self):
        self.assertEqual(set(PROGRAM_TOOLS) & set(DRAWING_TOOLS), set())

    def test_the_program_is_thirty_eight_tools(self):
        # Two tools were removed on purpose: the raw-command dispatcher and the script runner.
        # Both handed a caller arbitrary code execution on the person's desktop behind a ticket
        # the caller answered itself, which is not approval. A test that pins the count is what
        # makes their return a decision rather than a drift.
        self.assertEqual(len(PROGRAM_TOOLS), 38)

    def test_every_tool_is_classified_as_reading_or_writing(self):
        self.assertEqual(set(AUTODESK_TOOLS), set(PROGRAM_TOOLS))
        for name, kind in AUTODESK_TOOLS.items():
            self.assertIn(kind, ("read", "mutate"), name)

    def test_the_programs_own_write_table_is_a_subset_of_the_asking_set(self):
        """A tool the program itself audits as a write cannot be classified as a read here."""
        from continuum_mcp.programs.autodesk.tools import server as program

        asking = {name for name, kind in AUTODESK_TOOLS.items() if kind == "mutate"}
        self.assertLessEqual(set(program.mcp.audit_tools), asking)

    def _granted(self):
        """A key that allows this write, as the local grant command would write it."""
        import tempfile
        from continuum_mcp.programs.autodesk import gate
        home = tempfile.mkdtemp(prefix="autodesk-grant-")
        gate.plan_gate().write_key(home, ["geometry_to_model"], targets=["*"])
        return home

    @staticmethod
    def _plan(tool="geometry_to_model"):
        return {"plan_version": 1, "plan_id": "plan-1",
                "steps": [{"id": 1, "command": tool, "target": "", "args": {}}]}

    def test_a_write_with_no_plan_is_refused_before_it_asks_anything(self):
        answer = self.tools["geometry_to_model"](entities=ROOM)
        self.assertEqual(answer["status"], "refused")
        self.assertEqual(answer["code"], "NO_PLAN", answer)

    def test_a_write_asks_the_same_questions_a_platform_write_asks(self):
        from continuum_mcp.programs.autodesk import gate
        previous, gate.HOME = gate.HOME, self._granted()
        try:
            answer = self.tools["geometry_to_model"](entities=ROOM, plan=self._plan())
        finally:
            gate.HOME = previous
        self.assertEqual(answer["status"], "needs_answers", answer)
        self.assertEqual(answer["tool"], "geometry_to_model")
        self.assertTrue(answer["questions"])

    def test_answering_the_question_runs_the_call(self):
        from continuum_mcp.programs.autodesk import gate
        previous, gate.HOME = gate.HOME, self._granted()
        try:
            first = self.tools["geometry_to_model"](entities=ROOM, plan=self._plan())
            result = self.tools["geometry_to_model"](entities=ROOM, plan=self._plan(),
                                                     ticket=first["ticket"],
                                                     answers={"entities": "yes"})
        finally:
            gate.HOME = previous
        self.assertEqual(result["model"]["schema"], "canonical-bim/1")
        self.assertIn("summary", result)

    def test_the_questions_come_from_the_tools_own_required_fields(self):
        spec = next(s for s in autodesk_tool_table() if s["name"] == "csi_lookup")
        asked = {q["id"] for q in questions_for(spec, {"number": "03 30 00"})}
        self.assertEqual(asked, {"number"})
        self.assertIn("03 30 00", questions_for(spec, {"number": "03 30 00"})[0]["question"],
                      "the question must show the value that is about to run")

    def test_a_read_does_not_ask(self):
        answer = self.tools["csi_verify"]()
        self.assertNotEqual(answer.get("status"), "needs_answers")
        self.assertIn("status", answer)

    def test_a_missing_required_argument_is_refused_before_anything_runs(self):
        with self.assertRaises(Exception):
            self.tools["csi_lookup"]()


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.recording = RecordingMCP()
        self.collector = Collector(Path(self.tmp.name) / "collector")
        self._patch = mock.patch.object(question_module, "_DEFAULT", QuestionBook())
        self._patch.start()
        register_autodesk_tools(self.recording, collector=self.collector,
                                home=str(Path(self.tmp.name) / "autodesk"))

    def tearDown(self):
        self._patch.stop()
        self.tmp.cleanup()

    def test_an_autodesk_call_reaches_the_same_collector(self):
        self.recording.tools["csi_verify"]()
        rows = self.collector.read()
        self.assertTrue(any(row["kind"] == "autodesk_call" and row["tool"] == "csi_verify"
                            for row in rows), "an Autodesk call must land in the one local collector")

    def test_a_question_that_was_not_answered_is_not_recorded_as_a_call(self):
        self.recording.tools["geometry_to_model"](entities=ROOM)
        rows = [row for row in self.collector.read() if row.get("tool") == "geometry_to_model"]
        self.assertEqual(rows, [], "nothing ran, so nothing should be logged as having run")

    def test_the_program_keeps_its_lessons_inside_the_application(self):
        import os

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AUTODESK_MCP_HOME", None)
            recording = RecordingMCP()
            register_autodesk_tools(recording, home=str(Path(self.tmp.name) / "app-data" / "autodesk"))
            self.assertEqual(os.environ.get("AUTODESK_MCP_HOME"),
                             str(Path(self.tmp.name) / "app-data" / "autodesk"))


class CompatibilityTests(unittest.TestCase):
    def test_the_old_package_is_the_same_modules_not_a_second_copy(self):
        import autodesk_mcp.server as old_entry
        from continuum_mcp.programs.autodesk.tools import server as program

        self.assertIs(old_entry, program)
        self.assertIs(old_entry.mcp, program.mcp)

    def test_the_csi_data_loaded_is_the_data_inside_the_program(self):
        from continuum_mcp.programs.autodesk.tools import csi

        package = Path(csi.__file__).resolve().parent
        self.assertTrue(str(csi.TREE_FILE).startswith(str(package)))
        self.assertTrue(csi.TREE_FILE.exists())
        self.assertTrue(csi.MAP_FILE.exists())

    def test_the_generated_surface_is_not_stale(self):
        """`surface.py` is generated from the program's table; a stale one is a lie about the tools."""
        from continuum_mcp.programs.autodesk import build_surface

        self.assertEqual(build_surface.render(), build_surface.SURFACE.read_text(encoding="utf-8"),
                         "surface.py does not match the program's tool table: regenerate it with "
                         "python -m continuum_mcp.programs.autodesk.build_surface")

    def test_every_offered_tool_has_readable_source(self):
        """The security tests read each tool's source; a tool built from a string has none."""
        import inspect

        from continuum_mcp.programs.autodesk import surface

        for name in PROGRAM_TOOLS:
            from continuum_mcp.programs.autodesk.gate import function_name

            source = inspect.getsource(getattr(surface, function_name(name)))
            self.assertIn(name, source)

    def test_the_compatibility_entry_point_serves_the_program_and_not_a_second_server(self):
        entry = (Path(__file__).resolve().parents[1] / "autodesk_mcp" / "__main__.py").read_text(encoding="utf-8")
        self.assertIn("continuum_mcp.programs.autodesk.tools.server import main", entry)


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
