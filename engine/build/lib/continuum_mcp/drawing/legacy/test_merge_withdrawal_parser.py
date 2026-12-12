#!/usr/bin/env python3
"""M2: a half-written last line must not lose the withdrawal route.

The withdrawal route comes from the mid tree; the in-flight line handling comes from the 12-08
parser. This fixture puts them together: a paused run, an answer that creates a decision, a
withdrawal that removes it, and a run log whose last line is half written the whole time.

Revert either half and this fails: without the route the withdrawal is refused as unknown; with a
parser that treats a half-written line as damage, run.status reports LOG_DAMAGED over a log whose
only unreadable line is the one still being written.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import defect_support as support


def main():
    base, stub, dwg = support.make_base("paused")
    server = support.load_server(base, stub, timeout=20)
    result = support.run_planned(server, base, "build", output=os.path.join(base, "out", "result.rvt"),
                            project="tower")
    run_id = result.get("run_id") or ""
    pending = result.get("questions") or []
    question_id = ((pending[0].get("question") or {}).get("question_id")
                    if pending else "")

    answered = server.tool_questions_answer({"run_id": run_id, "question_id": question_id,
                                             "answer": "wall", "answered_by": "amr"})
    decisions = server.qpath.project_decisions(base, "tower", "")

    log = os.path.join(base, "runs", run_id, "run.log")
    with open(log, "a", encoding="utf-8") as handle:
        handle.write('{"step": "job", "status": "COMP')

    withdrawn = server.tool_questions_answer({"run_id": run_id, "question_id": "",
                                              "answer": "withdraw", "answered_by": "amr",
                                              "layer": "S-WALL", "project": "tower"})
    status = server.tool_run_status({"run_id": run_id})
    after = server.qpath.project_decisions(base, "tower", "")

    checks = [
        ("the question was asked and is pending", bool(question_id), question_id),
        ("the answer was accepted", answered.get("status") in ("ok", "question", "answered"),
         json.dumps(answered)[:160]),
        ("a decision exists to withdraw", bool(decisions), decisions),
        ("the withdrawal is recorded", withdrawn.get("outcome") == "withdrawn",
         json.dumps(withdrawn)[:160]),
        ("the withdrawal names the decision it removes",
         bool(withdrawn.get("supersedes_decision_id")), withdrawn.get("supersedes_decision_id")),
        ("the layer has no decision in force afterwards", "S-WALL" not in (after or {}), after),
        ("run.status does not call the log damaged", status.get("log_damaged") is False,
         status.get("log_damaged")),
        ("run.status does not answer LOG_DAMAGED", status.get("code") != "LOG_DAMAGED",
         status.get("code")),
        ("run.status still reports the pause", status.get("status") == "paused",
         status.get("status")),
    ]
    return support.report(checks)


if __name__ == "__main__":
    sys.exit(main())
