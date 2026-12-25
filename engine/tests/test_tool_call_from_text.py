"""A tool call written as words is a call, and never an answer.

Decision under test: when a model offered tools puts the call in its text
instead of the provider's tool_calls field, the engine runs it. A sentence that
is not a call is left exactly as the model wrote it.
"""
import json
import unittest

from continuum_mcp.http_api import tool_call_from_text


class ToolCallFromTextTest(unittest.TestCase):
    def test_the_call_amr_saw_is_read_back_as_a_call(self):
        got = tool_call_from_text('{"name": "diag.selfcheck", "arguments": {}}')
        self.assertEqual(got["function"]["name"], "diag.selfcheck")
        self.assertEqual(json.loads(got["function"]["arguments"]), {})

    def test_arguments_written_as_a_string_are_kept_as_json(self):
        got = tool_call_from_text('{"name": "dwg.inspect", "arguments": "{\\"path\\": \\"a.dxf\\"}"}')
        self.assertEqual(json.loads(got["function"]["arguments"]), {"path": "a.dxf"})

    def test_a_call_inside_a_fence_is_still_a_call(self):
        got = tool_call_from_text('```json\n{"name": "run.status", "arguments": {"id": "7"}}\n```')
        self.assertEqual(got["function"]["name"], "run.status")
        self.assertEqual(json.loads(got["function"]["arguments"]), {"id": "7"})

    def test_a_real_answer_is_not_a_call(self):
        self.assertEqual(tool_call_from_text("الرسمة فيها ٥٦٠ بُعد و٣٥٤ حيطة."), {})
        self.assertEqual(tool_call_from_text(""), {})

    def test_a_json_answer_without_a_name_is_not_a_call(self):
        self.assertEqual(tool_call_from_text('{"elements": 9598, "walls": 354}'), {})


if __name__ == "__main__":
    unittest.main()


class ToolNameOnlyTest(unittest.TestCase):
    """A reply that is only an offered tool's name is a call to it."""

    NAMES = ["dwg.inspect", "diag.selfcheck", "run.status"]

    def test_the_bare_name_the_1_7b_answered_with_is_a_call(self):
        from continuum_mcp.http_api import tool_call_from_name
        got = tool_call_from_name("diag.selfcheck", self.NAMES)
        self.assertEqual(got["function"]["name"], "diag.selfcheck")
        self.assertEqual(json.loads(got["function"]["arguments"]), {})

    def test_a_name_inside_a_sentence_is_not_a_call(self):
        from continuum_mcp.http_api import tool_call_from_name
        self.assertEqual(tool_call_from_name("شغّلت diag.selfcheck وكل حاجة تمام", self.NAMES), {})

    def test_a_word_that_is_not_an_offered_tool_is_not_a_call(self):
        from continuum_mcp.http_api import tool_call_from_name
        self.assertEqual(tool_call_from_name("تم", self.NAMES), {})
        self.assertEqual(tool_call_from_name("", self.NAMES), {})
