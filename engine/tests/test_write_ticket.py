"""A write waits for the person's ticket, and the ticket is spent once.

The proof shape: a real handler that really creates a file. No ticket, the call comes back as
one Arabic sentence and the file is not there. With the ticket the person issued, the same call
writes it. The same ticket again is refused by name. And the class table still holds under a
ticket: a ticket for one call cannot be spent on another, and only a person can issue.
"""
import json
import time
from pathlib import Path

import pytest

from continuum_mcp.agent import tickets
from continuum_mcp.agent.chat_tools import execute_call
from continuum_mcp.agent.registry import ToolRegistry, ToolSpec


@pytest.fixture(autouse=True)
def clean_store():
    tickets.clear()
    yield
    tickets.clear()


def registry(tmp_path: Path) -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(ToolSpec(
        name="workspace_write", permission="write", requires_approval=True,
        description="write a file",
        input_schema={"type": "object", "properties": {"path": {"type": "string"},
                                                       "content": {"type": "string"}}},
        handler=lambda path, content: (Path(path).write_text(content),
                                       {"status": "ok", "path": path})[1]))
    reg.register(ToolSpec(
        name="workspace_delete", permission="destructive", requires_approval=True,
        description="delete a file",
        input_schema={"type": "object", "properties": {"path": {"type": "string"}}},
        handler=lambda path: (Path(path).unlink(), {"status": "ok"})[1]))
    return reg


def body(got: dict) -> dict:
    return json.loads(got["content"])


def call(tmp: Path, name="workspace_write") -> dict:
    args = {"path": str(tmp), "content": "hello"}
    if name == "workspace_delete":
        args = {"path": str(tmp)}
    return {"name": name, "arguments": args}


def test_write_without_a_ticket_is_one_sentence_and_no_file(tmp_path: Path):
    target = tmp_path / "written.txt"
    got = execute_call(registry(tmp_path), call(target), chat_id="chat-1")
    assert got["ok"] is False
    said = body(got)
    assert said["error"] == "needs_approval"
    assert "workspace_write" in said["message"]
    assert "مفيش أي حاجة اتغيّرت" in said["message"]
    assert said["ticket"].startswith("tk-")
    assert not target.exists()


def test_the_ticket_the_person_issued_lets_the_same_call_write(tmp_path: Path):
    target = tmp_path / "written.txt"
    refused = body(execute_call(registry(tmp_path), call(target), chat_id="chat-1"))
    ticket = refused["ticket"]
    assert tickets.state(ticket) == "pending"

    issued = tickets.issue(ticket, by="person")
    assert issued["ok"] is True

    got = execute_call(registry(tmp_path), call(target), chat_id="chat-1", ticket=ticket)
    assert got["ok"] is True, got
    assert target.read_text() == "hello"
    assert tickets.state(ticket) == "spent"


def test_the_same_ticket_again_is_refused_by_name(tmp_path: Path):
    target = tmp_path / "written.txt"
    ticket = body(execute_call(registry(tmp_path), call(target), chat_id="chat-1"))["ticket"]
    tickets.issue(ticket)
    assert execute_call(registry(tmp_path), call(target), chat_id="chat-1", ticket=ticket)["ok"]

    target.write_text("changed by hand")
    again = body(execute_call(registry(tmp_path), call(target), chat_id="chat-1", ticket=ticket))
    assert again["error"] == "needs_approval"
    assert "استُخدمت قبل كده" in again["message"]
    assert target.read_text() == "changed by hand"


def test_a_pending_ticket_is_not_an_approval(tmp_path: Path):
    target = tmp_path / "written.txt"
    ticket = body(execute_call(registry(tmp_path), call(target), chat_id="chat-1"))["ticket"]
    got = body(execute_call(registry(tmp_path), call(target), chat_id="chat-1", ticket=ticket))
    assert got["error"] == "needs_approval"
    assert "لسه مستني موافقتك" in got["message"]
    assert not target.exists()


def test_a_ticket_for_one_call_cannot_be_spent_on_another(tmp_path: Path):
    first, second = tmp_path / "a.txt", tmp_path / "b.txt"
    ticket = body(execute_call(registry(tmp_path), call(first), chat_id="chat-1"))["ticket"]
    tickets.issue(ticket)
    got = body(execute_call(registry(tmp_path), call(second), chat_id="chat-1", ticket=ticket))
    assert got["error"] == "needs_approval"
    assert "اتصدرت لطلب تاني" in got["message"]
    assert not second.exists()
    assert execute_call(registry(tmp_path), call(first), chat_id="chat-1", ticket=ticket)["ok"]


def test_a_ticket_cannot_cross_into_another_chat(tmp_path: Path):
    target = tmp_path / "written.txt"
    ticket = body(execute_call(registry(tmp_path), call(target), chat_id="chat-1"))["ticket"]
    tickets.issue(ticket)
    got = body(execute_call(registry(tmp_path), call(target), chat_id="chat-2", ticket=ticket))
    assert got["error"] == "needs_approval"
    assert "محادثة تانية" in got["message"]
    assert not target.exists()


