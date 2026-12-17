"""The chat path offers the program's own tools, runs what the model calls, and feeds it back."""
from continuum_mcp.agent.chat_tools import execute_call, run_with_tools, tool_specs
from continuum_mcp.agent.registry import ToolRegistry, ToolSpec


def _registry(calls):
    reg = ToolRegistry()

    def add(a: int, b: int) -> dict:
        calls.append((a, b))
        return {"sum": a + b}

    reg.register(ToolSpec("add", add, "read", description="Add two numbers.",
                          input_schema={"type": "object",
                                        "properties": {"a": {"type": "integer"},
                                                       "b": {"type": "integer"}},
                                        "required": ["a", "b"], "additionalProperties": False}))
    reg.register(ToolSpec("needs_approval", lambda: {"done": True}, "write",
                          requires_approval=True, input_schema={"type": "object", "properties": {}}))
    return reg


def test_specs_are_the_openai_shape():
    specs = tool_specs(_registry([]))
    names = sorted(s["function"]["name"] for s in specs)
    assert names == ["add", "needs_approval"]
    assert all(s["type"] == "function" for s in specs)


def test_a_tool_call_is_executed_and_its_result_returned():
    calls = []
    out = execute_call(_registry(calls), {"id": "c1", "function": {"name": "add",
                                                                  "arguments": '{"a": 2, "b": 3}'}})
    assert out["ok"] is True and '"sum": 5' in out["content"]
    assert calls == [(2, 3)]


def test_an_unknown_tool_is_told_so_rather_than_raising():
    out = execute_call(_registry([]), {"function": {"name": "nope", "arguments": "{}"}})
    assert out["ok"] is False and "unknown_tool" in out["content"]


def test_an_approval_gated_tool_is_refused_in_words():
    out = execute_call(_registry([]), {"function": {"name": "needs_approval", "arguments": "{}"}})
    assert out["ok"] is False and "ApprovalRequired" in out["content"]


def test_bad_arguments_do_not_reach_the_handler():
    calls = []
    out = execute_call(_registry(calls), {"function": {"name": "add", "arguments": "{not json"}})
    assert out["ok"] is False and calls == []


def test_the_loop_feeds_the_result_back_and_the_model_answers_from_it():
    calls = []
    seen = []

    def call_model(messages, tools):
        seen.append([m.get("role") for m in messages])
        if len(seen) == 1:
            return {"text": "", "tool_calls": [{"id": "c1", "function": {
                "name": "add", "arguments": '{"a": 4, "b": 5}'}}]}
        assert messages[-1]["role"] == "tool" and '"sum": 9' in messages[-1]["content"]
        return {"text": "The answer is 9.", "tool_calls": []}

    out = run_with_tools(call_model, _registry(calls), [{"role": "user", "content": "4+5?"}])
    assert out["status"] == "completed" and out["text"] == "The answer is 9."
    assert out["tool_calls"][0]["tool"] == "add" and calls == [(4, 5)]


def test_the_step_limit_is_reported_as_a_limit_not_an_answer():
    def call_model(messages, tools):
        return {"text": "", "tool_calls": [{"id": "c", "function": {
            "name": "add", "arguments": '{"a": 1, "b": 1}'}}]}

    out = run_with_tools(call_model, _registry([]), [{"role": "user", "content": "go"}], max_steps=3)
    assert out["status"] == "step_limit_reached" and out["text"] == ""


def test_a_tool_that_refuses_is_not_logged_as_a_success():
    """The drawing bridge answers its own failures as data, so ok must read the result."""
    from continuum_mcp.agent.registry import ToolRegistry, ToolSpec

    reg = ToolRegistry()
    reg.register(ToolSpec("refuses", lambda: {"status": "failed", "code": "NO_RUN"}, "read",
                          input_schema={"type": "object", "properties": {}}))
    out = execute_call(reg, {"function": {"name": "refuses", "arguments": "{}"}})
    assert out["ok"] is False and "NO_RUN" in out["content"]
