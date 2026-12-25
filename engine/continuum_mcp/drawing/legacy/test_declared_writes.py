#!/usr/bin/env python3
"""Does each tool's declared write set match the effects its body produces?

The plan gate will not run a step whose target is outside what the tool says it touches, so a
description that understates its writes is a hole in the gate, not a wording problem. This suite
holds one declaration per tool - the write set the tool's own description claims - and runs every
tool through the same HANDLERS map the registry dispatches to, then compares the declaration with
what actually appeared on disk.

Four kinds of check:
  A  no undeclared write: every file or directory a tool creates or changes is covered by its
     declared set. A tool that writes something nobody declared fails here.
  B  the claim holds: what the description says about effects is true of the run.
       no_write      the description says it writes nothing, so the tree must be untouched
       writes_files  the description says it produces files in the directory it is given, so at
                     least one must appear there
       declares_write the description names the files it writes, and it really writes them
       leaves_alone  the description says a named file is not touched, so its bytes must be equal
  C  nothing outside the state directory: the server's own directory is snapshotted before and
     after, so a write that lands next to the code instead of beside the run fails here.
  D  the description names every file it declares, so a declaration cannot be widened without the
     prose that a reader checks it against.

Four defects were listed here as KNOWN and are now fixed, each one guarded by the check that used
to excuse it:

    dwg.inspect        reads DWG/DXF directly without a job, run record or dump. Only its
                       RVT bridge path queues a job. Check the read both succeeds and writes
                       nothing, and that the tool's description distinguishes the two routes.
    drawing.export     said it exported data plus AutoLISP. It creates nothing now and refuses with
                       EXPORT_NEEDS_AUTOCAD, because the exporter is an AutoCAD add-in that is not
                       in this server. A refusal writes nothing: the output directory it used to
                       create on the way to saying no is gone.
    knowledge.propose  said "A proposal changes nothing". It wrote the candidate into
                       knowledge.json before any test or approval. The behaviour was the defect:
                       a candidate now goes to knowledge.proposals.json and the approved table's
                       bytes are unchanged until a test passes and a person approves.
    outside the base   With no knowledge.json in the state directory the knowledge tools wrote the
                       server's own shipped copy, inside the install directory. They refuse with
                       KNOWLEDGE_NOT_INSTALLED now, and write nothing anywhere.

KNOWN stays in the file, empty, because it is the mechanism that keeps a listed lie honest: an
entry there is only excused while it still reproduces, and it must be deleted the moment the
defect is fixed. There are none left.

Run:  python3 test_declared_writes.py
"""
import hashlib
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import defect_support as support  # noqa: E402

# What each tool's description says it writes. Paths are relative to the state directory; a
# trailing slash is a directory prefix. Empty means the tool's description claims it writes
# nothing. Group D checks that the description names each of these.
DECLARED = {
    "dwg.inspect": [],
    "model.build": ["job.txt", "runs/"],
    "rebar.generate": [],
    "drawing.export": [],
    "map.list": [],
    "map.set": ["layers.txt"],
    "run.manifest": [],
    "entities.list": [],
    "run.status": [],
    "run.log": [],
    "questions.catalog": [],
    "questions.pending": [],
    "questions.answer": ["runs/"],
    "knowledge.list": [],
    "knowledge.propose": ["knowledge.proposals.json"],
    "knowledge.test": ["knowledge.proposals.json"],
    "knowledge.promote": ["knowledge.json", "knowledge.proposals.json"],
    "knowledge.coverage": [],
    "run.resume": ["job.txt", "runs/"],
    "plan.renew": ["plans/"],
}

# The claim each description makes about its effects, quoted, and the claim kind:
#   no_write       "creates nothing", "saves nothing", "writes nothing"
#   writes_files   it produces files in the directory it is given
#   declares_write it names the files it writes, and writes them
#   leaves_alone   it names a file it does not touch
CLAIMS = {
    "dwg.inspect": ("The direct drawing read writes no job.txt, run records, or dump.", "direct_read"),
    "drawing.export": ("Writes nothing - it creates no directory and produces no file", "no_write"),
    "knowledge.propose": ("knowledge.json", "leaves_alone"),
}

# The former lies. Empty on purpose: a key here is only excused while it still reproduces, so the
# list cannot rot, and each of the four is now a passing guard above.
KNOWN = {}

FORMERLY_KNOWN = ("dwg.inspect", "drawing.export", "knowledge.propose", "knowledge-outside-base")


