"""The chat path offers the program's own tools, runs what the model calls, and feeds it back."""
import json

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
    # The refusal is now one Arabic sentence that names the tool, says nothing changed, and
    # carries the ticket the same call can be re-issued with. The English stays in `said`, for
    # the log: the engine's sentences do not reach the screen.
    out = execute_call(_registry([]), {"function": {"name": "needs_approval", "arguments": "{}"}})
    assert out["ok"] is False
    said = json.loads(out["content"])
    assert said["error"] == "needs_approval"
    assert "needs_approval" in said["message"] and "مفيش أي حاجة اتغيّرت" in said["message"]
    assert said["ticket"].startswith("tk-")
    assert "requires explicit approval" in said["said"]


def test_bad_arguments_do_not_reach_the_handler():
    calls = []
    out = execute_call(_registry(calls), {"function": {"name": "add", "arguments": "{not json"}})
    assert out["ok"] is False and calls == []


# 5,200 = ten tools at 520 characters, not a round number. The catalogue's own average is 472
# characters a tool, so a surface of ten at the average is 4,720 and this leaves 480 of room.
# The total is the constraint: a per-tool ceiling was tried and withdrawn the same hour, because
# it would have cut app.command's description - the sentences a model needs to pick a command.
SURFACE_CEILING = 5200


def test_the_fixed_surface_stays_small_enough_for_a_small_model_to_answer():
    """The measured ceiling, not a round number.

    The local model's context is 4096 tokens. The chat prompt measures 1965, one diagnosis
    result 639, and a 0.6B needs about 450 for its answer - so the tools a small model is
    offered must stay near 1,000 tokens. Measured on this list with cl100k: 954 before the
    application's own surface, 1,044 with the one tool it adds. A tool added here without that
    arithmetic being redone is how a small model ends up with no room to answer.
    """
    import json as _json

    from continuum_mcp.agent.chat_tools import chat_registry

    specs = tool_specs(chat_registry())
    sizes = [(spec["function"]["name"], len(_json.dumps(spec, ensure_ascii=False))) for spec in specs]
    total = sum(size for _, size in sizes)
    # The table, every run, so growth is visible before it is a failure and the tool that grew
    # is named rather than averaged away.
    print(f"fixed surface: {total} of {SURFACE_CEILING} characters, {len(sizes)} tools, "
          f"{total / max(1, len(sizes)):.1f} per tool")
    for name, size in sorted(sizes, key=lambda row: -row[1]):
        print(f"  {size:5d}  {name}")
    assert total <= SURFACE_CEILING, (
        f"the fixed surface is {total} characters, over the {SURFACE_CEILING} measured for a "
        "4096-token context; see the table this test prints before adding a tool")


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


def test_the_autodesk_program_is_in_the_registry_and_its_own_classes_decide_gating():
    from continuum_mcp.agent.chat_tools import registry_with_autodesk
    from continuum_mcp.programs.autodesk import gate

    reg = registry_with_autodesk()
    assert len(reg.names()) == len(gate.tool_table()) == 40
    # The classification is the program's, not a guess from the tool's name.
    for name, kind in gate.AUTODESK_TOOLS.items():
        spec = reg.get(name)
        assert spec.requires_approval is (kind == "mutate"), name
        assert spec.permission == ("write" if kind == "mutate" else "read"), name


def test_an_autodesk_read_tool_answers_from_a_chat_request():
    """The 12 December gate: one read tool, from a chat request, through to the program."""
    from continuum_mcp.agent.chat_tools import chat_registry, run_with_tools

    seen = []

    def call_model(messages, tools):
        seen.append(tools)
        if len(seen) == 1:
            return {"text": "", "tool_calls": [{"id": "c1", "function": {
                "name": "products", "arguments": "{}"}}]}
        assert messages[-1]["role"] == "tool"
        return {"text": "answered", "tool_calls": []}

    out = run_with_tools(call_model, chat_registry(), [{"role": "user", "content": "is Autodesk set up?"}])
    assert out["status"] == "completed"
    assert out["tool_calls"] and out["tool_calls"][0]["tool"] == "products"
    # A real answer from the program, not a refusal and not an empty object.
    assert out["tool_calls"][0]["ok"] is True
    assert len(out["tool_calls"][0]["result"]) > 20
    # And what the model was told about is the allow-list, not forty tools.
    names = [t["function"]["name"] for t in seen[0]]
    # Named, not counted: a number alone passes when one tool is swapped for another. The list
    # is the drawing tools that reach Core, the one Autodesk read tool, the application's own
    # diagnosis, and app.command - the window's own commands, whose writes go through the same
    # gate that workspace_write used to stand in for.
    assert sorted(names) == sorted([
        "app.command", "diag.selfcheck", "dwg.inspect", "geometry_to_model",
        "model.build", "model_to_dxf", "model_verify", "products", "run.status",
    ])
