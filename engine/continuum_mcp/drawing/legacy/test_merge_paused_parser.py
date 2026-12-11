#!/usr/bin/env python3
"""M1: PAUSED must survive the newer log parser.

The merged parser is the 12-08 one: it reads a byte-order mark, holds a half-written last line in
flight, and counts lines it cannot read as damage. The PAUSED marker comes from the other tree.
This fixture writes a log the way a real add-in does - a byte-order mark, a question, PAUSED, and a
last line that is still being written - and requires all of it to be read at once: the pause is
seen, the half-written line is not damage, and run.status says paused.

Revert the merge in either direction and this fails: drop PAUSED from read_log and the run reads as
running; use the older parser and the byte-order mark loses the first line and the half-written
line is counted as damage.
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
    log = os.path.join(base, "runs", run_id, "run.log")

    question = json.dumps({"step": "layer:S-WALL", "status": "QUESTION",
                           "detail": "question=Q-LAYER-TARGET|gap=layer_unmapped|layer=S-WALL"
                                     "|count=4|classes=Polyline"})
    coverage = json.dumps({"step": "job", "status": "coverage",
                           "detail": "coverage: created_curves=0 refused_curves=0 questions_open=1 "
                                     "read=4"})
    paused = json.dumps({"step": "job", "status": "PAUSED",
                         "detail": "paused on 1 unanswered layer(s): S-WALL"})
    # The byte-order mark, and a last line with no newline: a log being written as it is read.
    with open(log, "w", encoding="utf-8") as handle:
        handle.write("\ufeff" + coverage + "\n" + question + "\n" + paused + "\n"
                     + '{"step": "job", "status": "COMP')

    state = server.read_log(log)
    status = server.tool_run_status({"run_id": run_id})
    checks = [
        ("the PAUSED marker is read", state.get("paused") is True, state.get("paused")),
        ("the run is not called complete", state.get("complete") is False, state.get("complete")),
        ("the byte-order mark did not cost the first line", state.get("coverage") is not None,
         state.get("coverage")),
        ("the half-written last line is in flight, not damage", state.get("in_flight") is True,
         state.get("in_flight")),
        ("no line is counted as malformed", state.get("malformed_count") == 0,
         state.get("malformed_count")),
        ("run.status says paused", status.get("status") == "paused", status.get("status")),
        ("run.status names PAUSED", status.get("code") == "PAUSED", status.get("code")),
        ("run.status does not call the log damaged", status.get("log_damaged") is False,
         status.get("log_damaged")),
        ("run.status reports zero malformed lines", status.get("malformed_lines") == 0,
         status.get("malformed_lines")),
    ]
    return support.report(checks)


if __name__ == "__main__":
    sys.exit(main())
