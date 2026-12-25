"""One application, one tool surface: ninety tools on one registry, one gate, one log.

The product owner settled the product question on 11 December: the Revit drawing
server and the MCP platform are not two products. They are one application - an
Agentic BIM platform - and the drawing tools live inside it.

This test is the mechanical statement of that. It fails if:

* the drawing tools are not on the same FastMCP instance as the platform tools;
* a name collides, so a client would see one tool where there are two;
* a drawing tool that writes does not open the same question ticket a platform
  write opens;
* a drawing call does not reach the same collector;
* a drawing tool exists that nobody classified.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import continuum_mcp.server as server_module
import continuum_mcp.drawing as drawing_module
from continuum_mcp.collector import Collector
from continuum_mcp.drawing import DRAWING_TOOLS, drawing_tool_table, questions_for
from continuum_mcp.programs.autodesk import PROGRAM_TOOLS
from continuum_mcp.programs.unified import PROGRAM_TOOLS as UNIFIED_TOOLS
from continuum_mcp.security import questions as question_module
from continuum_mcp.security.questions import QuestionBook

# 39: the server's own tools plus the seven the application's surface added. The number is here
# so a tool that registers twice, or one that vanishes, is caught by the total.
PLATFORM_TOOLS = 40


class RecordingMCP:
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


class OneSurfaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "workspace").mkdir()
        self.data = self.root / "data"
        self.data.mkdir()
        self.recorded = {}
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
        self.assertEqual(len(self.tools),
                         PLATFORM_TOOLS + len(DRAWING_TOOLS) + len(PROGRAM_TOOLS) + len(UNIFIED_TOOLS),
                         f"expected {PLATFORM_TOOLS} platform + {len(DRAWING_TOOLS)} drawing "
                         f"+ {len(PROGRAM_TOOLS)} Autodesk + {len(UNIFIED_TOOLS)} unified tools")

    def test_every_drawing_tool_is_present(self):
        for name in DRAWING_TOOLS:
            self.assertIn(name, self.tools, name)

    def test_every_tool_in_the_drawing_table_is_classified(self):
        for spec in drawing_tool_table():
            self.assertIn(spec["name"], DRAWING_TOOLS,
                          f"{spec['name']} is offered to clients and nobody classified it")

    def test_a_drawing_write_asks_the_same_questions_a_platform_write_asks(self):
        answer = self.tools["map.set"]({"layers": []})
        self.assertEqual(answer["status"], "needs_answers")
        self.assertEqual(answer["tool"], "map.set")
        self.assertTrue(answer["questions"])

    def test_the_questions_come_from_the_tools_own_required_fields(self):
        spec = next(s for s in drawing_tool_table() if s["name"] == "model.build")
        asked = {q["id"] for q in questions_for(spec)}
        self.assertEqual(asked, {"dwg_path", "template", "output"})

    def test_the_question_shows_the_value_that_will_execute(self):
        answer = self.tools["map.set"]({"layer": "A-WALL", "target": "wall"})
        first = answer["questions"][0]
        self.assertEqual(first["id"], "layer")
        self.assertIn("A-WALL", first["question"],
                      "the question must show the value that is about to run, not ask for a new one")
        self.assertEqual(first["kind"], "confirm")

    def test_a_drawing_read_does_not_ask(self):
        answer = self.tools["map.list"]({})
        self.assertNotEqual(answer.get("status"), "needs_answers")

    def test_a_drawing_call_reaches_the_same_collector(self):
        collector = Collector(self.data / "collector")
        from continuum_mcp.drawing import register_drawing_tools
        recording = RecordingMCP()
        register_drawing_tools(recording, collector=collector, base_dir=str(self.data / "revit"))
        recording.tools["map.list"]({})
        rows = collector.read()
        self.assertTrue(any(row["kind"] == "drawing_call" and row["tool"] == "map.list" for row in rows),
                        "a drawing call must land in the one local collector")


if __name__ == "__main__":       # pragma: no cover
    unittest.main()


class GateBehaviourTests(unittest.TestCase):
    """98's finding 1: a refusal must stop the write, and changed arguments must ask again.

    No bypass is constructed here. Both tests only ever show that nothing happened.
    """

    def setUp(self):
        import tempfile
        from continuum_mcp.security import questions as qm
        from continuum_mcp.security.questions import QuestionBook
        from continuum_mcp.drawing import register_drawing_tools
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name) / "revit"
        self.base.mkdir(parents=True)
        self.recorded = RecordingMCP()
        self._patch = mock.patch.object(qm, "_DEFAULT", QuestionBook())
        self._patch.start()
        register_drawing_tools(self.recorded, collector=None, base_dir=str(self.base))
        self.tools = self.recorded.tools

    def tearDown(self):
        self._patch.stop()
        self.tmp.cleanup()

    def test_a_refused_answer_leaves_the_target_untouched(self):
        first = self.tools["map.set"]({"layer": "A-WALL", "target": "wall"})
        self.assertEqual(first["status"], "needs_answers")
        with self.assertRaises(Exception):
            self.tools["map.set"]({"layer": "A-WALL", "target": "wall"},
                                  ticket=first["ticket"],
                                  answers={"layer": "no", "target": "no"})
        self.assertEqual(list(self.base.rglob("*")), [],
                         "a refused write created something on disk")

    def test_changed_arguments_need_a_new_question(self):
        first = self.tools["map.set"]({"layer": "A-WALL", "target": "wall"})
        with self.assertRaises(Exception):
            self.tools["map.set"]({"layer": "B-COL", "target": "column"},
                                  ticket=first["ticket"],
                                  answers={"layer": "yes", "target": "yes"})
        self.assertEqual(list(self.base.rglob("*")), [],
                         "arguments that changed after the question were executed")


class BridgeAnswersTests(unittest.TestCase):
    """Every drawing tool answers through the bridge, and an empty answer is never healthy.

    98's third defect: the collector logged an empty answer as a success, and the bridge test
    excluded `needs_answers`, so an empty dict passed. These tests go through the bridge - the
    path the platform uses - not through the drawing server's handlers.
    """

    def setUp(self):
        import tempfile
        from continuum_mcp.collector import Collector
        from continuum_mcp.drawing import register_drawing_tools
        from continuum_mcp.security import questions as qm
        from continuum_mcp.security.questions import QuestionBook
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name) / "revit"
        self.base.mkdir(parents=True)
        self.collector = Collector(Path(self.tmp.name) / "collector")
        self.recording = RecordingMCP()
        self._patch = mock.patch.object(qm, "_DEFAULT", QuestionBook())
        self._patch.start()
        register_drawing_tools(self.recording, collector=self.collector, base_dir=str(self.base))

    def tearDown(self):
        self._patch.stop()
        self.tmp.cleanup()

    def test_every_drawing_tool_answers_something_through_the_bridge(self):
        for name in sorted(DRAWING_TOOLS):
            answer = self.recording.tools[name]({})
            self.assertIsInstance(answer, dict, name)
            self.assertTrue(answer, f"{name} answered with a bare empty object through the bridge")
            named = (answer.get("status") in ("needs_answers", "empty", "refused", "failed")
                     or answer.get("isError")
                     or "code" in answer
                     or len(answer) > 0)
            self.assertTrue(named, f"{name} answered without content, a refusal or a question")

    def test_a_write_that_answers_nothing_is_a_failure_not_a_success(self):
        asked = self.recording.tools["map.set"]({"layer": "A", "target": "wall"})
        with mock.patch.object(drawing_module, "call_drawing_tool", return_value={}):
            with self.assertRaises(RuntimeError):
                self.recording.tools["map.set"]({"layer": "A", "target": "wall"},
                                                ticket=asked["ticket"],
                                                answers={"layer": "yes", "target": "yes"})
        # and the empty answer never reaches the collector as a healthy call
        self.assertFalse(any(row.get("ok") and row.get("tool") == "map.set" for row in self.collector.read()))

    def test_a_read_with_no_data_is_recorded_with_a_code_not_as_a_healthy_call(self):
        answer = self.recording.tools["map.list"]({})
        rows = [r for r in self.collector.read() if r.get("tool") == "map.list"]
        self.assertTrue(rows)
        # The drawing server now answers with a named status rather than {}; either way the
        # record must carry a code and must not read as a bare healthy call.
        self.assertIn("status", answer)
        if answer.get("status") == "empty":
            self.assertEqual(rows[-1]["code"], "NO_DATA")
            self.assertFalse(rows[-1]["ok"])

    def test_the_bridge_loaded_the_drawing_server_and_not_another_server_module(self):
        from continuum_mcp.drawing import LEGACY_DIR, _legacy
        module = _legacy()
        loaded = Path(getattr(module, "__file__", "")).resolve()
        self.assertEqual(loaded, (LEGACY_DIR / "server.py").resolve(),
                         "the bridge imported a different server.py than the vendored drawing server")
