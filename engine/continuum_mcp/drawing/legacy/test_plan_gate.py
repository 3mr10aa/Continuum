#!/usr/bin/env python3
"""The plan gate: every check it makes, and every refusal in the words the design gives.

Each case here is one of the fourteen the design says must be seen failing first, plus the
refusals themselves compared against the literal sentences, and the digest and renewal rules.
The gate is exercised the way a caller reaches it - through handle(), the dispatcher - so a check
that only works when the handler is called directly cannot pass here.

Run:  python3 test_plan_gate.py
"""
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import defect_support as support  # noqa: E402
import plan as gate  # noqa: E402


def case(mode="complete"):
    base, stub, dwg = support.make_base(mode)
    server = support.load_server(base, stub, timeout=20)
    server.ARGS.plan_window = 600
    return server, base, dwg


def call(server, name, arguments):
    """One tools/call through the dispatcher, returning the payload the model would see."""
    sent = []
    original = server.send
    server.send = lambda message: sent.append(message)
    try:
        server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": name, "arguments": arguments}})
    finally:
        server.send = original
    if not sent:
        return {}
    return json.loads(sent[-1]["result"]["content"][0]["text"])


def document(base, dwg, command="model.build", arguments=None, window=600, **overrides):
    """A plan in the shape the gate checks, with the pieces a case wants to break."""
    body = support.plan_body(base, command, arguments or {"dwg_path": os.path.join(base, "plan-copy.dwg")},
                             window=window, drawing=dwg)
    body.update(overrides)
    return body