def snapshot(root):
    """Every file and directory under root, by relative path, with a content hash for files."""
    seen = {}
    for base, dirs, files in os.walk(root):
        rel = os.path.relpath(base, root)
        if rel == ".":
            pass
        elif rel.split(os.sep)[0] == "stub-host":
            continue
        else:
            seen[rel + "/"] = "dir"
        for name in files:
            path = os.path.join(base, name)
            relpath = os.path.relpath(path, root)
            if relpath.split(os.sep)[0] == "stub-host":
                continue
            try:
                with open(path, "rb") as handle:
                    seen[relpath] = hashlib.sha256(handle.read()).hexdigest()
            except OSError:
                seen[relpath] = "unreadable"
    return seen


def changes(before, after):
    created = sorted(path for path in after if path not in before)
    modified = sorted(path for path in after if path in before and after[path] != before[path])
    return created, modified


def covered(path, declared):
    for pattern in declared:
        if pattern.endswith("/"):
            if path.startswith(pattern):
                return True
        elif path == pattern:
            return True
    return False


PROBE = '''#!/usr/bin/env python3
import hashlib, json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import server

class Args(object):
    pass

base = sys.argv[1]
arguments = Args()
arguments.base = base
arguments.revit_exe = sys.argv[2]
arguments.exporter = None
arguments.revit_console = None
arguments.timeout = 20
server.ARGS = arguments
path = os.path.join(here, "knowledge.json")
before = hashlib.sha256(open(path, "rb").read()).hexdigest()
payload = server.tool_knowledge_propose({"id": "t-2", "kind": "term", "key": "k",
                                        "value": "v", "evidence": "run-1"})
after = hashlib.sha256(open(path, "rb").read()).hexdigest()
print(json.dumps({"status": payload.get("status"), "code": payload.get("code"),
                  "changed": before != after}))
'''


def outside_base_case():
    """A state directory with no knowledge.json: does the vocabulary write land in the code's own
    folder instead of beside the run? Run in a copy of the tree and in a child interpreter, so the
    real tree is untouched and no module already imported here can stand in for the copy.
    """
    import subprocess
    import tempfile
    tree = tempfile.mkdtemp(prefix="outside-")
    for name in ("server.py", "questions.py", "manifest.py", "knowledge.json", "filelock.py",
                 "plan.py"):
        shutil.copyfile(os.path.join(HERE, name), os.path.join(tree, name))
    with open(os.path.join(tree, "probe.py"), "w", encoding="utf-8") as handle:
        handle.write(PROBE)
    base, stub, dwg = support.make_base("complete")
    try:
        run = subprocess.run([sys.executable, os.path.join(tree, "probe.py"), base, stub],
                             cwd=tree, capture_output=True, text=True, timeout=60)
        line = (run.stdout or "").strip().splitlines()
        payload = json.loads(line[-1]) if line else {"status": "no output", "code": ""}
    except (OSError, ValueError) as failure:
        payload = {"status": "probe failed", "code": str(failure), "changed": False}
    finally:
        shutil.rmtree(tree, ignore_errors=True)
    return payload, ["knowledge.json"] if payload.get("changed") else []


