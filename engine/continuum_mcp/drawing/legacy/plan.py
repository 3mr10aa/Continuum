#!/usr/bin/env python3
"""The plan gate: a plan is checked in full before anything runs, then the run is one run.

A plan arrives as a list of named steps. Each step has an id, a command, a target and its args, so
the gate can refuse one step and say which. The gate runs five checks in the order the design gives
and stops at the first failure, having written nothing:

  1  the plan is readable          well formed, version 1, at least one step, unique ids, every step
                                   has command, target and args - and every command is one this
                                   server has
  2  the target is the confirmed one   the path and the bytes, both re-derived from disk: the target
                                   is a copy, it is not the source, and it still holds the bytes the
                                   plan names
  3  the path policy holds         the rules a path must pass before work may happen on it
  4  every step is inside the key  the operation, the target and the step count the key grants
  5  the checkpoint exists         taken before step 1, its own digest recorded, and the reply names
                                   the file it would restore into, which is never the original

Only then does the run start. Its verdict is read from the artefacts that came back - the marker
log, the manifest and the files the steps said they would produce - never from the engine's claim of
success. A run that reports COMPLETE while a step's own output is missing is a defect, and it is
recorded as one.

Two things this module does not own, and says so at the call site instead of inventing them: the
permission ceiling and the durable journal belong to item 3, and the path rules belong to item 5.
The gate consults `key.json` and `path_problem` here; when those items land, they replace those two
functions and nothing else in this module moves.
"""
import contextlib
import hashlib
import json
import os
import re
import time

import filelock

PLAN_VERSION = 1
DEFAULT_WINDOW_SECONDS = 600

# The commands whose body writes something. Measured from the code, not read off a description:
# `knowledge.test` records its result, so it writes, even though the design's table counts it among
# the readers. A command here needs a plan before it runs.
WRITE_COMMANDS = (
    "dwg.inspect", "model.build", "run.resume", "drawing.export", "map.set",
    "questions.answer", "knowledge.propose", "knowledge.test", "knowledge.promote",
)

# The gate's own surface: a plan cannot be required to renew a plan.
GATE_EXEMPT = ("plan.renew",)

# Which command a queued job belongs to, so a job that reaches run_job without a plan can be named.
MODE_COMMANDS = {"build": "model.build", "resume": "run.resume", "inspect": "dwg.inspect"}

# The commands whose effect is a run with artefacts behind it.
ENGINE_COMMANDS = ("dwg.inspect", "model.build", "run.resume", "drawing.export")

PROTECTED_FOLDERS = (
    "c:\\windows", "c:\\program files", "c:\\program files (x86)", "c:\\programdata",
    "/etc", "/usr", "/bin", "/sbin", "/boot", "/sys", "/proc", "/dev",
)

SHORT_NAME = re.compile(r"^[^./][^/]{0,6}~\d")

