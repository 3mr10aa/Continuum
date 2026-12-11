#!/usr/bin/env python3
"""A decision has to reach the add-in on every build, not only the run that answered it.

Four defects, each with its own check: a project decision that never reaches the job file of a later
build (A), a decision reused after the drawing changed under it (B), a correction outvoted by the
first row (C), and a paused run that reports itself complete (D).
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import defect_support as support  # noqa: E402
SERVER = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "server.py")
FAILS = []
CHECKS = [0]

FAKE = r"""#!/bin/sh
JOB=__BASE__/job.txt
LOG=$(sed -n 's/^log=//p' "$JOB")
mkdir -p $(dirname "$LOG")
created=0
asked=0
for L in S-WALL S-BEAM; do
  T=$(sed -n "s/^map\.$L=//p" "$JOB")
  if [ -n "$T" ]; then
    created=$((created+1))
    echo "{\"step\":\"element\",\"status\":\"ELEMENT\",\"detail\":\"element_id=$created|kind=$T|rule=R-WALL|layer=$L|handle=$L-1\"}" >> "$LOG"
  elif [ $asked -lt 5 ]; then
    asked=$((asked+1))
    echo "{\"step\":\"layer:$L\",\"status\":\"QUESTION\",\"detail\":\"question=Q-LAYER-TARGET|layer=$L|count=3|classes=Line\"}" >> "$LOG"
  fi
done
if [ $asked -gt 0 ]; then
  echo "{\"step\":\"job\",\"status\":\"PAUSED\",\"detail\":\"paused with $asked question(s) open\"}" >> "$LOG"