def build_case():
    """A state directory with a paused run waiting on a question, and the arguments for each tool."""
    base, stub, dwg = support.make_base("paused")
    # The shipped vocabulary, so the knowledge tools work inside the sandbox.
    shutil.copyfile(os.path.join(HERE, "knowledge.json"), os.path.join(base, "knowledge.json"))
    server = support.load_server(base, stub, timeout=20)
    exporter = os.path.join(base, "fake-exporter.dll")
    with open(exporter, "wb") as handle:
        handle.write(b"not a real exporter")
    server.ARGS.exporter = exporter
    built = server.tool_model_build({"dwg_path": dwg,
                                     "template": os.path.join(base, "t.rvt"),
                                     "output": os.path.join(base, "out", "r.vrt")})
    run_id = built.get("run_id") or ""
    # The engine tools run on the copy the plan commits to, because the gate refuses a job
    # whose drawing is not the plan's target.
    _, copy = support.plan_source(base, dwg)
    cases = [
        ("dwg.inspect", {"dwg_path": support.write_inspection_dxf(base),
                         "dump_path": os.path.join(base, "not-written.dump.json")}),
        ("model.build", {"dwg_path": copy, "template": os.path.join(base, "t.rvt"),
                         "output": os.path.join(base, "out", "r.rvt")}),
        ("rebar.generate", {"dwg_path": dwg}),
        ("drawing.export", {"dwg_path": dwg, "out_dir": os.path.join(base, "export")}),
        ("map.list", {}),
        ("map.set", {"layer": "S-WALL", "target": "wall"}),
        ("run.manifest", {"run_id": run_id}),
        ("entities.list", {"run_id": run_id}),
        ("run.status", {"run_id": run_id}),
        ("run.log", {"run_id": run_id}),
        ("questions.catalog", {}),
        ("questions.pending", {"run_id": run_id}),
        ("questions.answer", {"run_id": run_id, "question_id": "Q-LAYER-TARGET",
                              "answer": "wall", "answered_by": "amr"}),
        ("knowledge.list", {}),
        ("knowledge.propose", {"id": "t-1", "kind": "term", "key": "k", "value": "v",
                               "evidence": "run-1"}),
        ("knowledge.test", {"id": "t-1"}),
        ("knowledge.promote", {"id": "t-1", "approver": "amr"}),
        ("knowledge.coverage", {"run_id": run_id}),
        ("run.resume", {"run_id": run_id}),
        ("plan.renew", {"plan_digest": "0" * 64}),
    ]
    return server, base, run_id, cases


