#!/usr/bin/env python3
"""A question that has no layer is still a question, and its kind is never rewritten.

Two defects: a QUESTION event with no layer field was dropped, so the call died on RUN_TIMEOUT with
the pause only in a string; and a QUESTION that was not about a layer was rewritten into a layer
question, so the catalogue's other eight questions could never be reached through the surface.
The declared schema of questions.answer is checked too: a client that builds its arguments from the
schema has to be able to send the layer the answer settles.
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
echo "{\"step\":\"block\",\"status\":\"QUESTION\",\"detail\":\"question=Q-BLOCK-ROLE|gap=block_reference|block=B-1|count=4|classes=Line\"}" >> "$LOG"
echo "{\"step\":\"loop\",\"status\":\"QUESTION\",\"detail\":\"question=Q-LOOP-GAP|gap=loop_not_closed|gap_mm=12|layer=S-WALL|count=1|classes=Line\"}" >> "$LOG"
echo "{\"step\":\"job\",\"status\":\"PAUSED\",\"detail\":\"paused on two questions\"}" >> "$LOG"
echo "{\"step\":\"job\",\"status\":\"coverage\",\"detail\":\"coverage: created_curves=0 refused_curves=0 questions_open=2 read=5\"}" >> "$LOG"
echo "{\"step\":\"job\",\"status\":\"COMPLETE\",\"detail\":\"ok\"}" >> "$LOG"
"""


def check(name, condition, detail=""):
    CHECKS[0] += 1
    print(("PASS  " if condition else "FAIL  ") + name + (("  -> " + detail) if detail and not condition else ""))
    if not condition:
        FAILS.append(name)


def main():
    root = tempfile.mkdtemp(prefix="gaps-")
    base = os.path.join(root, "state")
    os.makedirs(base)
    dwg = os.path.join(root, "plan.dwg")
    open(dwg, "wb").write(b"AC1032 stand-in\n")
    fake = os.path.join(root, "fake.sh")
    open(fake, "w").write(FAKE.replace("__BASE__", base))
    os.chmod(fake, 0o755)

    proc = subprocess.Popen([sys.executable, SERVER, "--base", base, "--revit-exe", fake,
                             "--timeout", "6"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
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
                        "clientInfo": {"name": "gaps", "version": "0"}})
    call("notifications/initialized", notify=True)

    listed = call("tools/list")
    answer = [t for t in listed["result"]["tools"] if t["name"] == "questions.answer"][0]
    check("the declared schema of questions.answer includes layer",
          "layer" in answer["inputSchema"]["properties"],
          json.dumps(sorted(answer["inputSchema"]["properties"])))

    build = tool("model.build", {"dwg_path": dwg})
    pending = tool("questions.pending", {"run_id": build.get("run_id", "")})
    items = pending.get("pending") or []
    kinds = sorted({(item.get("gap") or {}).get("kind") for item in items})
    check("a question with no layer is not dropped", len(items) == 2, json.dumps(pending)[:300])
    check("the block question keeps its own gap kind", "block_reference" in kinds, str(kinds))
    check("the loop question keeps its own gap kind", "loop_not_closed" in kinds, str(kinds))
    ids = [item["question_id"] for item in items]
    check("the loop gap is answered by the loop question, not a layer question",
          "Q-LOOP-GAP" in ids and "Q-LAYER-TARGET" not in ids, str(ids))
    check("the pause is reported as a pause",
          build.get("status") == "paused" and build.get("code") == "PAUSED",
          json.dumps({k: build.get(k) for k in ("status", "code")}))

    proc.stdin.close()
    proc.wait(timeout=10)
    print("\n%d checks, %d failures" % (CHECKS[0], len(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