fi
echo "{\"step\":\"job\",\"status\":\"coverage\",\"detail\":\"coverage: created_curves=$created refused_curves=0 questions_open=$asked read=2\"}" >> "$LOG"
echo "{\"step\":\"job\",\"status\":\"COMPLETE\",\"detail\":\"ok\"}" >> "$LOG"
"""


def check(name, condition, detail=""):
    CHECKS[0] += 1
    print(("PASS  " if condition else "FAIL  ") + name + (("  -> " + detail) if detail and not condition else ""))
    if not condition:
        FAILS.append(name)


class Harness:
    def __init__(self):
        self.root = tempfile.mkdtemp(prefix="scope-")
        self.base = os.path.join(self.root, "state")
        os.makedirs(self.base)
        self.dwg = os.path.join(self.root, "plan.dwg")
        self.write_dwg(b"AC1032 revision one\n")
        fake = os.path.join(self.root, "fake_revit.sh")
        open(fake, "w").write(FAKE.replace("__BASE__", self.base))
        os.chmod(fake, 0o755)
        self.proc = subprocess.Popen(
            [sys.executable, SERVER, "--base", self.base,
             "--revit-exe", fake, "--timeout", "20"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.next_id = 0
        self.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "scope", "version": "0"}})
        self.call("notifications/initialized", notify=True)

    def write_dwg(self, payload):
        with open(self.dwg, "wb") as handle:
            handle.write(payload)

    def call(self, method, params=None, notify=False):
        if method == "tools/call":
            params = support.with_plan(self.base, params, self.dwg)
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        if not notify:
            self.next_id += 1
            message["id"] = self.next_id
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()
        if notify:
            return None
        return json.loads(self.proc.stdout.readline())

    def tool(self, name, arguments):
        response = self.call("tools/call", {"name": name, "arguments": arguments})
        return json.loads(response["result"]["content"][0]["text"])

    def job(self):
        path = os.path.join(self.base, "job.txt")
        return open(path).read() if os.path.exists(path) else ""

    def answer_all(self, run_id, value):
        pending = self.tool("questions.pending", {"run_id": run_id})
        items = pending.get("pending") or []
        for item in items:
            self.tool("questions.answer", {"run_id": run_id, "question_id": item["question_id"],
                                           "answer": value, "answered_by": "amr",
                                           "layer": (item.get("gap") or {}).get("layer")})
        return [item["gap"]["layer"] for item in items]

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=10)


def main():
    h = Harness()

    # A: a project decision has to reach a later build of the same drawing.
    first = h.tool("model.build", {"dwg_path": h.dwg, "project": "tower"})
    run_id = first["run_id"]
    h.answer_all(run_id, "wall")
    resumed = h.tool("run.resume", {"run_id": run_id})
    check("A0 the answered run itself converges",
          int(resumed["manifest"]["counts"]["created"]) == 2, json.dumps(resumed.get("manifest"))[:200])

    second = h.tool("model.build", {"dwg_path": h.dwg, "project": "tower"})
    job = h.job()
    check("A1 a fresh build in the same project writes the resolved mappings into job.txt",
          "map.S-WALL=wall" in job and "map.S-BEAM=wall" in job, job)
    check("A2 that build creates what the answered run created",
          int(second["manifest"]["counts"]["created"]) == 2, json.dumps(second.get("manifest"))[:200])
    check("A3 and it asks nothing",
          int(second["manifest"]["counts"]["questions_open"]) == 0, json.dumps(second.get("manifest"))[:200])

    # G: a drawing the server has seen converges with no questions needed. The model stays in the
    # loop; what learning removes is the interruption, not the understanding layer.
    resolution = second["manifest"].get("resolution") or {}
    check("G0 a learned drawing needs no question and says so",
          resolution.get("needed_a_question") == 0 and resolution.get("questions_pending") == 0,
          json.dumps(resolution))
    check("G1 and reports curves resolved without a question on the curve denominator",
          resolution.get("resolved_without_a_question") == 2
          and resolution.get("candidate_curves") == 2, json.dumps(resolution))
    first_resolution = first["manifest"].get("resolution") or {}
    check("G2 a drawing it had not seen is distinguishable from one it had",
          first_resolution.get("needed_a_question") != resolution.get("needed_a_question"),
          json.dumps(first_resolution))

    # B: the drawing changed under the decision, so the decision no longer applies.
    h.write_dwg(b"AC1032 revision two, different bytes entirely\n")
    third = h.tool("model.build", {"dwg_path": h.dwg, "project": "tower"})
    job3 = h.job()
    check("B1 a changed drawing hash invalidates the old mapping",
          "map.S-WALL=wall" not in job3, job3)
    check("B2 so the layers are asked again",
          int(third["manifest"]["counts"]["questions_open"]) == 2, json.dumps(third.get("manifest"))[:200])

    # C: a correction has to win over the row it corrects.
    h.write_dwg(b"AC1032 revision three\n")
    run_c = h.tool("model.build", {"dwg_path": h.dwg, "project": "tower"})["run_id"]
    h.answer_all(run_c, "wall")
    h.tool("run.resume", {"run_id": run_c})
    revised = h.tool("questions.answer", {"run_id": run_c, "question_id": "", "answer": "column",
                                          "answered_by": "amr", "layer": "S-BEAM"})
    check("C0 a revision is accepted and names the decision it replaces",
          revised.get("outcome") == "revised" and revised.get("supersedes_decision_id"),
          json.dumps(revised)[:200])
    h.tool("model.build", {"dwg_path": h.dwg, "project": "tower"})
    check("C1 the corrected value is the one applied", "map.S-BEAM=column" in h.job(), h.job())
    check("C2 the value it corrected is gone", "map.S-BEAM=wall" not in h.job(), h.job())

    # E: a withdrawal is an operation, not a read path without a writer.
    withdrawn = h.tool("questions.answer", {"run_id": run_c, "question_id": "", "answer": "withdraw",
                                            "answered_by": "amr", "layer": "S-BEAM"})
    check("E0 a withdrawal is recorded and names the decision it removes",
          withdrawn.get("outcome") == "withdrawn" and withdrawn.get("supersedes_decision_id"),
          json.dumps(withdrawn)[:200])
    after_withdrawal = h.tool("model.build", {"dwg_path": h.dwg, "project": "tower"})
    job_e = h.job()
    check("E1 a withdrawn decision no longer reaches the job file",
          "map.S-BEAM=" not in job_e, job_e)
    check("E2 and the layer is asked again",
          int(after_withdrawal["manifest"]["counts"]["questions_open"]) >= 1,
          json.dumps(after_withdrawal["manifest"].get("counts"))[:200])

    # F: an answer moves the count a client watches.
    run_f = after_withdrawal["run_id"]
    before_counts = int(after_withdrawal["manifest"]["counts"]["questions_open"])
    pending_f = h.tool("questions.pending", {"run_id": run_f}).get("pending") or []
    if pending_f:
        answered_f = h.tool("questions.answer", {"run_id": run_f,
                                                 "question_id": pending_f[0]["question_id"],
                                                 "answer": "wall", "answered_by": "amr",
                                                 "layer": (pending_f[0].get("gap") or {}).get("layer")})
        check("F0 an answer decrements questions_open",
              int(answered_f["manifest"]["counts"]["questions_open"]) == before_counts - 1,
              json.dumps(answered_f.get("manifest", {}).get("counts"))[:200])

    # D: a paused run is not a completed run.
    h.write_dwg(b"AC1032 revision four\n")
    paused = h.tool("model.build", {"dwg_path": h.dwg, "project": "tower"})
    check("D1 a paused run reports paused, not ok",
          paused.get("status") == "paused" and paused.get("code") != "COMPLETE",
          json.dumps({k: paused.get(k) for k in ("status", "code")}))
    status = h.tool("run.status", {"run_id": paused["run_id"]})
    check("D2 run.status does not call it complete",
          status.get("code") != "COMPLETE" and status.get("status") != "ok",
          json.dumps({k: status.get(k) for k in ("status", "code")}))

    h.close()
    print("\n%d checks, %d failures" % (CHECKS[0], len(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
