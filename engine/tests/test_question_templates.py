"""Every confirmation question a tool asks is rendered, not a template with a hole in it.

The defect this closes: `agent_execute_plan` asked "Execute this plan of {n} steps?" and then
replaced "{v}". The person was shown the placeholder, the count was computed and thrown away,
and the approval question - the gate in front of a plan that runs tools - was about nothing.

Two tests, because one is not enough: a static sweep of every question string in server.py,
which catches the same mistake in a tool nobody thought to call, and one real call through
`agent_execute_plan`, which is the case that was broken.
"""
from __future__ import annotations

import ast
import asyncio
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "continuum_mcp" / "server.py"

# The shapes a template leaves behind: the two the code has used, and the count's own name.
PLACEHOLDER = re.compile(r"\{(n|v|count|provider|model|task|models)\}")


def question_strings():
    """Every "question" value in server.py, as (line, the text a person would see)."""
    tree = ast.parse(SERVER.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        for key, value in zip(node.keys, node.values):
            if not (isinstance(key, ast.Constant) and key.value == "question"):
                continue
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                yield value.lineno, value.value
            elif isinstance(value, ast.Call) and getattr(value.func, "attr", "") == "replace":
                # The shape the defect had: "text {n}".replace("{v}", ...). The receiver is the
                # template, and it is what a person would have been shown.
                receiver = getattr(value.func, "value", None)
                if isinstance(receiver, ast.Constant) and isinstance(receiver.value, str):
                    yield receiver.lineno, receiver.value
            elif isinstance(value, ast.JoinedStr):
                # An f-string is already rendered at the call site; only its literal parts can
                # carry a leftover placeholder, and they are what a person reads around the value.
                literal = "".join(part.value for part in value.values
                                  if isinstance(part, ast.Constant) and isinstance(part.value, str))
                yield value.lineno, literal


class QuestionTemplateTests(unittest.TestCase):
    def test_no_question_keeps_a_placeholder(self):
        left = [(line, text) for line, text in question_strings() if PLACEHOLDER.search(text)]
        self.assertEqual(left, [], "a question still carries a placeholder the code never fills")

    def test_the_sweep_has_questions_to_check(self):
        # A sweep that finds nothing passes for the wrong reason.
        self.assertGreaterEqual(len(list(question_strings())), 9)


class PlanQuestionTests(unittest.TestCase):
    def test_the_plan_question_names_the_number_of_steps(self):
        from continuum_mcp.server import create_mcp_server

        mcp = create_mcp_server()
        tool = next(t for t in mcp._tool_manager.list_tools() if t.name == "agent_execute_plan")

        class Ctx:
            async def report_progress(self, *args, **kwargs):
                return None

        result = asyncio.run(tool.fn(calls=[{"tool_name": "workspace_list", "arguments": {}}],
                                     ctx=Ctx()))
        rendered = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("{n}", rendered)
        self.assertIn("of 1 steps", rendered)


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