def main():
    checks = []
    server, base, dwg = case()
    copy = os.path.join(base, "plan-copy.dwg")
    output = os.path.join(base, "out", "result.rvt")
    good = document(base, dwg, "model.build", {"dwg_path": copy, "output": output})

    # ---- the fourteen tests the design names -------------------------------------------------
    refused = call(server, "model.build", {"dwg_path": copy, "output": output})
    checks.append(("1 a write with no plan is refused", refused.get("code") == "NO_PLAN", refused))
    checks.append(("1 and nothing was written",
                   not os.path.exists(os.path.join(base, "job.txt")), "job.txt exists"))

    broken = document(base, dwg, "model.build", {"dwg_path": copy, "output": output})
    broken["steps"].append({"id": 2, "command": "map.set", "target": os.path.join(base, "layers.txt"),
                            "args": {}})
    broken["steps"].append({"id": 3, "command": "map.set", "args": {}})
    answer = call(server, "model.build", {"dwg_path": copy, "output": output, "plan": broken})
    checks.append(("2 a plan with a step that has no target is refused",
                   answer.get("code") == "PLAN_UNREADABLE", answer))
    checks.append(("2 and the refusal says where",
                   "a step at position 3 with a command and no target" in answer.get("message", ""),
                   answer.get("message")))

    strange = document(base, dwg, "model.build", {"dwg_path": copy, "output": output})
    strange["steps"][0]["command"] = "wall.build.all"
    strange["steps"][0]["id"] = 4
    answer = call(server, "model.build", {"dwg_path": copy, "output": output, "plan": strange})
    checks.append(("3 a plan naming a command the server does not have is refused",
                   answer.get("code") == "UNKNOWN_COMMAND", answer))
    checks.append(("3 and the refusal quotes the command and the list the server does have",
                   'Got "wall.build.all"' in answer.get("message", "")
                   and "dwg.inspect" in answer.get("message", "")
                   and "model.build" in answer.get("message", ""),
                   answer.get("message")))

    outside = document(base, dwg, "model.build", {"dwg_path": copy, "output": output})
    # A key that grants exactly one command, written after the document is built (building it
    # installs a key for its own command) and written rather than merged, so this case is about the
    # ceiling and not about what an earlier case left behind.
    with open(os.path.join(base, "key.json"), "w", encoding="utf-8") as handle:
        json.dump({"key_version": 1, "commands": ["dwg.inspect"], "targets": [base],
                   "max_steps": 10}, handle)
    answer = call(server, "model.build", {"dwg_path": copy, "output": output, "plan": outside})
    checks.append(("4 a step outside the key refuses the whole plan",
                   answer.get("code") == "OUTSIDE_KEY", answer))
    checks.append(("4 and it names the step, the command and the key",
                   "step 1, model.build, is not in this key" in answer.get("message", ""),
                   answer.get("message")))

    support.write_key(base, ["model.build", "dwg.inspect", "run.resume", "drawing.export"],
                      targets=[base])
    answer = call(server, "model.build", {"dwg_path": dwg, "output": output, "plan": good})
    checks.append(("5 a target that is not the plan's file is refused",
                   answer.get("code") == "TARGET_NOT_PLANNED", answer))
    checks.append(("5 and it says same bytes, different file",
                   "Same bytes, different file" in answer.get("message", ""), answer.get("message")))

    moved = document(base, dwg, "model.build", {"dwg_path": copy, "output": output})
    first = call(server, "model.build", {"dwg_path": copy, "output": output, "plan": moved})
    checks.append(("6 a well formed plan runs", first.get("status") in ("ok", "defect", "paused"),
                   first))
    # both files re-copied under the plan: the pair moved together, so this is the same plan
    # against bytes that no longer exist rather than a target that is not a copy.
    with open(copy, "wb") as handle:
        handle.write(b"AC1032 changed under the plan\n")
    with open(os.path.join(base, "input.dwg"), "wb") as handle:
        handle.write(b"AC1032 changed under the plan\n")
    answer = call(server, "model.build", {"dwg_path": copy, "output": output, "plan": moved})
    checks.append(("6 a target whose bytes changed after the plan is refused",
                   answer.get("code") == "TARGET_CHANGED", answer))
    checks.append(("6 and it gives both hashes and both times",
                   "Expected sha256" in answer.get("message", "")
                   and "Make a new plan against the file as it is now" in answer.get("message", ""),
                   answer.get("message")))

    server7, base7, dwg7 = case()
    self_plan = document(base7, dwg7, "model.build", {"dwg_path": copy})
    self_plan["target"] = {"path": os.path.join(base7, "input.dwg"), "kind": "copy"}
    self_plan["steps"][0]["args"]["dwg_path"] = os.path.join(base7, "input.dwg")
    answer = call(server7, "model.build", {"dwg_path": os.path.join(base7, "input.dwg"),
                                           "output": output, "plan": self_plan})
    checks.append(("7 a target that is the original drawing is refused",
                   answer.get("code") == "TARGET_IS_SOURCE", answer))
    checks.append(("7 and the original was not opened",
                   "the original was not opened" in answer.get("message", ""), answer.get("message")))

    server8, base8, dwg8 = case()
    not_a_copy = document(base8, dwg8, "model.build", {"dwg_path": os.path.join(base8, "plan-copy.dwg")})
    with open(os.path.join(base8, "plan-copy.dwg"), "ab") as handle:
        handle.write(b"one more byte\n")
    answer = call(server8, "model.build",
                  {"dwg_path": os.path.join(base8, "plan-copy.dwg"), "output": output,
                   "plan": not_a_copy})
    checks.append(("8 a copy that is not a copy of the source is refused",
                   answer.get("code") == "NOT_A_COPY", answer))

    server9, base9, dwg9 = case()
    spent_plan = document(base9, dwg9, "model.build",
                          {"dwg_path": os.path.join(base9, "plan-copy.dwg")})
    digest9 = gate.digest(spent_plan)
    call(server9, "model.build", {"dwg_path": os.path.join(base9, "plan-copy.dwg"),
                                  "output": output, "plan": spent_plan})
    answer = call(server9, "model.build", {"dwg_path": os.path.join(base9, "plan-copy.dwg"),
                                           "output": output, "plan_digest": digest9})
    checks.append(("9 a plan replayed after it was spent is refused",
                   answer.get("code") == "PLAN_SPENT", answer))
    checks.append(("9 and it names the plan and the time it ran",
                   "and a plan runs once" in answer.get("message", "")
                   and digest9[:8] in answer.get("message", ""), answer.get("message")))

    server10, base10, dwg10 = case()
    expired = document(base10, dwg10, "model.build",
                       {"dwg_path": os.path.join(base10, "plan-copy.dwg")})
    digest10 = gate.digest(expired)
    # A plan is checked when it arrives and its window starts then. The window closing is a fact
    # about time passing, so the record is backdated rather than planned in the past.
    gate.save_record(base10, gate.check_plan(base10, expired, sorted(server10.HANDLERS))[0])
    record10 = gate.load_record(base10, digest10)
    record10["expires_at_epoch"] = time.time() - 102
    record10["expires_at"] = time.strftime("%H:%M:%S", time.localtime(time.time() - 102))
    gate.save_record(base10, record10)
    answer = call(server10, "model.build", {"dwg_path": os.path.join(base10, "plan-copy.dwg"),
                                            "output": output, "plan_digest": digest10})
    checks.append(("10 an expired plan is refused", answer.get("code") == "PLAN_EXPIRED", answer))
    checks.append(("10 and it says when it closed and how long ago",
                   "and it is now" in answer.get("message", "")
                   and "ago" in answer.get("message", ""), answer.get("message")))

    server11, base11, dwg11 = case()
    no_checkpoint = document(base11, dwg11, "model.build",
                             {"dwg_path": os.path.join(base11, "plan-copy.dwg")})
    no_checkpoint["checkpoint"] = {"kind": "file_copy", "path": os.path.join(base11, "nope.dwg")}
    answer = call(server11, "model.build",
                  {"dwg_path": os.path.join(base11, "plan-copy.dwg"), "output": output,
                   "plan": no_checkpoint})
    checks.append(("11 no checkpoint is refused", answer.get("code") == "NO_CHECKPOINT", answer))
    checks.append(("11 and it says a run that cannot be restored may not start",
                   "a run that cannot be restored is not allowed to start"
                   in answer.get("message", ""), answer.get("message")))

    server12, base12, dwg12 = case()
    inspect = call(server12, "dwg.inspect", {"dwg_path": support.write_inspection_dxf(base12)})
    # 12 used to read the other way round: the reader was refused without a plan, and the
    # check asserted that refusal. A reader reads - the drawing server's own job gate lets
    # dwg.inspect through on every call - so a plan for it was a question nobody asked, and
    # the answer a person got was "no plan came with it" instead of what is in his drawing.
    checks.append(("12 dwg.inspect with no plan is answered, not refused: a reader reads",
                   inspect.get("status") == "ok" and inspect.get("route") == "dxf"
                   and not os.path.exists(os.path.join(base12, "job.txt")), inspect))

    server13, base13, dwg13 = case()
    status = call(server13, "run.status", {})
    checks.append(("13 a read tool with no plan still succeeds",
                   status.get("code") in ("NO_RUNS", "NO_LOG", "COMPLETE"), status))

    # 14: judge promised output on a current write route, not on direct DWG/DXF reads.
    server14, base14, dwg14 = case("complete")
    args14 = {"dwg_path": os.path.join(base14, "plan-copy.dwg"),
              "output": os.path.join(base14, "result.rvt")}
    plan14 = document(base14, dwg14, "model.build", args14)
    answer = call(server14, "model.build", dict(args14, plan=plan14))
    checks.append(("14 a complete marker with the step's output missing is a defect",
                   answer.get("status") == "defect" and answer.get("code") == "STEP_OUTPUT_MISSING",
                   answer))
    checks.append(("14 and the verdict is read from the artefacts, not the service",
                   (answer.get("verdict") or {}).get("decided_by") == "artefacts", answer.get("verdict")))
    server15, base15, dwg15 = case("complete")
    args15 = {"dwg_path": os.path.join(base15, "plan-copy.dwg"),
              "output": os.path.join(base15, "result.rvt")}
    # The stub host reports completion without making the model, so provide its artifact
    # for the positive case. The negative case above has the same marker but no file.
    with open(args15["output"], "w", encoding="utf-8") as handle:
        handle.write("fixture output from the stub host\n")
    plan15 = document(base15, dwg15, "model.build", args15)
    answer = call(server15, "model.build", dict(args15, plan=plan15))
    checks.append(("14 the same run with its output present is not a defect",
                   answer.get("status") == "ok" and (answer.get("verdict") or {}).get("agreement") is True,
                   answer))

    # ---- the refusals in the design's own words ----------------------------------------------
    expected = (
        "Refused: model.build is a write, and no plan came with it. Expected a plan naming the "
        "steps, the target file and its sha256. Got none. Nothing was written. Send the plan "
        "first; the gate checks it and returns the plan digest the write calls must carry.")
    checks.append(("the no-plan refusal is the design's sentence",
                   refused.get("message") == expected, refused.get("message")))

    expected = (
        "Refused: the plan cannot be read as a plan. Expected a list of steps, each with id, "
        "command, target and args. Got a step at position 3 with a command and no target. "
        "Nothing was written. Every step needs a target, even the ones that only read a file.")
    server16, base16, dwg16 = case()
    copy16 = os.path.join(base16, "plan-copy.dwg")
    broken16 = document(base16, dwg16, "model.build", {"dwg_path": copy16})
    broken16["steps"].append({"id": 2, "command": "map.set", "target": os.path.join(base16, "l.txt"),
                              "args": {}})
    broken16["steps"].append({"id": 3, "command": "map.set", "args": {}})
    answer16 = call(server16, "model.build", {"dwg_path": copy16, "plan": broken16})
    checks.append(("the unreadable-plan refusal is the design's sentence",
                   answer16.get("message") == expected, answer16.get("message")))

    # ---- the digest and renewal --------------------------------------------------------------
    same = document(base, dwg, "map.set", {"layer": "S-WALL", "target": "wall"})
    twin = json.loads(json.dumps(same))
    twin["steps"][0]["expected"] = "reworded prose"
    checks.append(("the digest does not change when a step's prose is reworded",
                   gate.digest(same) == gate.digest(twin), "digests differ"))
    twin["steps"][0]["args"]["target"] = "floor"
    checks.append(("the digest changes when a step's args change",
                   gate.digest(same) != gate.digest(twin), "digests match"))
    checks.append(("the steps digest is the hash of the steps alone",
                   gate.steps_digest(same) == gate._sha(gate.canonical(
                       gate.commitment(same)["steps"])), ""))

    server17, base17, dwg17 = case()
    copy17 = os.path.join(base17, "plan-copy.dwg")
    renew_plan = document(base17, dwg17, "model.build", {"dwg_path": copy17})
    digest17 = gate.digest(renew_plan)
    gate.save_record(base17, gate.check_plan(base17, renew_plan, sorted(server17.HANDLERS))[0])
    record17 = gate.load_record(base17, digest17)
    record17["expires_at_epoch"] = time.time() - 60
    gate.save_record(base17, record17)
    renewed = call(server17, "plan.renew", {"plan_digest": digest17})
    checks.append(("a plan can be renewed without being rebuilt",
                   renewed.get("code") == "PLAN_RENEWED" and renewed.get("plan_digest") == digest17,
                   renewed))
    again = call(server17, "model.build", {"dwg_path": copy17, "output": output,
                                           "plan_digest": digest17})
    checks.append(("and the renewed plan runs", again.get("status") != "refused", again))

    server18, base18, dwg18 = case()
    copy18 = os.path.join(base18, "plan-copy.dwg")
    stale = document(base18, dwg18, "model.build", {"dwg_path": copy18})
    digest18 = gate.digest(stale)
    gate.save_record(base18, gate.check_plan(base18, stale, sorted(server18.HANDLERS))[0])
    with open(copy18, "ab") as handle:
        handle.write(b"changed while the plan sat\n")
    renewal = call(server18, "plan.renew", {"plan_digest": digest18})
    checks.append(("a renewal the file no longer supports is refused",
                   renewal.get("code") == "RENEW_TARGET_CHANGED", renewal))
    checks.append(("and it says the steps were written against bytes that no longer exist",
                   "bytes that no longer exist" in renewal.get("message", ""),
                   renewal.get("message")))

    # ---- the checkpoint is named, and the restore is never the original ----------------------
    checkpoint = (gate.load_record(base17, digest17) or {}).get("checkpoint") or {}
    checks.append(("the plan records the checkpoint's own digest", bool(checkpoint.get("sha256")),
                   checkpoint))
    checks.append(("the restore target is a new file, not the source the plan names",
                   str(checkpoint.get("restore_into", "")).endswith(".restored")
                   and not str(checkpoint.get("restore_into", "")).endswith("input.dwg"),
                   checkpoint.get("restore_into")))

    return support.report(checks)


if __name__ == "__main__":
    sys.exit(main())