REFUSALS = {
    "NO_PLAN":
        "Refused: {command} is a write, and no plan came with it. Expected a plan naming the "
        "steps, the target file and its sha256. Got none. Nothing was written. Send the plan "
        "first; the gate checks it and returns the plan digest the write calls must carry.",
    "PLAN_UNREADABLE":
        "Refused: the plan cannot be read as a plan. Expected a list of steps, each with id, "
        "command, target and args. Got {got}. Nothing was written. Every step needs a target, "
        "even the ones that only read a file.",
    "UNKNOWN_COMMAND":
        "Refused: step {step} names command \"{command}\", which this server does not have. "
        "Expected one of: {allowed}. Got \"{command}\". Nothing was written. The plan stops here, "
        "before step 1.",
    "OUTSIDE_KEY":
        "Refused: step {step}, {command}, is not in this key. Expected a key holding {expected}. "
        "Got {got}. Nothing was written. Remove the step, or get a key that holds it.",
    "TARGET_NOT_PLANNED":
        "Refused: the target is not the file this plan names. Expected {expected_path}, sha256 "
        "{expected_hash}, {expected_size} bytes. Got {got_path}, sha256 {got_hash}, {got_size} "
        "bytes. Same bytes, different file, so this is not the copy the plan was committed for. "
        "Nothing was written.",
    "TARGET_CHANGED":
        "Refused: the target changed after the plan was made. Expected sha256 {expected_hash}, "
        "{expected_size} bytes at {expected_at}. Got sha256 {got_hash}, {got_size} bytes at "
        "{got_at}. Nothing was written. Make a new plan against the file as it is now.",
    "TARGET_IS_SOURCE":
        "Refused: the target is the original drawing. Expected a copy of {source_name}. Got "
        "{target_name} itself, which is the source this plan names, at the same path. Nothing was "
        "written, and the original was not opened. Make a copy and plan against the copy.",
    "NOT_A_COPY":
        "Refused: the target is not a copy of the source. Expected {target_name} to hold the same "
        "bytes as {source_name}, sha256 {source_hash}. Got sha256 {got_hash} in {target_name}. "
        "Nothing was written. Copy the file again, or plan against the file you actually intend "
        "to change.",
    "PATH_REFUSED":
        "Refused: the target path is not allowed. Expected a local absolute path on a fixed "
        "drive. Got {path}, which is {reason}. Nothing was written. The path rules this build "
        "checks refuse from here and name themselves.",
    "NO_CHECKPOINT":
        "Refused: no checkpoint was taken, so nothing ran. Expected a copy of {target_name} "
        "beside it, recorded with its own sha256, before step 1. Got {got}. Nothing was written. "
        "Take the checkpoint first; a run that cannot be restored is not allowed to start.",
    "PLAN_SPENT":
        "Refused: this plan already ran, at {at}, and a plan runs once. Expected an unspent plan. "
        "Got plan {digest}, spent. Nothing was written this time. Make a new plan for another run.",
    "PLAN_EXPIRED":
        "Refused: the plan expired at {expired_at}, and it is now {now}. Expected a plan that is "
        "still inside its window. Got a plan whose window closed {elapsed} ago. Nothing was "
        "written. Renew it with plan.renew, which keeps the same steps and the same digest, or "
        "make a new plan.",
    "RENEW_TARGET_CHANGED":
        "Refused: the plan cannot be renewed because the target changed while it sat. Expected "
        "{path} at sha256 {expected_hash}, {expected_size} bytes. Got sha256 {got_hash}, "
        "{got_size} bytes. Nothing was written. The steps were written against bytes that no "
        "longer exist, so make a new plan.",
    # Three states the design's mechanism has and its text does not name. They speak in its voice.
    "PLAN_UNKNOWN":
        "Refused: no plan on this machine matches digest {digest}. Expected a plan this gate has "
        "checked and recorded. Got a digest with no plan behind it. Nothing was written. Send the "
        "plan itself; the gate checks it and returns its digest.",
    "PLAN_STEP_MISSING":
        "Refused: the plan behind this call has no step for {command}. Expected a plan with a step "
        "naming {command}. Got a plan whose steps are {steps}. Nothing was written. Add the step "
        "and send the plan again.",
    "PLAN_JOB_MISMATCH":
        "Refused: the job this tool tried to queue is not the step this plan names. Expected {got}. "
        "Got {expected}. Nothing was written, and nothing was queued.",
}


def refusal(code, **values):
    return {"status": "refused", "code": code,
            "message": REFUSALS[code].format(**values)}


# ---------------------------------------------------------------- canonical form and digests