def main():
    checks = []

    server, base, run_id, cases = build_case()
    tool_names = [entry["name"] for entry in server.TOOLS]
    handlers = server.HANDLERS
    descriptions = {entry["name"]: entry.get("description", "") for entry in server.TOOLS}

    # 0  the registry, the handlers and the declarations must name the same tools
    checks.append(("every registered tool has a handler",
                   sorted(tool_names) == sorted(handlers.keys()),
                   sorted(set(tool_names) ^ set(handlers.keys()))))
    checks.append(("every registered tool has a declared write set",
                   sorted(tool_names) == sorted(DECLARED.keys()),
                   sorted(set(tool_names) ^ set(DECLARED.keys()))))

    server_dir_before = snapshot(HERE)
    excuses = {}
    # The engine tools queue a job, and a job needs a plan: the gate is in front of run_job now,
    # so the suite runs those two inside the plan that covers them. Every other tool is measured
    # exactly as before, and the write set each one leaves behind is the thing being compared.
    _, copy = support.plan_source(base)
    plan_grants = {
        "model.build": support.grant(server, base, "model.build",
                                     {"dwg_path": copy,
                                      "template": os.path.join(base, "t.rvt"),
                                      "output": os.path.join(base, "out", "r.rvt")}),
    }

    for name, arguments in cases:
        if name not in handlers:
            continue
        before = snapshot(base)
        payload = {}
        try:
            if name in plan_grants:
                with server.gate.executing(plan_grants[name]):
                    payload = handlers[name](arguments)
            else:
                payload = handlers[name](arguments)
        except Exception as failure:  # a tool that raises is still measured by what it wrote
            payload = {"status": "exception", "message": str(failure)}
        after = snapshot(base)
        created, modified = changes(before, after)
        touched = created + modified
        declared = DECLARED.get(name, [])
        stray = [path for path in touched if not covered(path, declared)]

        # A  no undeclared write
        if stray:
            detail = "wrote %s, declared %s (status %s)" % (
                stray, declared or "nothing", payload.get("status"))
            if name in KNOWN:
                excuses[name] = detail
                checks.append((name + ": undeclared write is the known description defect",
                               True, detail))
            else:
                checks.append((name + ": every write it makes is declared", False, detail))
        else:
            checks.append((name + ": every write it makes is declared", True, ""))

        # B  the claim the description makes
        claim = CLAIMS.get(name)
        if claim:
            text, kind = claim
            if kind == "direct_read":
                description = descriptions[name]
                ok = (payload.get("status") == "ok" and payload.get("route") == "dxf"
                      and payload.get("elements") == 1 and not touched and text in description
                      and "For .rvt only, the Revit bridge queues job.txt and creates runs/" in description)
                detail = "direct read result %s; state paths touched %s; description %s" % (payload, touched, description)
            elif kind == "no_write":
                ok = not touched
                detail = "description claims '%s'; it wrote %s" % (text, touched)
            elif kind == "leaves_alone":
                guarded = os.path.join(base, text)
                ok = before.get(text) == after.get(text)
                detail = "description says %s is untouched; before %s after %s" % (
                    text, str(before.get(text))[:12], str(after.get(text))[:12])
            elif kind == "declares_write":
                written = [path for path in touched if covered(path, declared)]
                named = [path for path in declared if path.rstrip("/") not in descriptions.get(name, "")]
                ok = bool(written) and all(any(covered(path, [one]) for path in written)
                                           for one in declared) and not named
                detail = ("description declares %s; the run touched %s; the description omits %s"
                          % (declared, touched, named))
            else:  # writes_files
                out_dir = arguments.get("out_dir", "")
                produced = [path for path in touched
                            if path.startswith(os.path.relpath(out_dir, base) + os.sep)
                            and not path.endswith("/")]
                ok = bool(produced)
                detail = "description claims '%s'; %s holds %d file(s)" % (
                    text, out_dir, len(produced))
            if ok:
                checks.append((name + ": the description's claim holds", True, ""))
            elif name in KNOWN:
                excuses[name] = detail
                checks.append((name + ": description claim fails as known", True, detail))
            else:
                checks.append((name + ": the description's claim holds", False, detail))

    # The write declaration is conditional. The actual RVT bridge has its own measured case.
    rvt = os.path.join(base, "bridge.rvt")
    with open(rvt, "w", encoding="utf-8") as handle:
        handle.write("fixture for the stub bridge")
    before = snapshot(base)
    bridge = server.tool_dwg_inspect({"dwg_path": rvt})
    created, modified = changes(before, snapshot(base))
    touched = created + modified
    checks.append(("dwg.inspect: only the Revit bridge queues a job and creates a run",
                   bridge.get("status") == "paused" and "job.txt" in touched
                   and any(p.startswith("runs/") for p in touched)
                   and all(covered(p, ["job.txt", "runs/"]) for p in touched),
                   (bridge.get("status"), touched)))

    # C  nothing outside the state directory
    server_dir_after = snapshot(HERE)
    created, modified = changes(server_dir_before, server_dir_after)
    outside = [path for path in created + modified if not path.endswith("/")]
    checks.append(("the run left the server's own directory alone", not outside, outside))

    payload, strays = outside_base_case()
    if strays and "knowledge-outside-base" in KNOWN:
        excuses["knowledge-outside-base"] = (
            "with no knowledge.json in the state directory, knowledge.propose (%s) wrote %s "
            "inside the server's own folder" % (payload.get("status"), strays))
        checks.append(("a state directory with no vocabulary: the known write outside it still "
                       "happens", True, excuses["knowledge-outside-base"]))
    elif strays:
        checks.append(("a state directory with no vocabulary refuses rather than writing the "
                       "server's own copy", False, str(strays)))
    else:
        checks.append(("a state directory with no vocabulary refuses rather than writing the "
                       "server's own copy", True, ""))
        checks.append(("that refusal is the named one, KNOWLEDGE_NOT_INSTALLED",
                       payload.get("code") == "KNOWLEDGE_NOT_INSTALLED", payload))

    # D  the description names every file it declares
    for name in sorted(DECLARED):
        declared = DECLARED[name]
        if not declared:
            continue
        text = descriptions.get(name, "")
        missing = [path for path in declared if path.rstrip("/") not in text]
        checks.append((name + ": the description names every file it declares", not missing,
                       "declared %s, description omits %s" % (declared, missing)))

    # E  the excuse list must not rot: every KNOWN entry has to still be failing
    for key, reason in sorted(KNOWN.items()):
        if key in excuses:
            checks.append(("known defect still reproduces: " + key, True, ""))
        else:
            checks.append(("known defect still reproduces: " + key, False,
                           "no longer reproduces: " + reason + " - remove it from KNOWN"))

    # F  the four former lies are now guarded, not deleted: each has a passing check above
    guards = {
        "dwg.inspect": "dwg.inspect: the description's claim holds",
        "drawing.export": "drawing.export: the description's claim holds",
        "knowledge.propose": "knowledge.propose: the description's claim holds",
        "knowledge-outside-base": "a state directory with no vocabulary refuses rather than "
                                  "writing the server's own copy",
    }
    passed = {name for name, ok, _ in checks if ok}
    for key in FORMERLY_KNOWN:
        checks.append(("the fixed defect " + key + " is guarded by a live check",
                       guards[key] in passed, guards[key]))

    return support.report(checks)


if __name__ == "__main__":
    sys.exit(main())
