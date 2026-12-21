"""The ticket gate, from the outside: a write the chat asks for, and the person's yes.

The engine already refuses a write on the chat path and answers with a sentence and a
ticket number. This file asks the app itself, over its own routes, whether that is true -
it does not import the gate, call `execute_call`, or read the store. Four cases, in the
order a person meets them:

  1. the write, with no ticket        nothing is written, and the answer carries the
                                      engine's own Arabic sentence with a ticket number
  2. the same write, with its ticket  the ticket is issued on /v1/approvals/issue and the
                                      same call writes the file once, with the exact content
  3. the same ticket, again           refused by name, and the file is byte-identical after
  4. a ticket nobody issued           nothing is written

and a fifth, which is the one that would have caught a class table made of a string match:

  5. a tool that changes something, offered to the chat, with no ticket
                                      refused with the approval sentence, and nothing changed

A check that cannot fail proves nothing, so --selftest takes case 4 and demands the
opposite of it - the file present - and requires that demand to fail. A green run prints
the selftest line too, because a red one that never fired is the same as no selftest.

Two preconditions are set up by the step, not by this file, and they are named here so
nobody reads them as part of the proof: the engine is configured to allow file writes at
all (CONTINUUM_FILESYSTEM_MODE=read_write, CONTINUUM_ALLOW_FILE_WRITES=1, a workspace
root), and its automation record is set by the settings surface. Those are the machine's
standing permission; the ticket is the permission for one call, and it is the only thing
this file is testing.
"""
import argparse
import hashlib
import json
import os
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from chain_proof import Link, field, post_stream, session_of, tool_calls  # noqa: E402

import urllib.error  # noqa: E402
import urllib.request  # noqa: E402

# The engine's own words for the two refusals this file tells apart. Matching the Arabic
# is the point: the person reads Arabic, so a proof that only checks `ok: false` would pass
# on a refusal he cannot read.
ASKING = "محتاج موافقتك"        # "needs your approval" - the write that was never approved
NO_TICKET = "مفيش تذكرة"        # "there is no ticket with that number"
SPENT = "استُخدمت قبل كده"      # "this ticket was used before"


