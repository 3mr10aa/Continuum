#!/usr/bin/env python3
"""The return path: an answer has to reach the add-in, and a resume has to continue the same run.

Six unmapped layers, five questions per run. Today the answer is written to the project map and to
the manifest, neither of which the add-in reads, and run.resume starts a new run, so every resume
asks the same five questions again and the drawing never converges. This test drives the real
server over stdio with a stand-in that reads only job.txt, the way the add-in does.
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import defect_support as support  # noqa: E402
FAILS = []


CHECKS = [0]


def check(name, condition, detail=""):
    CHECKS[0] += 1
    print(("PASS  " if condition else "FAIL  ") + name + (("  -> " + detail) if detail and not condition else ""))
    if not condition:
        FAILS.append(name)


class Client:
    def __init__(self, proc):
        self.proc = proc
        self.next_id = 0

    def call(self, method, params=None, notify=False):
        if method == "tools/call":
            params = support.with_plan(getattr(self, "base", None), params)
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


def body(response):
    return json.loads(response["result"]["content"][0]["text"])


LAYERS = ["S-WALL", "S-GRID", "S-SLAB", "S-BEAM", "S-DOOR", "S-HATCH"]

FAKE = r"""#!/bin/sh
JOB=__BASE__/job.txt
LOG=$(sed -n 's/^log=//p' "$JOB")
MODE=$(sed -n 's/^mode=//p' "$JOB")
RUN=$(sed -n 's/^run_id=//p' "$JOB")
PROJ=$(sed -n 's/^project=//p' "$JOB")
mkdir -p $(dirname "$LOG")
echo "{\"step\":\"job\",\"status\":\"start\",\"detail\":\"mode=$MODE|run=$RUN|project=$PROJ\"}" >> "$LOG"
created=0
asked=0
for L in __LAYERS__; do
  T=$(sed -n "s/^map\.$L=//p" "$JOB")
  if [ -n "$T" ]; then
    created=$((created+1))
    echo "{\"step\":\"element\",\"status\":\"ELEMENT\",\"detail\":\"element_id=$created|kind=wall|rule=R-WALL|layer=$L|handle=$L-1\"}" >> "$LOG"
  elif [ $asked -lt 5 ]; then
    asked=$((asked+1))
    echo "{\"step\":\"layer:$L\",\"status\":\"QUESTION\",\"detail\":\"question=Q-LAYER-TARGET|layer=$L|count=3|classes=Line|gap=layer_unmapped|project=$PROJ\"}" >> "$LOG"
  fi
done
if [ $asked -gt 0 ]; then
  echo "{\"step\":\"job\",\"status\":\"PAUSED\",\"detail\":\"paused with $asked question(s) open\"}" >> "$LOG"
fi
echo "{\"step\":\"job\",\"status\":\"coverage\",\"detail\":\"coverage: created_curves=$created refused_curves=0 questions_open=$asked read=6\"}" >> "$LOG"
echo "{\"step\":\"job\",\"status\":\"COMPLETE\",\"detail\":\"ok\"}" >> "$LOG"
"""


def main():
    root = tempfile.mkdtemp(prefix="retpath-")
    base = os.path.join(root, "state")
    os.makedirs(base)
    dwg = os.path.join(root, "plan.dwg")
    with open(dwg, "wb") as handle:
        handle.write(b"AC1032 stand-in, not a real drawing\n")

    fake = os.path.join(root, "fake_revit.sh")
    with open(fake, "w") as handle:
        handle.write(FAKE.replace("__BASE__", base).replace("__LAYERS__", " ".join(LAYERS)))
    os.chmod(fake, 0o755)

    proc = subprocess.Popen(
        [sys.executable, os.path.join(HERE, "server.py"), "--base", base,
         "--revit-exe", fake, "--timeout", "20"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    client = Client(proc)
    client.base = base
    client.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                               "clientInfo": {"name": "retpath", "version": "0"}})
    client.call("notifications/initialized", notify=True)

    first = body(client.call("tools/call", {"name": "model.build",
                                            "arguments": {"dwg_path": dwg, "project": "proj-a"}}))
    run_id = first.get("run_id", "")
    # The top-level status of a paused run is the next fix's business; what the return path needs is
    # that the manifest records the pause and five open questions.
    manifest = first.get("manifest", {})
    check("first build records five open questions and nothing created",
          int(manifest.get("counts", {}).get("questions_open") or 0) == 5
          and int(manifest.get("counts", {}).get("created") or 0) == 0
          and int(manifest.get("questions") or 0) == 5,
          json.dumps(manifest)[:300])

    pending = body(client.call("tools/call", {"name": "questions.pending",
                                              "arguments": {"run_id": run_id}}))
    check("five questions are pending after the first build", pending.get("count") == 5,
          json.dumps(pending)[:300])

    asked_layers = [item["gap"]["layer"] for item in (pending.get("pending") or pending.get("questions") or [])]
    for layer in asked_layers:
        answered = body(client.call("tools/call", {"name": "questions.answer",
                                                   "arguments": {"run_id": run_id,
                                                                 "question_id": "Q-LAYER-TARGET",
                                                                 "answer": "wall",
                                                                 "answered_by": "amr",
                                                                 "layer": layer}}))
        check("answer for " + layer + " is accepted", answered.get("status") == "ok",
              json.dumps(answered)[:200])

    resumed = body(client.call("tools/call", {"name": "run.resume", "arguments": {"run_id": run_id}}))
    check("resume continues the same run id", resumed.get("run_id") == run_id,
          str(resumed.get("run_id")) + " != " + run_id)
    check("the job file names the project", "project=proj-a" in open(os.path.join(base, "job.txt")).read(),
          open(os.path.join(base, "job.txt")).read())
    check("the job file carries the answered mappings",
          all(("map." + layer + "=wall") in open(os.path.join(base, "job.txt")).read() for layer in asked_layers),
          open(os.path.join(base, "job.txt")).read())

    after = body(client.call("tools/call", {"name": "questions.pending", "arguments": {"run_id": run_id}}))
    check("the resumed run asks only the layer nobody has answered", after.get("count") == 1,
          json.dumps(after)[:300])
    last = [item["gap"]["layer"] for item in (after.get("pending") or after.get("questions") or [])]
    check("the one open question is the sixth layer", last == ["S-HATCH"], str(last))

    for layer in last:
        body(client.call("tools/call", {"name": "questions.answer",
                                        "arguments": {"run_id": run_id, "question_id": "Q-LAYER-TARGET",
                                                      "answer": "wall", "answered_by": "amr",
                                                      "layer": layer}}))
    final = body(client.call("tools/call", {"name": "run.resume", "arguments": {"run_id": run_id}}))
    check("the third attempt converges", final.get("status") == "ok", json.dumps(final)[:300])
    check("every layer is created in the converged run",
          final.get("manifest", {}).get("counts", {}).get("created") == 6, json.dumps(final.get("manifest", {}).get("counts"))[:200])
    check("no question is left open", final.get("manifest", {}).get("counts", {}).get("questions_open") == 0,
          json.dumps(final.get("manifest", {}).get("counts"))[:200])
    check("the run id is unchanged at the end", final.get("run_id") == run_id, str(final.get("run_id")))

    proc.stdin.close()
    proc.wait(timeout=10)
    print("\n%d checks, %d failures" % (CHECKS[0], len(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
