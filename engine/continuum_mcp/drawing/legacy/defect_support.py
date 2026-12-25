#!/usr/bin/env python3
"""Shared plumbing for the defect fixtures: a stub host that plays the add-in's part.

The server launches whatever --revit-exe names and then reads the log that process writes. These
fixtures use a stub host so each defect can be reproduced and its fix protected without touching
Autodesk: the stub reads the server's own job file and writes the log lines the case needs.
"""
import hashlib
import importlib.util
import json
import os
import stat
import sys
import tempfile
import uuid

SERVER_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "server.py")

STUB = '''#!/usr/bin/env python3
import json, os, sys
base = os.environ["STUB_BASE"]
mode = os.environ.get("STUB_MODE", "complete")
job = {}
with open(os.path.join(base, "job.txt"), encoding="utf-8") as handle:
    for line in handle:
        if "=" in line:
            key, value = line.split("=", 1)
            job[key.strip()] = value.strip()
log = job.get("log") or os.path.join(base, "run.log")
directory = os.path.dirname(log)
if directory:
    os.makedirs(directory, exist_ok=True)


def event(step, status, detail):
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({"step": step, "status": status, "detail": detail}) + "\\n")


if mode == "paused":
    event("layer:S-WALL", "QUESTION",
          "question=Q-LAYER-TARGET|gap=layer_unmapped|layer=S-WALL|count=4|classes=Polyline")
    event("job", "PAUSED", "paused on 1 unanswered layer(s): S-WALL")
elif mode == "complete":
    event("element", "ELEMENT",
          "element_id=1|kind=wall|rule=map.S-WALL|layer=S-WALL|handle=S-WALL:0,0>39.37,0|length_mm=12000")
    event("job", "coverage",
          "coverage: created_curves=1 refused_curves=0 questions_open=0 read=1 walls=1 floors=0 "
          "grids=0 columns=0")
    event("job", "COMPLETE", "ok")
else:
    event("job", "FAILED", "stub failure")
'''


def make_base(mode):
    """A fresh state directory and a stub host that writes the log for this case."""
    base = tempfile.mkdtemp(prefix="defect-")
    stub = os.path.join(base, "stub-host")
    with open(stub, "w", encoding="utf-8") as handle:
        handle.write(STUB)
    os.chmod(stub, os.stat(stub).st_mode | stat.S_IXUSR)
    os.environ["STUB_BASE"] = base
    os.environ["STUB_MODE"] = mode
    dwg = os.path.join(base, "input.dwg")
    with open(dwg, "wb") as handle:
        handle.write(b"AC1032 fixture bytes, not a drawing\n")
    return base, stub, dwg


def load_server(base, stub, timeout=20):
    """Import the server with the arguments a real run would pass it."""
    # The stub a run executes is a program of its own, started from the temporary base and not
    # from this tree, so it inherited a PYTHONPATH that could not find `continuum_mcp` and every
    # job came back as TOOL_EXCEPTION "No module named 'continuum_mcp'". The repository root is
    # put on the child's path here, once, rather than in each stub.
    _root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))))
    _path = os.environ.get("PYTHONPATH") or ""
    if _root not in _path.split(os.pathsep):
        os.environ["PYTHONPATH"] = _root + (os.pathsep + _path if _path else "")
    spec = importlib.util.spec_from_file_location("seed_server_" + str(abs(hash(base))), SERVER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    class Args(object):
        pass

    arguments = Args()
    arguments.base = base
    arguments.revit_exe = stub
    arguments.exporter = None
    arguments.revit_console = None
    arguments.timeout = timeout
    module.ARGS = arguments
    return module


def read_job(base):
    values = {}
    with open(os.path.join(base, "job.txt"), encoding="utf-8") as handle:
        for line in handle:
            if "=" in line and not line.strip().startswith("#"):
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
    return values


def report(checks):
    """checks is a list of (name, ok, detail). Prints the suite's usual shape."""
    failures = 0
    for name, ok, detail in checks:
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else " :: " + str(detail)))
        if not ok:
            failures += 1
    print(str(len(checks)) + " checks, " + str(failures) + " failures")
    return 1 if failures else 0


# ---------------------------------------------------------------- the plan gate, for fixtures

def plan_source(base, drawing=None):
    """The drawing a fixture plans against, and the copy the plan commits to."""
    source = drawing or os.path.join(base, "input.dwg")
    copy = os.path.join(base, "plan-copy.dwg")
    if not os.path.exists(source):
        os.makedirs(base, exist_ok=True)
        with open(source, "wb") as handle:
            handle.write(b"AC1032 fixture bytes, not a drawing\n")
    if os.path.exists(source):
        with open(source, "rb") as handle:
            bytes_in = handle.read()
        if not os.path.exists(copy) or open(copy, "rb").read() != bytes_in:
            with open(copy, "wb") as handle:
                handle.write(bytes_in)
    return source, copy