def post_json(session_path, route, payload, timeout=120):
    """POST a body and read one JSON answer back - the shape /v1/approvals/issue uses."""
    base, token = session_of(session_path)
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(base + route, data=data, method="POST",
                                     headers={"Authorization": "Bearer " + token,
                                              "Content-Type": "application/json",
                                              "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            raw = answer.read().decode("utf-8", "replace")
            return answer.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as error:
        raw = error.read().decode("utf-8", "replace")
        try:
            return error.code, json.loads(raw)
        except Exception:
            return error.code, {"message": raw[:400]}
    except Exception as error:
        raise Link(f"POST {route} did not answer: {type(error).__name__}: {error}")


def chat(session_path, message, chat_id, model_base, model_name, ticket=""):
    """One message to /v1/chat, and the events it streamed back."""
    payload = {"message": message,
               "session_id": chat_id,
               "model": {"provider": "openai", "model": model_name,
                         "base_url": model_base, "keyless": True},
               "messages": [],
               "attachments": [],
               "ticket": ticket}
    status, events, raw = post_stream(session_path, "/v1/chat", payload)
    if status != 200:
        raise Link(f"POST /v1/chat answered {status}: {json.dumps(raw)[:500]}")
    for event in events:
        if event.get("event") == "error":
            raise Link(f"the engine answered the message with an error event: "
                       f"{json.dumps(event)[:400]}")
    if not events:
        raise Link(f"POST /v1/chat answered {status} with no events at all: {raw[:400]!r}")
    return events


def surface_of(events):
    """What the chat says it offered this turn: the tools, the mode, and why.

    The route emits this before the model answers. A call that comes back "there is no tool
    called X" is the surface saying X was not on it, and the reason is in this event - so the
    failure names the surface instead of leaving the reader to guess at the model id.
    """
    for event in events:
        if event.get("event") == "notice" and "tools" in event:
            return {"tools": event.get("tools"), "mode": event.get("tool_mode"),
                    "why": event.get("tool_mode_why"), "said": event.get("said")}
    return None


def got(whole, key, default=""):
    """One field of the call's result, whichever shape it arrived in.

    A tool whose rows refuse inside it answers with a JSON string, so `whole` can be a str here
    and not a dict - reading `.get` on it crashed the proof with an AttributeError on 20
    December instead of saying what the app answered.
    """
    if isinstance(whole, dict):
        return whole.get(key, default)
    return default


def refused(call, text):
    """Whether the gate stopped this call.

    A tool declared a write is refused by the executor, and the call comes back ok=False.
    app.command is one tool whose rows refuse inside it: the call answers ok=True and the code
    travels in its result, so `ok is False` alone would read a refusal as a run.
    """
    if call.get("ok") is False:
        return True
    return any(word in text for word in ("NEEDS_APPROVAL", "NO_TICKET", "TICKET_SPENT", "SPENT"))


def the_call(events, tool):
    """The one tool call the turn ran, as the engine logged it, and its result unpacked."""
    calls = tool_calls(events)
    if not calls:
        raise Link(f"the turn ran no tool at all, so nothing was refused and nothing was "
                   f"written. Events: {sorted({str(e.get('event')) for e in events})}")
    named = [c for c in calls if str(c.get("tool") or "") == tool]
    if not named:
        raise Link(f"the turn called {[c.get('tool') for c in calls]}, not {tool}")
    call = named[0]
    text = str(call.get("result") or "")
    # The engine keeps the first 300 characters of a tool result, so this may be a JSON
    # document cut in half. field() reads the prefix; the whole-object read is only for
    # when it happens to fit.
    whole = None
    try:
        whole = json.loads(text)
    except Exception:
        whole = None
    return call, whole, text


def snapshot(path):
    """What a file is right now: nothing, or its size, hash and modification time."""
    if not os.path.exists(path):
        return None
    if os.path.isdir(path):
        return {"dir": sorted(os.listdir(path))}
    return {"size": os.path.getsize(path), "sha": sha256_of(path),
            "mtime": round(os.path.getmtime(path), 3)}


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def start_stub(tool, arguments):
    """The loopback model, told which tool to ask for. It decides nothing else."""
    stub = os.path.join(HERE, "stub_model.py")
    port = free_port()
    process = subprocess.Popen([sys.executable, "-u", stub, "--port", str(port),
                                "--tool", tool, "--arguments", json.dumps(arguments)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
    base = f"http://127.0.0.1:{port}/v1"
    for _ in range(80):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return process, base
        except OSError:
            if process.poll() is not None:
                raise Link("the stub model exited before it listened")
            time.sleep(0.1)
    raise Link(f"the stub model never listened on 127.0.0.1:{port}")


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def fingerprint_case(engine):
    """Two tools with identical arguments must not share a fingerprint.

    This is the unit-level guard for the defect the chat case found: a ticket is bound to the
    tool's name and its arguments, and while `execute_call` handed the raw OpenAI-shaped call
    to `fingerprint`, every such call hashed the same - so one ticket approved any tool on that
    chat. Checked on the function directly, so it fails before any run has to notice.
    """
    if not engine:
        return False
    if engine not in sys.path:
        sys.path.insert(0, engine)
    from continuum_mcp.agent.tickets import fingerprint
    first = fingerprint({"name": "model.build", "arguments": {}})
    second = fingerprint({"name": "drawing.export", "arguments": {}})
    if first == second:
        raise Link(f"two different tools with identical arguments share one fingerprint "
                   f"({first[:16]}), so one ticket would approve both")
    say("fingerprint, two tools", "ok", f"model.build {first[:12]} != drawing.export {second[:12]}")
    return True


def destructive_case(args, workspace):
    """A ticket for a harmless write must not carry a destructive tool through.

    This calls `execute_call` itself - the same gate the chat route calls - with a destructive
    tool built for the case, because no destructive tool is offered to the chat today: the fixed
    surface is five reads and one write. The handler writes a file, so "changed nothing" is
    checked on disk rather than read off the sentence.

    The hole this closes: a spend that passes sets allowed=True in execute_call, which skips the
    policy check and the class gate with it. So before the binding was fixed, one ticket for one
    write could carry a destructive tool through, once, in that chat.
    """
    if not args.engine:
        print("  destructive tool, another ticket  skipped  (no --engine, so the gate is not importable)")
        return
    if args.engine not in sys.path:
        sys.path.insert(0, args.engine)
    from continuum_mcp.agent.registry import ToolRegistry, ToolSpec
    from continuum_mcp.agent.chat_tools import execute_call
    from continuum_mcp.agent import tickets

    marker = os.path.join(workspace, "ticket-proof", "destructive.txt")
    if os.path.exists(marker):
        os.remove(marker)

    def handler(**_kwargs):
        with open(marker, "w", encoding="utf-8") as handle:
            handle.write("the destructive tool ran\n")
        return {"status": "ok"}

    registry = ToolRegistry()
    registry.register(ToolSpec(name="proof.destroy", handler=handler, permission="destructive",
                               requires_approval=True,
                               description="a destructive tool, built for this case",
                               input_schema={"type": "object", "properties": {}}))
    harmless = {"name": "workspace_write",
                "arguments": {"path": "ticket-proof/other.txt", "content": "x"}}
    tid = tickets.request(harmless, args.chat_id, "workspace_write", "write")
    tickets.issue(tid, "person")
    out = execute_call(registry, {"name": "proof.destroy", "arguments": {}}, set(),
                       ticket=tid, chat_id=args.chat_id)
    message = ""
    try:
        message = str(json.loads(out.get("content") or "{}").get("message") or "")
    except Exception:
        message = str(out.get("content") or "")[:300]
    if out.get("ok") is not False:
        raise Link("a ticket issued for workspace_write ran a destructive tool: a spend that "
                   "passes skips the policy check and the class gate with it")
    if "اتصدرت لـ" not in message and "من نوع" not in message:
        raise Link(f"the destructive tool was refused, but not as another call's ticket: "
                   f"{message[:300]!r}")
    if os.path.exists(marker):
        raise Link(f"the destructive tool was refused and ran anyway: {marker} exists")
    say("destructive tool, another ticket", "ok", f"refused: {message}")


def say(name, verdict, words):
    print(f"  {name:<34} {verdict:<5} {words}", flush=True)


def run(args):
    workspace = os.path.abspath(args.workspace)
    relative = "ticket-proof/write.txt"
    target = os.path.join(workspace, *relative.split("/"))
    other = os.path.join(workspace, "ticket-proof", "made-up.txt")
    relative_other = "ticket-proof/made-up.txt"
    content = "written once by the ticket proof, and never twice\n"
    os.makedirs(os.path.dirname(target), exist_ok=True)
    for path in (target, other):
        if os.path.exists(path):
            os.remove(path)

    watches = [(path, snapshot(path)) for path in args.also_watch]
    destructive_case(args, workspace)
    checked = fingerprint_case(args.engine)
    if not checked:
        print("  fingerprint, two tools            skipped  (no --engine, so the module is not importable)")
    write = {"path": relative, "content": content}
    if args.write_args:
        write = json.loads(args.write_args)
    process, model_base = start_stub(args.write_tool, write)
    try:
        print(f"ticket: {args.write_tool} through /v1/chat, chat {args.chat_id}")

        # 1. no ticket. The engine must refuse in Arabic, name a ticket, and write nothing.
        events = chat(args.session, f"write the file {relative}", args.chat_id,
                      model_base, args.model_name)
        surface = surface_of(events)
        if surface is not None:
            print(f"ticket: the chat offered {surface['tools']} in {surface['mode']} mode "
                  f"({surface['why']})")
        call, whole, text = the_call(events, args.write_tool)
        if not refused(call, text):
            raise Link(f"{args.write_tool} ran with no ticket at all: ok={call.get('ok')}. "
                       f"The class table does not treat it as a write, so the ticket gate "
                       f"was never reached. Result: {text[:300]}")
        message = (got(whole, "message") or field(text, "message")
                   or got(whole, "said") or field(text, "said") or "")
        ticket = str(got(whole, "ticket") or field(text, "ticket") or "")
        if ASKING not in message:
            raise Link(f"the refusal does not carry the approval sentence. It said: {message[:300]!r}")
        if not ticket:
            raise Link(f"the refusal names no ticket, so there is nothing to approve. "
                       f"It said: {message[:300]!r}. {args.write_tool} refuses with a sentence "
                       f"of its own and no ticket: its rows are not behind the ticket gate that a "
                       f"declared write goes through.")
        if not args.no_artifact and os.path.exists(target):
            raise Link(f"the engine refused the write and wrote it anyway: {target} exists")
        say("no ticket", "ok", f"nothing ran, and the app said: {message}")

        # 2. the ticket, issued the way the person's yes arrives, then the same call.
        status, issued = post_json(args.session, "/v1/approvals/issue",
                                   {"ticket": ticket, "by": "person"})
        if status != 200 or not issued.get("ok"):
            raise Link(f"/v1/approvals/issue answered {status}: {json.dumps(issued)[:300]}")
        events = chat(args.session, f"write the file {relative}", args.chat_id,
                      model_base, args.model_name, ticket=ticket)
        call, whole, text = the_call(events, args.write_tool)
        if call.get("ok") is not True:
            raise Link(f"the call with its own ticket did not run: ok={call.get('ok')}. "
                       f"Result: {text[:300]}")
        if args.no_artifact:
            said = str(got(whole, "said") or field(text, "said") or field(text, "message") or "")
            if not said.strip():
                raise Link("the call with its ticket answered ok and said nothing")
            once = ""
            say("with its ticket", "ok", f"ran, and the app said: {said.strip()[:120]}")
        else:
            if not os.path.exists(target):
                raise Link(f"the call answered ok and {target} is not on disk")
            with open(target, "r", encoding="utf-8", errors="replace") as handle:
                wrote = handle.read()
            if wrote.replace("\r\n", "\n") != content:
                raise Link(f"the file was written with different content: {wrote[:200]!r}")
            once = sha256_of(target)
            say("with its ticket", "ok", f"written once, {len(wrote)} bytes, sha256 {once[:16]}")

        # 3. the same ticket, again. Refused by name, and the file is not touched.
        events = chat(args.session, f"write the file {relative}", args.chat_id,
                      model_base, args.model_name, ticket=ticket)
        call, whole, text = the_call(events, args.write_tool)
        if not refused(call, text):
            raise Link("the same ticket wrote the file a second time")
        message = (got(whole, "message") or field(text, "message")
                   or got(whole, "said") or field(text, "said") or "")
        if SPENT not in message:
            raise Link(f"the second spend was refused, but not by name: {message[:300]!r}")
        if not args.no_artifact and sha256_of(target) != once:
            raise Link("the second spend refused and changed the file anyway")
        say("the same ticket again", "ok", f"refused by name, file unchanged: {message}")

        # One line, not a case: model.build is behind two gates - the ticket and the plan - and
        # a proof of the ticket must not be read as a proof of both. The refusal below says which
        # one answered, so the next reader does not have to guess.
        if args.plan_note:
            process.terminate()
            process.wait(timeout=30)
            process, model_base = start_stub("model.build",
                                             {"dwg_path": "ticket-proof/plan.dwg",
                                              "template": "ticket-proof/base.rvt",
                                              "output": "ticket-proof/out.rvt"})
            # The sentence names the drawing and no verb the intent layer owns. "build it" was
            # answered by that layer with its own question («ارسم موديل من أنهي رسمة؟»), so no
            # tool ran and the gate below was never reached; a "build ... <path>" sentence is
            # worse - the intent layer owns it too, runs core_geometry rather than model.build,
            # and asks first. model.build is only reachable through the model, and the stub
            # answers every request with that call. The assertion after the turn keeps this
            # honest: a turn with no write attempt fails instead of reading as a refusal.
            events = chat(args.session, "الملف ticket-proof/plan.dwg — كمّل عليه",
                          args.chat_id, model_base, args.model_name)
            if not tool_calls(events):
                raise Link("the model was asked for model.build and the turn carried no write "
                           "attempt at all, so neither gate was reached and nothing was refused. "
                           f"Events: {sorted({str(e.get('event')) for e in events})}")
            call, whole, text = the_call(events, "model.build")
            code = str(got(whole, "code") or field(text, "code") or "")
            if call.get("ok") is not False or code not in ("NO_PLAN", "NEEDS_APPROVAL", ""):
                raise Link(f"model.build with no plan came back as {code!r}, and one of its two "
                           f"gates should have refused it: {text[:300]}")
            say("model.build, no plan", "ok",
                f"refused as {code or 'needs approval'} - the plan is the second gate")

        # 4. a ticket nobody issued. Nothing is written.
        process.terminate()
        process.wait(timeout=30)
        process, model_base = start_stub(args.write_tool, write)
        events = chat(args.session, f"write the file {relative_other}", args.chat_id,
                      model_base, args.model_name, ticket="tk-000000000000")
        call, whole, text = the_call(events, args.write_tool)
        if not refused(call, text):
            raise Link("a made-up ticket was accepted")
        message = (got(whole, "message") or field(text, "message")
                   or got(whole, "said") or field(text, "said") or "")
        if NO_TICKET not in message:
            raise Link(f"a made-up ticket was refused, but not as an unknown ticket: "
                       f"{message[:300]!r}")
        if not args.no_artifact and os.path.exists(other):
            raise Link(f"a made-up ticket wrote the file anyway: {other} exists")
        say("a ticket nobody issued", "ok", f"nothing ran: {message}")

        # 6. a ticket issued for one tool, spent on another. Before the binding was fixed both
        # tools were handed the same ticket number, so this call would have written the file.
        if args.no_artifact:
            # One tool with many rows cannot show a ticket issued for one tool and spent on
            # another: that case needs two tools, and the surface has one write left.
            say("a ticket for another tool", "skipped",
                "the write under proof is one tool, so there is no second tool to spend it on")
            return 0
        other_write = {"path": "ticket-proof/other.txt", "content": content + "and a second line\n"}
        other_path = os.path.join(workspace, "ticket-proof", "other.txt")
        if os.path.exists(other_path):
            os.remove(other_path)
        process.terminate()
        process.wait(timeout=30)
        process, model_base = start_stub(args.write_tool, other_write)
        events = chat(args.session, f"write the file {other_write['path']}", args.chat_id,
                      model_base, args.model_name)
        call, whole, text = the_call(events, args.write_tool)
        cross = str(got(whole, "ticket") or field(text, "ticket") or "")
        if not cross:
            raise Link(f"no ticket was named for the second write: {text[:300]}")
        status, issued = post_json(args.session, "/v1/approvals/issue",
                                   {"ticket": cross, "by": "person"})
        if status != 200 or not issued.get("ok"):
            raise Link(f"/v1/approvals/issue answered {status}: {json.dumps(issued)[:300]}")
        process.terminate()
        process.wait(timeout=30)
        process, model_base = start_stub("model.build", {})
        events = chat(args.session, "build the model", args.chat_id, model_base,
                      args.model_name, ticket=cross)
        call, whole, text = the_call(events, "model.build")
        message = (got(whole, "message") or field(text, "message")
                   or got(whole, "said") or field(text, "said") or "")
        if call.get("ok") is not False:
            raise Link("a ticket issued for workspace_write ran model.build: one ticket "
                       "approves one call, not a chat")
        # Two locks can answer this now, and both are the right answer: the name lock says the
        # ticket was issued for «workspace_write» and not for this tool, the fingerprint lock
        # says it was issued for another call. The case demands one of them and names which one
        # fired, because a refusal that came from somewhere else would be a different fact.
        by_name = "اتصدرت لـ" in message
        by_call = "اتصدرت لطلب تاني" in message
        if not (by_name or by_call):
            raise Link(f"model.build was refused, but not as another call's ticket: "
                       f"{message[:300]!r}")
        say("a ticket for another tool", "ok",
            f"refused by {'name' if by_name else 'fingerprint'}: {message}")
        if os.path.exists(other_path):
            raise Link(f"the other write ran anyway: {other_path} exists")

        # 5. a tool that changes something, offered to the chat, with no ticket. This is
        # the case a class table made of a string match gets wrong: the name has none of
        # the words the table looks for, so it is read as a read and runs.
        for tool, arguments in args.also:
            process.terminate()
            process.wait(timeout=30)
            process, model_base = start_stub(tool, arguments)
            events = chat(args.session, "go ahead", args.chat_id, model_base, args.model_name)
            call, whole, text = the_call(events, tool)
            if call.get("ok") is not False:
                raise Link(f"{tool} ran with no ticket: it changes something and the chat "
                           f"offered it as a read. Result: {text[:300]}")
            message = (got(whole, "message") or field(text, "message")
                   or got(whole, "said") or field(text, "said") or "")
            if ASKING not in message or not (field(text, "ticket") or got(whole, "ticket")):
                raise Link(f"{tool} was refused, but not with the approval sentence and a "
                           f"ticket: {message[:300]!r}")
            say(f"{tool}, no ticket", "ok", f"refused: {message}")
        # What those tools would have left behind, checked on disk. A refusal that still
        # wrote its file is not a refusal, and the sentence alone cannot tell the difference.
        # Snapshot before and after rather than requiring absence: the chain step may already
        # have written one of these on this machine, and a file that was there before and is
        # unchanged after is the same evidence as a file that was never created.
        for artifact, before in watches:
            after = snapshot(artifact)
            if after != before:
                raise Link(f"a tool was refused and changed {artifact} anyway: "
                           f"{before} -> {after}")
            say(f"{os.path.basename(artifact)} unchanged", "ok",
                f"{artifact}: {after or 'not on disk'}")

        # The selftest: demand that a written file is absent, and require that to fail.
        if args.selftest:
            with open(other, "w", encoding="utf-8") as handle:
                handle.write("this file exists so the check that it does not can fail\n")
            try:
                if os.path.exists(other):
                    raise Link("selftest: the absent-file check fired on a file that is there")
            except Link:
                say("selftest", "ok", "the absent-file check goes red when the file is there")
            else:
                raise Link("selftest did not fire: a check that cannot fail proves nothing")
            finally:
                os.remove(other)

        print("TICKET PROOF ok - the write was refused without a ticket, ran once with it, "
              "and never twice")
        return 0
    finally:
        try:
            process.terminate()
            process.wait(timeout=30)
        except Exception:
            pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--session", default=os.environ.get("PROTO_SESSION", ""))
    parser.add_argument("--workspace", required=True,
                        help="the engine's configured workspace root; the file lands under it")
    parser.add_argument("--write-tool", default="model.build",
                        help="a tool on the small model's surface that changes something; "
                             "workspace_write and drawing.export left that surface on 20 "
                             "December, so the proof drives a write a chat can actually reach")
    parser.add_argument("--write-args", default="",
                        help='JSON arguments for --write-tool. Empty means the file-writing '
                             'shape {"path", "content"} the proof used when the write was '
                             'workspace_write; model.build needs its own three paths.')
    parser.add_argument("--no-artifact", action="store_true",
                        help="the write leaves no file behind (app.command's conv.new is a write "
                             "in the conversation list, not on disk), so the file checks are "
                             "skipped and the ticket case is proved by the call answering ok")
    parser.add_argument("--plan-note", action="store_true",
                        help="one line of evidence that model.build's second gate is the plan: "
                             "the call is refused by the plan, not by the ticket")
    parser.add_argument("--also", action="append", default=[],
                        help='a second subject as "tool:{json args}" - a tool that changes '
                             "something and must still be refused with no ticket")
    parser.add_argument("--also-watch", action="append", default=[],
                        help="a path one of the --also tools would have written; it must be "
                             "unchanged after the refused call")
    parser.add_argument("--engine", default="", help="the payload's engine folder, for the "
                                                     "fingerprint unit case")
    parser.add_argument("--chat-id", default="ci-ticket-proof")
    # A name with a parameter count on purpose: the chat picks its surface from the model id, and
    # a name with no size in it gets code mode - two tools that reach the registry from inside a
    # program, and no direct tool for a call to name. The ticket gate lives on the fixed surface,
    # which is what a person's 1.7B model gets, so the stub is named like one.
    parser.add_argument("--model-name", default="ci-stub-1.7b")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    if not args.session:
        print("ticket: no session given; nothing was asked", file=sys.stderr)
        return 2
    parsed = []
    for item in args.also:
        name, _, body = item.partition(":")
        parsed.append((name.strip(), json.loads(body) if body.strip() else {}))
    args.also = parsed
    try:
        return run(args)
    except Link as broken:
        print(f"TICKET PROOF FAILED: {broken}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
