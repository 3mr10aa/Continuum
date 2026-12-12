"""A write from the Autodesk program needs a plan and a key, like a drawing write.

This program used to be a write surface with no plan approval: a tool asked a ticket the caller
answered itself and then wrote. The ticket is still there as a record, but a write now has to pass
the application's plan gate first - a plan whose step names the tool, and a key that allows it.
"""
import os
import tempfile
import unittest

from continuum_mcp.programs.autodesk import AUTODESK_TOOLS, gate


def plan_for(tool, target=""):
    return {"plan_version": 1, "plan_id": "plan-1",
            "steps": [{"id": 1, "command": tool, "target": target, "args": {}}]}


class WriteNeedsAPlanTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="autodesk-gate-")
        self.previous = gate.HOME
        gate.HOME = self.home

    def tearDown(self):
        gate.HOME = self.previous

    def test_a_write_with_no_plan_is_refused_before_anything_is_asked(self):
        refusal = gate.check_write_plan("local_draw_model", {})
        self.assertEqual(refusal["code"], "NO_PLAN", refusal)
        self.assertEqual(refusal["status"], "refused", refusal)

    def test_a_plan_whose_steps_do_not_name_the_tool_is_refused(self):
        refusal = gate.check_write_plan("local_draw_model",
                                        {"plan": plan_for("model_to_dxf")})
        self.assertEqual(refusal["code"], "PLAN_STEP_MISSING", refusal)

    def test_a_plan_with_no_key_is_refused(self):
        refusal = gate.check_write_plan("local_draw_model",
                                        {"plan": plan_for("local_draw_model")})
        self.assertEqual(refusal["code"], "OUTSIDE_KEY", refusal)
        self.assertIn("no key", refusal["message"])

    def test_a_key_that_does_not_grant_the_tool_is_refused(self):
        gate.plan_gate().write_key(self.home, ["model_to_dxf"], targets=["*"])
        refusal = gate.check_write_plan("local_draw_model",
                                        {"plan": plan_for("local_draw_model")})
        self.assertEqual(refusal["code"], "OUTSIDE_KEY", refusal)
        self.assertIn("local_draw_model", refusal["message"])

    def test_a_key_for_another_target_is_refused(self):
        gate.plan_gate().write_key(self.home, ["local_draw_model"], targets=["/allowed"])
        refusal = gate.check_write_plan("local_draw_model",
                                        {"plan": plan_for("local_draw_model", "/elsewhere/x.dwg")})
        self.assertEqual(refusal["code"], "OUTSIDE_KEY", refusal)

    def test_a_plan_and_a_key_that_cover_it_are_allowed_through(self):
        gate.plan_gate().write_key(self.home, ["local_draw_model"], targets=["/allowed"])
        self.assertIsNone(
            gate.check_write_plan("local_draw_model",
                                  {"plan": plan_for("local_draw_model", "/allowed/x.dwg")}))

    def test_every_write_tool_is_gated_by_the_same_call(self):
        """No write may reach the program without passing check_write_plan."""
        import inspect
        source = inspect.getsource(gate.dispatch)
        self.assertIn("check_write_plan", source,
                      "dispatch no longer consults the plan gate for writes")
        writes = [name for name, kind in AUTODESK_TOOLS.items() if kind == "mutate"]
        self.assertTrue(writes)
        for name in writes:
            self.assertEqual(gate.check_write_plan(name, {})["code"], "NO_PLAN", name)


if __name__ == "__main__":
    unittest.main()