def canonical(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def commitment(plan):
    """What the plan commits to, with the prose taken out.

    `expected` is the step's own sentence about what it should produce, and a digest over prose
    would change when a sentence is reworded. Everything else is a commitment: the source bytes,
    the target, the checkpoint and the steps with their commands, targets and args.

    `plan_id` is what tells one plan from another that commits to the same things. A plan runs
    once, so building the same drawing the same way twice is two plans: without an id of its own,
    the second would be the first plan again, and the gate would refuse it as spent.
    """
    steps = []
    for step in plan.get("steps") or []:
        steps.append({"id": step.get("id"), "command": step.get("command"),
                      "target": step.get("target"), "args": step.get("args") or {}})
    return {"plan_version": plan.get("plan_version"),
            "plan_id": plan.get("plan_id"),
            "source": {"path": (plan.get("source") or {}).get("path"),
                       "sha256": (plan.get("source") or {}).get("sha256"),
                       "size_bytes": (plan.get("source") or {}).get("size_bytes")},
            "target": {"path": (plan.get("target") or {}).get("path"),
                       "kind": (plan.get("target") or {}).get("kind")},
            "checkpoint": {"kind": (plan.get("checkpoint") or {}).get("kind"),
                           "path": (plan.get("checkpoint") or {}).get("path")},
            "steps": steps}


def digest(plan):
    return _sha(canonical(commitment(plan)))


def steps_digest(plan):
    """The digest of the steps alone, which is what the design calls the plan's digest."""
    steps = commitment(plan)["steps"]
    return _sha(canonical(steps))


# ---------------------------------------------------------------- files

def sha256_file(path):
    digest_handle = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest_handle.update(chunk)
    return digest_handle.hexdigest()


def identity(path):
    """What a file is, from disk: absolute path, size and bytes. None when there is no file."""
    if not path or not os.path.isfile(path):
        return None
    stat = os.stat(path)
    return {"path": os.path.abspath(path), "size_bytes": stat.st_size,
            "sha256": sha256_file(path), "mtime": stat.st_mtime,
            "at": time.strftime("%H:%M:%S", time.localtime(stat.st_mtime))}


def same_path(left, right):
    return (os.path.normcase(os.path.abspath(str(left)))
            == os.path.normcase(os.path.abspath(str(right))))


def plans_dir(base):
    return os.path.join(base, "plans")


# ---------------------------------------------------------------- the body a question is asked about

def write_key(base, commands, targets=None, max_steps=None):
    """Record a key that grants these commands, merging with one already there.

    The key is the permission ceiling, and item 3 owns it; this writes the shape it reads, in the
    one place, so a caller preparing a plan does not write engine state by hand.
    """
    path = key_path(base)
    payload = {"key_version": 1, "commands": [], "targets": [], "max_steps": max_steps}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            payload.update(json.load(handle))
    payload["commands"] = sorted(set(payload.get("commands") or []) | set(commands))
    if targets:
        payload["targets"] = sorted(set(payload.get("targets") or []) | set(targets))
    os.makedirs(base, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
    return payload


def revoke_key(base, command):
    """Withdraw one command from the key, leaving the rest. Returns the key as it now stands."""
    path = key_path(base)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as handle:
        payload = json.load(handle)
    payload["commands"] = [one for one in (payload.get("commands") or []) if one != command]
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
    return payload


def build_plan_body(base, tool, arguments=None, drawing=None):
    """The plan body for one call, in the shape the five checks above expect.

    A write is asked about before it happens, and the question is bound to a plan; this is that
    plan. It commits to a copy of the drawing, to a checkpoint holding the copy's bytes, and to one
    step naming the command and the target - and it records the command in the key at base, because
    a plan is refused before it is read when the key does not cover it.

    It assembles the document and prepares the copy and the checkpoint. It executes nothing: the
    call still has to pass its ticket and all five checks when it arrives. The body belongs here
    because it is engine state; a product layer that built one would be inventing what the gate
    then checks.
    """
    if isinstance(drawing, dict):
        drawing = drawing.get("path")
    source = os.path.abspath(drawing or os.path.join(base, "input.dwg"))
    if not os.path.isfile(source):
        raise ValueError("no drawing at " + source + " to plan against")
    os.makedirs(base, exist_ok=True)
    copy = os.path.join(base, "plan-copy.dwg")
    with open(source, "rb") as handle:
        payload = handle.read()
    with open(copy, "wb") as handle:
        handle.write(payload)
    checkpoint = os.path.join(base, "plan-copy.checkpoint.dwg")
    with open(checkpoint, "wb") as handle:
        handle.write(payload)
    write_key(base, [tool], targets=[os.path.dirname(copy)])

    step_args = {key: value for key, value in (arguments or {}).items()
                 if key not in ("plan", "plan_digest")}
    if tool in ("dwg.inspect", "model.build", "drawing.export"):
        step_args["dwg_path"] = copy
    target = copy
    if tool == "model.build" and step_args.get("output"):
        target = step_args["output"]
    elif tool == "drawing.export" and step_args.get("out_dir"):
        target = step_args["out_dir"]
    return {
        "plan_version": PLAN_VERSION,
        "plan_id": _plan_id(),
        "source": {"path": source, "sha256": sha256_file(source),
                   "size_bytes": os.path.getsize(source)},
        "target": {"path": copy, "kind": "copy"},
        "checkpoint": {"kind": "file_copy", "path": checkpoint},
        "steps": [{"id": 1, "command": tool, "target": target, "args": step_args,
                   "expected": "what this step is meant to produce"}],
    }


def _plan_id():
    """A plan's own name. A plan runs once, so two identical plans are still two plans."""
    import uuid
    return uuid.uuid4().hex


def record_path(base, plan_digest):
    return os.path.join(plans_dir(base), str(plan_digest) + ".json")


def load_record(base, plan_digest):
    path = record_path(base, plan_digest)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except ValueError:
        return None


def save_record(base, record):
    directory = plans_dir(base)
    os.makedirs(directory, exist_ok=True)
    path = record_path(base, record["digest"])
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(record, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(temporary, path)


def key_path(base):
    return os.path.join(base, "key.json")


def load_key(base):
    """The permission ceiling. Item 3 owns it; this reads the shape it will write."""
    path = key_path(base)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


# ---------------------------------------------------------------- path policy

def path_problem(path):
    """The first rule this path breaks, or None. Item 5 owns the rules; this is the gate's copy."""
    if not path:
        return ("EMPTY", "an empty path")
    text = str(path)
    if text.startswith("\\\\") or text.startswith("//"):
        return ("UNC", "a network path")
    if not os.path.isabs(text):
        return ("RELATIVE", "a relative path, not an absolute one")
    parts = [part for part in text.replace("\\", "/").split("/") if part]
    for part in parts:
        if SHORT_NAME.match(part):
            return ("SHORT_NAME", "an 8.3 short name (" + part + ")")
    drive, rest = os.path.splitdrive(text)
    current = drive + os.sep if drive else os.sep
    for part in [piece for piece in rest.replace("\\", "/").split("/") if piece]:
        current = os.path.join(current, part)
        if os.path.islink(current):
            return ("SYMLINK", "a symlink at " + current)
    lowered = text.lower().rstrip("\\/")
    for folder in PROTECTED_FOLDERS:
        if lowered == folder or lowered.startswith(folder + os.sep) or lowered.startswith(folder + "/"):
            return ("PROTECTED", "a protected folder (" + folder + ")")
    return None


# ---------------------------------------------------------------- the five checks

def readable_problem(plan, registered):
    """Check 1. Returns the 'got' phrase for the refusal, or None."""
    if not isinstance(plan, dict):
        return "a plan that is not an object"
    if plan.get("plan_version") != PLAN_VERSION:
        return "plan_version " + repr(plan.get("plan_version"))
    steps = plan.get("steps")
    if not isinstance(steps, list) or not steps:
        return "no steps"
    seen = set()
    for position, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            return "a step at position " + str(position) + " that is not an object"
        if "id" not in step:
            return "a step at position " + str(position) + " with no id"
        if step["id"] in seen:
            return "two steps with id " + repr(step["id"])
        seen.add(step["id"])
        if not step.get("command"):
            return "a step at position " + str(position) + " with no command"
        if not step.get("target"):
            return "a step at position " + str(position) + " with a command and no target"
        if not isinstance(step.get("args", {}), dict):
            return "a step at position " + str(position) + " whose args are not an object"
    source = plan.get("source") or {}
    target = plan.get("target") or {}
    if not source.get("path") or not source.get("sha256"):
        return "a source with no path or no sha256"
    if not target.get("path"):
        return "a target with no path"
    if target.get("kind") != "copy":
        return "a target of kind " + repr(target.get("kind")) + " rather than a copy"
    return None


def unknown_command(steps, registered):
    """Check 1, second stage: every step names a command this server has."""
    for step in steps:
        if step.get("command") not in registered:
            return step
    return None


def target_problem(plan, record=None, renewal=False):
    """Check 2: the target is the copy the plan names, and it still holds those bytes."""
    source = plan.get("source") or {}
    target = plan.get("target") or {}
    target_path = target.get("path")
    source_path = source.get("path")
    actual = identity(target_path)
    if same_path(target_path, source_path):
        return refusal("TARGET_IS_SOURCE", source_name=os.path.basename(source_path),
                       target_name=os.path.basename(target_path))
    if actual is None:
        return refusal("TARGET_CHANGED" if renewal else "TARGET_NOT_PLANNED",
                       expected_path=target_path, expected_hash=str(source.get("sha256"))[:6] + "…",
                       expected_size=source.get("size_bytes"), expected_at="the plan",
                       got_path=target_path, got_hash="no file", got_size="no file",
                       got_at="now")
    if actual["sha256"] == source.get("sha256") and (
            source.get("size_bytes") is None or actual["size_bytes"] == source.get("size_bytes")):
        return None
    # The bytes moved. Which one moved says which refusal this is: a target that still matches the
    # source but not the plan means the pair was re-copied under the plan, and a target that no
    # longer matches the source at all is not a copy of it.
    source_identity = identity(source_path)
    if source_identity is not None and actual["sha256"] == source_identity["sha256"]:
        if renewal:
            return refusal("RENEW_TARGET_CHANGED", path=target_path,
                           expected_hash=str(source.get("sha256"))[:6] + "…",
                           expected_size=source.get("size_bytes"),
                           got_hash=str(actual["sha256"])[:6] + "…",
                           got_size=actual["size_bytes"])
        recorded = (record or {}).get("target_identity") or {}
        return refusal("TARGET_CHANGED",
                       expected_hash=str(source.get("sha256"))[:6] + "…",
                       expected_size=source.get("size_bytes"),
                       expected_at=recorded.get("at") or "the plan",
                       got_hash=str(actual["sha256"])[:6] + "…",
                       got_size=actual["size_bytes"], got_at=actual["at"])
    if renewal:
        return refusal("RENEW_TARGET_CHANGED", path=target_path,
                       expected_hash=str(source.get("sha256"))[:6] + "…",
                       expected_size=source.get("size_bytes"),
                       got_hash=str(actual["sha256"])[:6] + "…",
                       got_size=actual["size_bytes"])
    return refusal("NOT_A_COPY", target_name=os.path.basename(target_path),
                   source_name=os.path.basename(source_path),
                   source_hash=str(source_identity["sha256"])[:6] + "…" if source_identity else "no file",
                   got_hash=str(actual["sha256"])[:6] + "…")


def key_problem(key, plan):
    """Check 4: every step inside the key, on this target, for this many steps."""
    steps = plan.get("steps") or []
    if key is None:
        return refusal("OUTSIDE_KEY", step=steps[0].get("id"), command=steps[0].get("command"),
                       expected=steps[0].get("command"),
                       got="no key at " + key_path("<base>") + ", so this key holds nothing")
    commands = [str(item) for item in (key.get("commands") or [])]
    for step in steps:
        if step.get("command") not in commands:
            return refusal("OUTSIDE_KEY", step=step.get("id"), command=step.get("command"),
                           expected=", ".join(commands) or "at least one command",
                           got="a key without " + str(step.get("command")))
    targets = [str(item) for item in (key.get("targets") or [])]
    if targets and "*" not in targets:
        wanted = str((plan.get("target") or {}).get("path") or "").lower()
        if not any(wanted.startswith(item.lower().rstrip("\\/") + os.sep) for item in targets):
            return refusal("OUTSIDE_KEY", step=steps[0].get("id"), command=steps[0].get("command"),
                           expected="a key whose targets include " + wanted,
                           got="a key for " + ", ".join(targets))
    limit = key.get("max_steps")
    if isinstance(limit, int) and len(steps) > limit:
        return refusal("OUTSIDE_KEY", step=steps[limit].get("id"), command=steps[limit].get("command"),
                       expected="a key for at most " + str(limit) + " step(s)",
                       got="a key for " + str(limit) + " step(s) and a plan of " + str(len(steps)))
    return None


def checkpoint_problem(plan):
    """Check 5: a checkpoint exists, holds the target's bytes, and its restore path is not the original."""
    checkpoint = plan.get("checkpoint") or {}
    target = plan.get("target") or {}
    path = checkpoint.get("path")
    if checkpoint.get("kind") != "file_copy":
        return None, refusal("NO_CHECKPOINT", target_name=os.path.basename(target.get("path") or ""),
                             got="a checkpoint of kind " + repr(checkpoint.get("kind")))
    if not path or not os.path.isfile(path):
        return None, refusal("NO_CHECKPOINT", target_name=os.path.basename(target.get("path") or ""),
                             got="no file at " + str(path))
    taken = identity(path)
    wanted = identity(target.get("path"))
    if wanted is not None and taken["sha256"] != wanted["sha256"]:
        return None, refusal("NO_CHECKPOINT", target_name=os.path.basename(target.get("path") or ""),
                             got="a checkpoint at " + str(path) + " holding other bytes")
    # A restore writes a new file beside the copy; it never writes over the source the plan names.
    restore_into = str(target.get("path") or "") + ".restored"
    return {"path": os.path.abspath(path), "sha256": taken["sha256"],
            "size_bytes": taken["size_bytes"], "restore_into": restore_into}, None


def check_plan(base, plan, registered, window=DEFAULT_WINDOW_SECONDS):
    """The five checks, in order, stopping at the first failure. Returns (record, refusal)."""
    problem = readable_problem(plan, registered)
    if problem:
        return None, refusal("PLAN_UNREADABLE", got=problem)
    unknown = unknown_command(plan.get("steps") or [], registered)
    if unknown is not None:
        return None, refusal("UNKNOWN_COMMAND", step=unknown.get("id"),
                             command=unknown.get("command"), allowed=", ".join(registered))
    existing = load_record(base, digest(plan))
    problem = target_problem(plan, record=existing)
    if problem:
        return None, problem
    problem = path_problem((plan.get("target") or {}).get("path"))
    if problem:
        return None, refusal("PATH_REFUSED", path=(plan.get("target") or {}).get("path"),
                             reason=problem[1])
    key = load_key(base)
    problem = key_problem(key, plan)
    if problem:
        return None, problem
    checkpoint, problem = checkpoint_problem(plan)
    if problem:
        return None, problem
    plan_digest = digest(plan)
    now = time.time()
    target_identity = identity((plan.get("target") or {}).get("path"))
    return {
        "digest": plan_digest,
        "steps_digest": steps_digest(plan),
        "plan": plan,
        "registered": list(registered),
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now)),
        "expires_at_epoch": now + window,
        "expires_at": time.strftime("%H:%M:%S", time.localtime(now + window)),
        "window_seconds": window,
        "target_identity": target_identity,
        "key": {"path": key_path(base), "commands": (key or {}).get("commands") or [],
                "targets": (key or {}).get("targets") or [],
                "max_steps": (key or {}).get("max_steps")},
        "checkpoint": checkpoint,
        "spent": None,
        "renewals": [],
    }, None


# ---------------------------------------------------------------- a call against a plan

class Grant(object):
    """What a gated call carries: the plan it belongs to and the step it is executing."""

    def __init__(self, record=None, step=None):
        self.record = record
        self.step = step

    @property
    def planned(self):
        return self.record is not None


def spent_refusal(record):
    spent = record.get("spent") or {}
    return refusal("PLAN_SPENT", at=spent.get("at") or "an earlier run",
                   digest=str(record.get("digest"))[:8] + "…")


def expired_refusal(record):
    now = time.time()
    late = max(0, int(now - float(record.get("expires_at_epoch") or 0)))
    minutes, seconds = divmod(late, 60)
    elapsed = (str(minutes) + " minute(s) " if minutes else "") + str(seconds) + " second(s)"
    return refusal("PLAN_EXPIRED", expired_at=record.get("expires_at"),
                   now=time.strftime("%H:%M:%S"), elapsed=elapsed)


def step_for(record, command):
    for step in (record.get("plan") or {}).get("steps") or []:
        if step.get("command") == command:
            return step
    return None


def call_drawing(command, arguments):
    """The file this call would work on, when the call names one."""
    if command in ("dwg.inspect", "model.build", "drawing.export"):
        return arguments.get("dwg_path")
    return None


def check_call(base, command, arguments, registered, window=DEFAULT_WINDOW_SECONDS):
    """Gate one tool call. Returns a Grant, or the refusal to answer with."""
    if command not in WRITE_COMMANDS or command in GATE_EXEMPT:
        return Grant()
    plan_body = arguments.get("plan")
    plan_digest = arguments.get("plan_digest") or arguments.get("plan_id")
    if plan_body is None and not plan_digest:
        return refusal("NO_PLAN", command=command)
    if plan_body is not None:
        record, problem = check_plan(base, plan_body, registered, window=window)
        if problem:
            return problem
        existing = load_record(base, record["digest"])
        if existing and existing.get("spent"):
            return spent_refusal(existing)
        save_record(base, record)
    else:
        record = load_record(base, plan_digest)
        if record is None:
            return refusal("PLAN_UNKNOWN", digest=plan_digest)
        if record.get("spent"):
            return spent_refusal(record)
        if time.time() >= float(record.get("expires_at_epoch") or 0):
            return expired_refusal(record)
    step = step_for(record, command)
    if step is None:
        return refusal("PLAN_STEP_MISSING", command=command,
                       steps=", ".join(str(one.get("command")) for one in
                                       (record.get("plan") or {}).get("steps") or []))
    drawing = call_drawing(command, arguments)
    planned_target = (record.get("plan") or {}).get("target") or {}
    if drawing and not same_path(drawing, planned_target.get("path")):
        actual = identity(drawing)
        return refusal("TARGET_NOT_PLANNED",
                       expected_path=planned_target.get("path"),
                       expected_hash=str((record.get("target_identity") or {}).get("sha256"))[:6] + "…",
                       expected_size=(record.get("target_identity") or {}).get("size_bytes"),
                       got_path=drawing,
                       got_hash=str((actual or {}).get("sha256"))[:6] + "…" if actual else "no file",
                       got_size=(actual or {}).get("size_bytes", "no file"))
    return Grant(record, step)


# ---------------------------------------------------------------- execution and verdict

_ACTIVE = []


@contextlib.contextmanager
def executing(grant):
    _ACTIVE.append(grant)
    try:
        yield grant
    finally:
        _ACTIVE.pop()


def active():
    return _ACTIVE[-1] if _ACTIVE else None


def check_job(mode, dwg, template=None, output=None, dump=None):
    """The second gate, at the job file. Nothing is queued that the plan does not name."""
    grant = active()
    command = MODE_COMMANDS.get(mode, mode)
    if grant is None or not grant.planned:
        return refusal("NO_PLAN", command=command)
    if grant.step.get("command") != command:
        return refusal("PLAN_STEP_MISSING", command=command, steps=grant.step.get("command"))
    wanted = grant.step.get("args") or {}
    pairs = [("dwg_path", dwg)]
    for name, value in (("template", template), ("output", output), ("dump_path", dump)):
        if wanted.get(name):
            pairs.append((name, value))
    problems = []
    for name, value in pairs:
        expected = wanted.get(name) or ""
        if (value or "") != expected:
            problems.append(name + ": expected " + repr(expected) + ", got " + repr(value or ""))
    if problems:
        return refusal("PLAN_JOB_MISMATCH", got="; ".join(problems),
                       expected="the job the plan's step names")
    return None


def expected_outputs(command, step, arguments):
    """The files a step said it would produce, in the terms the plan can be held to."""
    wanted = step.get("args") or {}
    outputs = []
    if command == "dwg.inspect":
        dump = wanted.get("dump_path") or arguments.get("dump_path")
        if dump:
            outputs.append(dump)
    elif command == "model.build":
        output = wanted.get("output") or arguments.get("output")
        if output:
            outputs.append(output)
    return outputs


def settle(base, grant, command, arguments, payload):
    """Read the verdict from the artefacts, then record the run against the plan."""
    if not grant or not grant.planned:
        return payload
    record = grant.record
    step = grant.step
    service_state = {"status": payload.get("status"), "code": payload.get("code")}
    verdict = {"service_state": service_state, "decided_by": "artefacts", "defects": []}
    if command in ENGINE_COMMANDS:
        marker = payload.get("terminal_marker")
        outputs = expected_outputs(command, step, arguments)
        missing = [path for path in outputs if not os.path.exists(path)]
        if payload.get("status") == "ok" and marker != "COMPLETE":
            verdict["defects"].append({"kind": "marker_disagrees_with_service",
                                       "detail": "the tool said ok and the log's marker was "
                                                 + str(marker)})
        if payload.get("status") == "ok" and missing:
            verdict["defects"].append({"kind": "step_output_missing",
                                       "detail": "the run reported success and the step's own "
                                                 "output is not there: " + ", ".join(missing)})
        verdict["outputs"] = outputs
        verdict["marker"] = marker
    if verdict["defects"]:
        verdict["operation_verdict"] = "defect"
        payload = dict(payload)
        payload["status"] = "defect"
        payload["code"] = verdict["defects"][0]["kind"].upper()
        payload["message"] = ("the run reported " + str(service_state.get("status")) +
                              " and the artefacts say otherwise: " +
                              verdict["defects"][0]["detail"])
    else:
        verdict["operation_verdict"] = {"ok": "complete", "paused": "paused",
                                        "refused": "refused", "failed": "failed"}.get(
            payload.get("status"), str(payload.get("status")))
    verdict["agreement"] = (service_state.get("status") in ("ok", None)
                            and not verdict["defects"]) or service_state.get("status") != "ok"
    payload = dict(payload)
    payload["plan"] = {"digest": record["digest"], "step": step.get("id"),
                       "checkpoint": (record.get("checkpoint") or {}).get("path"),
                       "restore_into": (record.get("checkpoint") or {}).get("restore_into")}
    payload["verdict"] = verdict

    run_id = payload.get("run_id")
    paused = payload.get("status") == "paused"
    if not paused:
        record["spent"] = {"at": time.strftime("%H:%M:%S"), "run_id": run_id,
                           "verdict": verdict["operation_verdict"]}
    record["last_verdict"] = verdict
    save_record(base, record)

    if run_id:
        manifest = None
        try:
            import questions as qpath
            manifest = qpath.load_manifest(base, run_id)
        except Exception:
            manifest = None
        if manifest:
            manifest["plan"] = {"digest": record["digest"], "step": step.get("id"),
                                "checkpoint": (record.get("checkpoint") or {}).get("path"),
                                "verdict": verdict["operation_verdict"],
                                "defects": verdict["defects"]}
            try:
                import questions as qpath
                qpath.save_manifest(base, manifest)
            except Exception:
                pass
    return payload


def renew(base, plan_digest, window=DEFAULT_WINDOW_SECONDS):
    """Re-confirm a plan without rebuilding it: same steps, same digest, a new expiry."""
    record = load_record(base, plan_digest)
    if record is None:
        return refusal("PLAN_UNKNOWN", digest=plan_digest)
    if record.get("spent"):
        return spent_refusal(record)
    problem = target_problem(record.get("plan") or {}, record=record, renewal=True)
    if problem:
        return problem
    problem = path_problem((record.get("plan") or {}).get("target", {}).get("path"))
    if problem:
        return refusal("PATH_REFUSED", path=(record.get("plan") or {}).get("target", {}).get("path"),
                       reason=problem[1])
    now = time.time()
    record.setdefault("renewals", []).append({"at": time.strftime("%H:%M:%S"),
                                              "from": record.get("expires_at")})
    record["expires_at_epoch"] = now + window
    record["expires_at"] = time.strftime("%H:%M:%S", time.localtime(now + window))
    record["target_identity"] = identity((record.get("plan") or {}).get("target", {}).get("path"))
    save_record(base, record)
    return {"status": "ok", "code": "PLAN_RENEWED", "plan_digest": record["digest"],
            "steps_digest": record["steps_digest"], "expires_at": record["expires_at"],
            "window_seconds": window, "plan": record.get("plan"),
            "checkpoint": record.get("checkpoint"),
            "message": "the plan is renewed until " + record["expires_at"] + "; the steps and the "
                       "digest are unchanged, so a write call already prepared stays valid"}
