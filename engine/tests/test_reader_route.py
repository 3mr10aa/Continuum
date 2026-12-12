"""A route with a reader is a read route: no ticket, and nothing written.

The rule these tests pin is the one that makes "the engine writes nothing" a fact instead of a
claim. On a route where a callable reader answers dwg.inspect, the call must leave no job file, no
run directory and no file anywhere under the base directory - and because it writes nothing, the
ticket gate must not stand in front of it. Without a reader the same tool keeps its ticket, because
there it queues a job and writes a dump.

The gate and the hook are keyed on the same condition (drawing.reader_answers). If they ever
disagree, a call could write without a ticket, so both are exercised here against one settings
object.
"""
import os
import unittest

from continuum_mcp.drawing import kind_for, register_drawing_tools


class Registry(object):
    def __init__(self):
        self.tools = {}

    def tool(self, name=None, description=None):
        def decorate(function):
            self.tools[name or getattr(function, "__name__", "tool")] = function
            return function
        return decorate


def snapshot(base):
    """Every path under base, with its size: what a write would have added or changed."""
    seen = {}
    for root, directories, files in os.walk(base):
        for name in directories:
            seen[os.path.relpath(os.path.join(root, name), base)] = "directory"
        for name in files:
            path = os.path.join(root, name)
            seen[os.path.relpath(path, base)] = os.path.getsize(path)
    return seen


class ReaderRouteTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.base = tempfile.mkdtemp(prefix="reader-route-")
        self.dwg = os.path.join(self.base, "input.dwg")
        with open(self.dwg, "wb") as handle:
            handle.write(b"AC1032 stand-in, not a drawing\n")
        self.calls = []

    def reader(self, path):
        # The reader returns facts, not a verdict: stamping the verdict is the engine's job, because
        # the engine is the only party that knows the call itself succeeded.
        self.calls.append(path)
        return {"product": "autocad", "route": "desktop-autocad",
                "layers": [{"name": "L1"}], "entities": [{"type": "LINE", "layer": "L1"}]}

    def test_a_reader_route_answers_without_a_ticket_and_writes_nothing(self):
        registry = Registry()
        register_drawing_tools(registry, base_dir=self.base, product="autocad", reader=self.reader)
        before = snapshot(self.base)
        result = registry.tools["dwg.inspect"](arguments={"dwg_path": self.dwg})
        self.assertEqual(result.get("status"), "ok", result)
        self.assertEqual(result.get("code"), "COMPLETE", result)
        self.assertEqual(self.calls, [self.dwg], "the reader was not called with the drawing")
        # The dump travels inline. A read that names a file it never wrote is a write pretending
        # not to be one, so the answer carries the payload and no path.
        self.assertIsInstance(result.get("dump"), dict, result.get("dump"))
        self.assertEqual(result["dump"].get("entities"), [{"type": "LINE", "layer": "L1"}])
        self.assertEqual(result.get("layers"), [{"name": "L1"}])
        self.assertFalse(os.path.exists(os.path.join(self.base, "job.txt")), "a job file was written")
        self.assertFalse(os.path.exists(os.path.join(self.base, "runs")), "a run directory was written")
        self.assertEqual(snapshot(self.base), before, "the read route wrote something under base")

    def test_a_reader_that_raises_is_a_named_failure_and_never_a_write(self):
        def broken(path):
            self.calls.append(path)
            raise RuntimeError("the drawing could not be opened")
        registry = Registry()
        register_drawing_tools(registry, base_dir=self.base, product="autocad", reader=broken)
        before = snapshot(self.base)
        result = registry.tools["dwg.inspect"](arguments={"dwg_path": self.dwg})
        self.assertEqual(result.get("status"), "failed", result)
        self.assertEqual(result.get("code"), "READER_FAILED", result)
        self.assertIn("the drawing could not be opened", result.get("message", ""))
        self.assertEqual(snapshot(self.base), before, "a failed read wrote something under base")
        self.assertFalse(os.path.exists(os.path.join(self.base, "job.txt")))

    def test_without_a_reader_the_same_tool_still_asks_for_a_ticket(self):
        registry = Registry()
        register_drawing_tools(registry, base_dir=self.base, product="revit")
        result = registry.tools["dwg.inspect"](arguments={"dwg_path": self.dwg})
        self.assertEqual(result.get("status"), "needs_answers", result)
        self.assertTrue(result.get("ticket"))

    def test_the_kind_and_the_hook_read_the_same_condition(self):
        from continuum_mcp.drawing import _legacy
        registry = Registry()
        register_drawing_tools(registry, base_dir=self.base, product="autocad", reader=self.reader)
        module = _legacy()
        self.assertTrue(callable(getattr(module.ARGS, "reader", None)))
        self.assertEqual(kind_for("dwg.inspect", module), "read")
        self.assertEqual(kind_for("model.build", module), "mutate",
                         "a reader must not turn a real write into a read")

    def test_a_second_registration_does_not_inherit_the_first_routes_reader(self):
        from continuum_mcp.drawing import _legacy
        registry = Registry()
        register_drawing_tools(registry, base_dir=self.base, product="autocad", reader=self.reader)
        register_drawing_tools(registry, base_dir=self.base, product="revit")
        self.assertIsNone(getattr(_legacy().ARGS, "reader", None),
                          "the previous route's reader survived into the next registration")
        self.assertEqual(kind_for("dwg.inspect", _legacy()), "mutate")


if __name__ == "__main__":
    unittest.main()