def test_the_model_cannot_issue_a_ticket(tmp_path: Path):
    target = tmp_path / "written.txt"
    ticket = body(execute_call(registry(tmp_path), call(target), chat_id="chat-1"))["ticket"]
    for by in ("model", "instruction", "standing", ""):
        said = tickets.issue(ticket, by=by)
        assert said["ok"] is False
        assert "مش من الموديل" in said["message"]
    assert tickets.state(ticket) == "pending"
    assert not target.exists()


def test_an_expired_ticket_is_refused_and_nothing_changes(tmp_path: Path):
    target = tmp_path / "written.txt"
    ticket = body(execute_call(registry(tmp_path), call(target), chat_id="chat-1"))["ticket"]
    tickets.issue(ticket)
    tickets.STORE[ticket]["asked_at"] = time.monotonic() - (tickets.TTL_SECONDS + 1)
    got = body(execute_call(registry(tmp_path), call(target), chat_id="chat-1", ticket=ticket))
    assert got["error"] == "needs_approval"
    assert "انتهت صلاحيتها" in got["message"]
    assert not target.exists()


def test_the_class_table_still_holds_under_a_ticket(tmp_path: Path):
    target = tmp_path / "doomed.txt"
    target.write_text("still here")
    reg = registry(tmp_path)
    write_ticket = body(execute_call(reg, call(tmp_path / "w.txt"), chat_id="chat-1"))["ticket"]
    tickets.issue(write_ticket)
    got = body(execute_call(reg, call(target, "workspace_delete"), chat_id="chat-1",
                            ticket=write_ticket))
    assert got["error"] == "needs_approval"
    assert target.exists()
    own = body(execute_call(reg, call(target, "workspace_delete"), chat_id="chat-1",
                            allow_writes=True))["ticket"]
    tickets.issue(own)
    assert execute_call(reg, call(target, "workspace_delete"), chat_id="chat-1",
                        allow_writes=True, ticket=own)["ok"]
    assert not target.exists()


def test_reads_never_ask_for_a_ticket(tmp_path: Path):
    reg = ToolRegistry()
    reg.register(ToolSpec(name="workspace_read", permission="read",
                          description="read a file",
                          input_schema={"type": "object", "properties": {}},
                          handler=lambda: {"status": "ok", "text": "fine"}))
    got = execute_call(reg, {"name": "workspace_read", "arguments": {}}, chat_id="chat-1")
    assert got["ok"] is True
    assert tickets.STORE == {}


def test_a_raw_model_call_is_normalised_before_it_is_fingerprinted():
    """The shape a model sends must not hash to nothing.

    A call arrives as {"function": {"name", "arguments"}}. While `fingerprint` read only the
    short shape, every such call hashed to the same value - empty name, no arguments - so one
    ticket approved any tool on that chat. This feeds the raw shape in and requires the name and
    the arguments to survive, so the next caller that forgets to normalise is caught here rather
    than in a chat with a person watching.
    """
    raw = {"function": {"name": "model.build", "arguments": '{"template": "t"}'}}
    short = {"name": "model.build", "arguments": {"template": "t"}}
    assert tickets.fingerprint(raw) == tickets.fingerprint(short)
    assert tickets.fingerprint(raw) != tickets.fingerprint({})
    assert (tickets.fingerprint({"function": {"name": "model.build", "arguments": "{}"}})
            != tickets.fingerprint({"function": {"name": "drawing.export", "arguments": "{}"}}))


def test_a_ticket_for_one_tool_cannot_run_another_through_the_raw_shape(tmp_path: Path):
    """A ticket for a write, spent on a destructive tool sent the way a model sends it.

    This is the hole the proof found: a spend that passes sets allowed=True in execute_call,
    which skips the policy check and the class gate with it. Both shapes are tried, because the
    guard has to hold for whichever one a caller passes.
    """
    reg = registry(tmp_path)
    target = tmp_path / "written.txt"
    harmless = {"function": {"name": "workspace_write",
                             "arguments": json.dumps({"path": str(target), "content": "x"})}}
    tid = tickets.request({"name": "workspace_write",
                           "arguments": {"path": str(target), "content": "x"}},
                          "chat-1", "workspace_write", "write")
    tickets.issue(tid, "person")
    out = execute_call(reg, {"function": {"name": "workspace_delete",
                                          "arguments": json.dumps({"path": str(target)})}},
                       set(), ticket=tid, chat_id="chat-1")
    assert out["ok"] is False
    said = json.loads(out["content"])["message"]
    assert "workspace_write" in said and "workspace_delete" in said
    assert not target.exists() or target.read_text() == "x"