def write_key(base, commands, targets=None, max_steps=None):
    """Install a key that grants these commands, merging with one already there."""
    path = os.path.join(base, "key.json")
    payload = {"key_version": 1, "commands": [], "targets": [], "max_steps": max_steps}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            payload.update(json.load(handle))
    payload["commands"] = sorted(set(payload.get("commands") or []) | set(commands))
    if targets:
        payload["targets"] = sorted(set(payload.get("targets") or []) | set(targets))
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
    return payload


def _file_identity(path):
    with open(path, "rb") as handle:
        payload = handle.read()
    return {"path": os.path.abspath(path), "sha256": hashlib.sha256(payload).hexdigest(),
            "size_bytes": len(payload)}


def plan_body(base, command, arguments, window=600, drawing=None):
    """A plan for one call, in the shape the gate checks: key, copy, checkpoint, one step.

    The gate still does the checking when the server receives it. This only builds the document,
    because a fixture that is testing something else should not have to hand-write a plan.
    """
    source, copy = plan_source(base, drawing)
    if not os.path.exists(source):
        raise RuntimeError("no drawing at " + source + " to plan against")
    checkpoint = os.path.join(base, "plan-copy.checkpoint.dwg")
    with open(copy, "rb") as handle:
        payload = handle.read()
    with open(checkpoint, "wb") as handle:
        handle.write(payload)
    write_key(base, [command], targets=[os.path.dirname(copy)])
    step_args = {key: value for key, value in (arguments or {}).items()
                 if key not in ("plan", "plan_digest")}
    if command in ("dwg.inspect", "model.build", "drawing.export"):
        step_args["dwg_path"] = copy
    if command == "run.resume":
        record_path = os.path.join(base, "runs", str(step_args.get("run_id") or ""),
                                   "manifest.json")
        if os.path.exists(record_path):
            with open(record_path, encoding="utf-8") as handle:
                manifest = json.load(handle)
            if manifest.get("drawing"):
                step_args["dwg_path"] = manifest["drawing"]
    target = copy
    if command == "model.build" and step_args.get("output"):
        target = step_args["output"]
    elif command == "drawing.export" and step_args.get("out_dir"):
        target = step_args["out_dir"]
    return {
        "plan_version": 1,
        "plan_id": uuid.uuid4().hex,
        "source": _file_identity(source),
        "target": {"path": copy, "kind": "copy"},
        "checkpoint": {"kind": "file_copy", "path": checkpoint},
        "steps": [{"id": 1, "command": command, "target": target, "args": step_args,
                   "expected": "what this step is meant to produce"}],
    }


def grant(server, base, command, arguments, window=600, drawing=None):
    """A checked plan for one call, and the grant that lets the call run inside it."""
    body = plan_body(base, command, arguments, window=window, drawing=drawing)
    record, problem = server.gate.check_plan(base, body, sorted(server.HANDLERS), window=window)
    if problem:
        raise RuntimeError("the fixture's own plan was refused: " + str(problem))
    server.gate.save_record(base, record)
    return server.gate.Grant(record, server.gate.step_for(record, command))


def with_plan(base, params, drawing=None):
    """Attach a plan to a tools/call over the protocol, and point an engine call at the copy."""
    if not isinstance(params, dict) or "name" not in params:
        return params
    name = params["name"]
    import plan as gate
    if name not in gate.WRITE_COMMANDS:
        return params
    arguments = dict(params.get("arguments") or {})
    if name in ("dwg.inspect", "model.build", "drawing.export"):
        named = arguments.get("dwg_path")
        if not named or not os.path.exists(named):
            return params   # nothing to plan against: the gate refuses this one for having no plan
        plan_source(base, drawing)
        arguments["dwg_path"] = os.path.join(base, "plan-copy.dwg")
    arguments["plan"] = plan_body(base, name, arguments, drawing=drawing)
    out = dict(params)
    out["arguments"] = arguments
    return out


def run_planned(server, base, mode, **kwargs):
    """run_job inside the plan that covers it, on the copy the plan commits to."""
    command = server.gate.MODE_COMMANDS.get(mode, mode)
    _, copy = plan_source(base)
    arguments = {"dwg_path": copy}
    for key in ("template", "output", "dump"):
        if kwargs.get(key):
            arguments[key] = kwargs[key]
    plan_grant = grant(server, base, command, arguments)
    with server.gate.executing(plan_grant):
        return server.run_job(mode, copy, **kwargs)
