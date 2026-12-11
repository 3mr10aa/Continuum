#!/usr/bin/env python3
"""Every answer type has to reach the add-in, and a question is asked even in the old event form.

Defect 1: a correction or a refusal was written to the manifest and never to the job file, so the
add-in asked the same gap again and the run livelocked on a pause instead of converging.
Defect 2: the gap kind was read only from a gap= token, so an add-in written to the older contract
had its loop gap answered by a layer question and its block gap dropped.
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

NEW_FORM = r"""#!/bin/sh
JOB=__BASE__/job.txt
LOG=$(sed -n 's/^log=//p' "$JOB")
mkdir -p $(dirname "$LOG")
created=0
asked=0
if grep -q '^correct\.layer:S-SLAB=' "$JOB"; then
  created=$((created+1)); echo "{\"step\":\"element\",\"status\":\"ELEMENT\",\"detail\":\"element_id=1|kind=floor|rule=R-FLOOR|layer=S-SLAB|handle=1\"}" >> "$LOG"
else
  asked=$((asked+1)); echo "{\"step\":\"loop\",\"status\":\"QUESTION\",\"detail\":\"question=Q-LOOP-GAP|gap=loop_not_closed|gap_mm=12|layer=S-SLAB|count=1|classes=Line\"}" >> "$LOG"
fi
if grep -q '^correct\.block:B-COL=' "$JOB"; then
  created=$((created+1)); echo "{\"step\":\"element\",\"status\":\"ELEMENT\",\"detail\":\"element_id=2|kind=column|rule=R-COLUMN|layer=S-COL|handle=2\"}" >> "$LOG"
else
  asked=$((asked+1)); echo "{\"step\":\"block\",\"status\":\"QUESTION\",\"detail\":\"question=Q-BLOCK-ROLE|gap=block_reference|block_name=B-COL|count=12|classes=Line\"}" >> "$LOG"
fi
if [ $asked -gt 0 ]; then echo "{\"step\":\"job\",\"status\":\"PAUSED\",\"detail\":\"paused with $asked open\"}" >> "$LOG"; fi
echo "{\"step\":\"job\",\"status\":\"coverage\",\"detail\":\"coverage: created_curves=$created refused_curves=0 questions_open=$asked read=2\"}" >> "$LOG"
echo "{\"step\":\"job\",\"status\":\"COMPLETE\",\"detail\":\"ok\"}" >> "$LOG"
"""

OLD_FORM = r"""#!/bin/sh
JOB=__BASE__/job.txt
LOG=$(sed -n 's/^log=//p' "$JOB")
mkdir -p $(dirname "$LOG")
echo "{\"step\":\"loop\",\"status\":\"QUESTION\",\"detail\":\"question=Q-LOOP-GAP|layer=S-SLAB|count=22|classes=Line\"}" >> "$LOG"
echo "{\"step\":\"block\",\"status\":\"QUESTION\",\"detail\":\"question=Q-BLOCK-ROLE|block_name=B-COL|count=12|asked=x\"}" >> "$LOG"
echo "{\"step\":\"job\",\"status\":\"PAUSED\",\"detail\":\"paused on two\"}" >> "$LOG"
echo "{\"step\":\"job\",\"status\":\"coverage\",\"detail\":\"coverage: created_curves=0 refused_curves=0 questions_open=2 read=34\"}" >> "$LOG"
echo "{\"step\":\"job\",\"status\":\"COMPLETE\",\"detail\":\"ok\"}" >> "$LOG"
"""


def check(name, condition, detail=""):
    CHECKS[0] += 1
    print(("PASS  " if condition else "FAIL  ") + name + (("  -> " + detail) if detail and not condition else ""))
    if not condition:
        FAILS.append(name)


def run(script):
    root = tempfile.mkdtemp(prefix="routes-")
    base = os.path.join(root, "state")
    os.makedirs(base)
    dwg = os.path.join(root, "plan.dwg")
    open(dwg, "wb").write(b"AC1032 stand-in\n")
    fake = os.path.join(root, "fake.sh")
    open(fake, "w").write(script.replace("__BASE__", base))
    os.chmod(fake, 0o755)
    proc = subprocess.Popen([sys.executable, SERVER, "--base", base, "--revit-exe", fake,
                             "--timeout", "8"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)
    counter = [0]

    def call(method, params=None, notify=False):
        if method == "tools/call":
            params = support.with_plan(base, params, dwg)
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        if not notify:
            counter[0] += 1
            message["id"] = counter[0]
        proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()
        if notify:
            return None
        return json.loads(proc.stdout.readline())

    def tool(name, arguments):
        response = call("tools/call", {"name": name, "arguments": arguments})
        return json.loads(response["result"]["content"][0]["text"])

    call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": "routes", "version": "0"}})
    call("notifications/initialized", notify=True)
    return base, dwg, tool, proc


def main():
    base, dwg, tool, proc = run(NEW_FORM)
    build = tool("model.build", {"dwg_path": dwg})
    pending = tool("questions.pending", {"run_id": build.get("run_id", "")})
    items = pending.get("pending") or []
    check("the two non-layer gaps are asked", len(items) == 2, json.dumps(pending)[:250])
    for item in items:
        tool("questions.answer", {"run_id": build["run_id"], "question_id": item["question_id"],
                                  "answer": "close" if item["question_id"] == "Q-LOOP-GAP" else "skip",
                                  "answered_by": "amr"})
    resumed = tool("run.resume", {"run_id": build["run_id"]})
    job = open(os.path.join(base, "job.txt")).read()
    check("the loop correction reaches the job file", "correct.layer:S-SLAB=C-SNAP-LOOP" in job, job)
    check("the block correction reaches the job file", "correct.block:B-COL=C-SKIP-DUPLICATE" in job, job)
    check("the run converges instead of asking again",
          resumed.get("status") == "ok" and int(resumed["manifest"]["counts"]["created"]) == 2,
          json.dumps({k: resumed.get(k) for k in ("status", "code")})[:200])
    proc.stdin.close(); proc.wait(timeout=10)

    base, dwg, tool, proc = run(OLD_FORM)
    build = tool("model.build", {"dwg_path": dwg})
    pending = tool("questions.pending", {"run_id": build.get("run_id", "")})
    ids = sorted(item["question_id"] for item in (pending.get("pending") or []))
    check("the old event form still gets its loop question asked",
          "Q-LOOP-GAP" in ids, str(ids))
    check("the old event form does not rewrite it into a layer question",
          "Q-LAYER-TARGET" not in ids, str(ids))
    check("a block question with no layer is not dropped", "Q-BLOCK-ROLE" in ids, str(ids))
    proc.stdin.close(); proc.wait(timeout=10)

    print("\n%d checks, %d failures" % (CHECKS[0], len(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
