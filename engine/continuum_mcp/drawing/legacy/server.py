#!/usr/bin/env python3
"""Revit DWG Seed MCP server.

A dependency-free Model Context Protocol server over stdio. It does not drive Revit directly:
it queues a job file that the Revit add-in picks up, waits for the add-in's log, and reports what
the log says. That separation is deliberate. Revit is a desktop application with no documented
local headless mode, so pretending to hold a live Revit session from a server would be a lie the
model could not detect.

Run:  python3 server.py [--base DIR] [--revit-exe PATH] [--timeout SECONDS]
"""
import argparse
import json
import os
import subprocess
import sys
import time
import uuid

import manifest as mf
import plan as gate
import questions as qpath

PROTOCOL_VERSION = "2025-06-18"
WIRE_VERSION = "0.1.0"  # the seed server's own wire version, not the product's
SERVER_INFO = {"name": "revit-dwg-seed", "version": WIRE_VERSION}

ARGS = None


# ---------------------------------------------------------------- paths and state

def base_dir():
    if ARGS and ARGS.base:
        return ARGS.base
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return os.path.join(local, "RevitDwgSeed")
    return os.path.join(os.path.expanduser("~"), ".revitdwgseed")


def job_path():
    return os.path.join(base_dir(), "job.txt")


def layers_path():
    return os.path.join(base_dir(), "layers.txt")


def runs_dir():
    return os.path.join(base_dir(), "runs")


DEFAULT_LAYERS = [
    ("S-WALL", "wall", ""),
    ("A-WALL", "wall", ""),
    ("S-SLAB", "floor", ""),
    ("S-COLS", "column", ""),
    ("S-GRID", "grid", ""),
]


def read_layers():
    path = layers_path()
    entries = []
    if not os.path.exists(path):
        return entries
    with open(path, "r", encoding="utf-8") as handle:
        for raw in handle:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue
            layer, value = line.split("=", 1)
            value = value.strip()
            if ":" in value:
                target, reason = value.split(":", 1)
                entries.append({"layer": qpath.decode_token(layer.strip()),
                                "target": target.strip(), "reason": reason.strip()})
            else:
                entries.append({"layer": layer.strip(), "target": value, "reason": ""})
    return entries


def write_layers(entries):
    path = layers_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lines = ["# layer=wall|floor|column|grid|refuse:reason"]
    for entry in entries:
        value = entry["target"]
        if entry.get("reason"):
            value = value + ":" + entry["reason"]
        lines.append(qpath.encode_token(entry["layer"]) + "=" + value)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def layers_version():
    path = layers_path()
    if not os.path.exists(path):
        return "none"
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(os.path.getmtime(path)))


# ---------------------------------------------------------------- log reading

def read_log(path, offset=0):
    events, coverage, refusals, complete, failed = [], None, [], False, None
    paused = False
    malformed, in_flight = [], False
    if not os.path.exists(path):
        return {"events": events, "coverage": coverage, "refusals": refusals,
                "complete": complete, "failed": failed, "paused": paused, "malformed": malformed,
                "malformed_count": 0, "in_flight": in_flight}
    # utf-8-sig: a log written with a byte-order mark must not lose its first line.
    with open(path, "r", encoding="utf-8-sig", errors="replace") as handle:
        if offset:
            # A resumed attempt appends to the same run log, so only this attempt's lines are read.
            try:
                handle.seek(offset)
            except OSError:
                pass
        first = True
        for raw in handle:
            line = raw.strip()
            seam = first and bool(offset)
            first = False
            if not line:
                continue
            event = None
            if line.startswith("{"):
                try:
                    event = json.loads(line)
                except ValueError:
                    event = None
                if not isinstance(event, dict):
                    event = None
            if event is None:
                # A line the parser cannot read is not the same as a line that is not there.
                # The last line of a live log may be half written, so it is held in flight
                # instead of counted as damage, and the seam of a resumed read is not damage.
                if seam or not raw.endswith("\n"):
                    in_flight = True
                else:
                    malformed.append(line[:120])
                continue
            events.append(event)
            if event.get("status") == "coverage":
                coverage = event.get("detail")
            elif event.get("status") == "REFUSED":
                refusals.append(event.get("detail"))
            elif event.get("status") == "COMPLETE":
                complete = True
            elif event.get("status") == "FAILED":
                failed = event.get("detail")
            elif event.get("status") == "PAUSED":
                # PAUSED is how an add-in ends an attempt that has questions to ask: it has written
                # every question it had and exited. Waiting for a COMPLETE that cannot come just
                # holds the caller for the whole timeout, so PAUSED ends the wait like FAILED does.
                # Kept from the mid tree on top of the newer parser: the parser change is about
                # damaged and half-written lines, not about which markers end a wait.
                paused = True
    return {"events": events, "coverage": coverage, "refusals": refusals,
            "complete": complete, "failed": failed, "paused": paused, "malformed": malformed,
            "malformed_count": len(malformed), "in_flight": in_flight}


def coverage_fields(line):
    fields = {}
    if not line:
        return fields
    for part in line.split("|"):
        chunk = part.strip()
        if ":" in chunk:
            chunk = chunk.split(":", 1)[1].strip()
        for token in chunk.split():
            if "=" in token:
                key, value = token.split("=", 1)
                fields[key] = value
    return fields


def counts_from_events(events):
    """Counts from the lines a run actually wrote, for a run that ended before its coverage line.

    A build that pauses on a question exits before the add-in writes the coverage line, and reading
    that absence as zero made the manifest say a run that hit a gap saw nothing: 0 created, 0
    refused, 0 questions, and a coverage line that reconciled only because every term was zero.
    The events are the record such a run does leave, so the counts come from them instead.

    questions_open counts the curves the open questions hold, which is the number the coverage
    invariant needs on the same denominator as created and refused.
    """
    created = refused = 0
    held = 0
    asked = 0
    seen = 0
    for event in events:
        status = event.get("status")
        detail = str(event.get("detail", ""))
        if event.get("step") == "element" or status == "ELEMENT":
            created += 1
        elif status == "REFUSED":
            refused += 1
        elif status == "QUESTION":
            asked += 1
            fields = coverage_fields(detail)
            try:
                held += int(fields.get("count") or 0)
            except (TypeError, ValueError):
                pass
        fields = coverage_fields(detail)
        for key in ("read", "curves"):
            try:
                seen = max(seen, int(fields.get(key) or 0))
            except (TypeError, ValueError):
                pass
    return {"read": str(seen), "created_curves": str(created), "refused_curves": str(refused),
            "questions_open": str(held), "questions_asked": str(asked)}


# ---------------------------------------------------------------- job execution

def run_job(mode, dwg, template=None, output=None, dump=None, run_id=None, project=None):
    # The second gate, and it is first in the body: a run directory is a write too, so a job the
    # plan does not cover must be stopped before anything is created. A tool that reaches run_job
    # without going through the dispatcher cannot queue a job the plan never named.
    blocked = gate.check_job(mode, dwg, template, output, dump)
    if blocked:
        return blocked
    if not dwg or not os.path.exists(dwg):
        return {"status": "failed", "code": "DWG_NOT_FOUND",
                "message": "no drawing at " + str(dwg)}

    dwg_hash = ""
    try:
        dwg_hash = mf.dwg_hash(dwg)
    except OSError:
        pass

    if not ARGS.revit_exe:
        return {"status": "refused", "code": "NO_SESSION",
                "message": "No Revit executable is configured, so no run was queued. "
                           "Pass --revit-exe, or start Revit yourself with the add-in installed "
                           "and the job file in place."}

    if not run_id:
        run_id = "run-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    directory = os.path.join(runs_dir(), run_id)
    os.makedirs(directory, exist_ok=True)
    log = os.path.join(directory, "run.log")

    manifest = qpath.load_manifest(base_dir(), run_id)
    # The revision the answers already on record were given against. A resume after the drawing
    # changed must not replay them: the record would claim this revision was built with a decision
    # taken on another one.
    previous_hash = manifest.get("dwg_sha256") or ""
    stale_revision = bool(previous_hash and dwg_hash and previous_hash != dwg_hash)
    lines = ["mode=" + mode, "dwg=" + dwg, "log=" + log, "run_id=" + run_id]
    if project:
        lines.append("project=" + project)
    # The add-in reads job.txt and layers.txt only. The decisions in force for this project and this
    # drawing go in, then this run's own answers, which are newer.
    resolved = {}
    if project:
        for layer, target in qpath.project_decisions(base_dir(), project, dwg_hash).items():
            resolved[qpath.layer_key(layer)] = (layer, target)
    for layer, target in qpath.answered_mappings(base_dir(), run_id, dwg_sha256=dwg_hash):
        resolved[qpath.layer_key(layer)] = (layer, target)
    for key in sorted(resolved):
        layer, target = resolved[key]
        lines.append("map." + qpath.encode_token(layer) + "=" + qpath.encode_token(target))
    # Every other answer the server accepts has to reach the add-in too: a correction, a refusal,
    # and a gap that has no layer at all. Without these the run re-asks the same gap for ever.
    for kind, scope, value in qpath.answered_decisions(base_dir(), run_id, dwg_sha256=dwg_hash):
        if kind == "map" and scope.startswith("layer:"):
            continue  # already written as map.<layer>=<target>
        head, _, tail = scope.partition(":")
        token = head + (":" + qpath.encode_token(tail) if tail else "")
        lines.append(kind + "." + token + "=" + qpath.encode_token(value))
    if template:
        lines.append("template=" + template)
    if output:
        lines.append("output=" + output)
    if dump:
        lines.append("dump=" + dump)

    os.makedirs(base_dir(), exist_ok=True)
    with open(job_path(), "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")

    log_offset = os.path.getsize(log) if os.path.exists(log) else 0
    try:
        proc = subprocess.Popen([ARGS.revit_exe], close_fds=True)
    except OSError as error:
        return {"status": "failed", "code": "LAUNCH_FAILED", "run_id": run_id,
                "message": "could not start Revit: " + str(error)}

    deadline = time.time() + ARGS.timeout
    state = read_log(log, log_offset)
    while time.time() < deadline:
        state = read_log(log, log_offset)
        if state["complete"] or state["failed"] or state.get("paused"):
            break
        time.sleep(0.5)

    # The exit code is the second signal, and it is read before the marker is believed. A run
    # that writes COMPLETE and then exits non-zero did not finish cleanly, so it is a failure:
    # believing the marker alone would report success the process itself contradicts.
    host_exit = proc.poll()
    # A short grace period: the add-in writes its last line and then exits, so waiting a moment
    # lets the exit code be known instead of reporting success on an exit code nobody read.
    grace = time.time() + 2
    while host_exit is None and time.time() < grace:
        time.sleep(0.1)
        host_exit = proc.poll()

    # A paused add-in leaves QUESTION events. Turn each into a manifest entry so the question
    # surface and the coverage measure see the same run the log does.
    asked = []
    for event in state["events"]:
        if event.get("status") != "QUESTION":
            continue
        fields = {}
        for part in str(event.get("detail", "")).split("|"):
            if "=" in part:
                key, value = part.split("=", 1)
                fields[key.strip()] = value.strip()
        if not fields:
            continue
        # The add-in names the gap kind. A question about a block reference or a loop gap has no
        # layer field at all, so the kind comes from the event, not from the presence of a layer.
        kind = (fields.pop("gap", "")
                or qpath.gap_kind_for_question(base_dir(), fields.get("question", ""))
                or ("layer_unmapped" if fields.get("layer") else ""))
        if not kind:
            continue
        gap = {key: value for key, value in fields.items()
               if key not in ("question", "asked", "project")}
        gap["kind"] = kind
        # The gap token table names the field `classes`; the catalogue's question text asks about
        # `curve_classes`. One of them has to translate, and the catalogue is the thing people read.
        if gap.get("classes") and not gap.get("curve_classes"):
            gap["curve_classes"] = gap.pop("classes")
        if "count" in gap:
            try:
                gap["count"] = int(gap["count"])
            except (TypeError, ValueError):
                pass
        if gap.get("layer") and "script" not in gap:
            gap["script"] = ("arabic" if any("\u0600" <= ch <= "\u06ff" for ch in gap["layer"])
                             else "latin")
        asked.append(qpath.ask(base_dir(), run_id, gap,
                               project=fields.get("project") or project, dwg_sha256=dwg_hash,
                               question_id=fields.get("question") or None))

    counts_now = coverage_fields(state["coverage"])
    # Where the counts came from decides what they mean. The coverage line is the add-in's own
    # reconciliation; when a run ended before it was written, the events are the record instead,
    # and the manifest says which of the two it used rather than presenting both as the same thing.
    counts_source = "coverage-line" if counts_now else "events"
    if not counts_now:
        counts_now = counts_from_events(state["events"])
    manifest = qpath.load_manifest(base_dir(), run_id)
    manifest["host_exit"] = host_exit
    manifest["drawing"] = dwg
    # The dump path the run was given, so a resume can restore it: run.resume rebuilds the job file
    # from the manifest, and a dump the manifest never recorded came back as a default path nobody
    # asked for.
    if dump:
        manifest["dump"] = dump
    # Where this attempt's lines start in the log. run.status reads the same attempt from the same
    # offset, so the two tools that report a run's verdict cannot disagree about which attempt they
    # are describing.
    manifest["log_offset"] = log_offset
    # Where this run's model goes. A resume rebuilds the model, so it has to save to the same
    # place the build named; without this the model lands in a default path the caller never saw.
    if output:
        manifest["output"] = output
    if template:
        manifest["template"] = template
    if project:
        manifest["project"] = project
    # The first real run already writes the route-chain manifest shape: a flat record with a single
    # route value, and the refusals and questions arrays present even when they are empty.
    manifest.setdefault("route", "desktop-revit")
    manifest.setdefault("refusals", [])
    manifest.setdefault("questions", [])
    manifest.setdefault("corrections", [])
    # Which binary produced this model, so a failure is diagnosable and a report can name it.
    host = {"exe": ARGS.revit_exe, "route": "desktop-revit", "supported": True}
    try:
        stat = os.stat(ARGS.revit_exe)
        host["bytes"] = stat.st_size
        host["mtime"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stat.st_mtime))
    except OSError:
        pass
    manifest["host"] = host
    if ARGS.revit_console:
        console = {"exe": ARGS.revit_console, "route": "local-console", "supported": False,
                   "used": False,
                   "note": "A local RevitCoreConsole copy is unsupported and undocumented as a "
                           "local host. Autodesk documents this binary inside APS Design Automation."}
        try:
            stat = os.stat(ARGS.revit_console)
            console["bytes"] = stat.st_size
            console["mtime"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stat.st_mtime))
        except OSError:
            console["present"] = False
        manifest["console_available"] = console
    paused_events = [event for event in state["events"] if event.get("status") == "PAUSED"]
    if paused_events:
        manifest["status"] = "paused"
        manifest["paused_reason"] = str(paused_events[-1].get("detail", ""))

    # One record per created element, from the add-in's ELEMENT lines. The record carries the rule
    # id only: the mapping table is one artefact per run, not one per element.
    # The element records are this attempt's: a resume rebuilds the model, so the last attempt is
    # the run's result and an earlier attempt's records would double-count.
    records = []
    for event in state["events"]:
        if event.get("step") != "element":
            continue
        fields = {}
        for part in str(event.get("detail", "")).split("|"):
            if "=" in part:
                key, value = part.split("=", 1)
                fields[key.strip()] = value.strip()
        if not fields.get("element_id"):
            # The add-in created something and did not name it. Dropping the line would make the
            # element count and the element list disagree; the record keeps it and says it is
            # unattributed so a reader can see the gap instead of a short count.
            record = {"element_id": "", "unattributed": True,
                      "kind": fields.get("kind", ""), "rule_id": fields.get("rule", ""),
                      "layer": fields.get("layer", "")}
            if fields.get("handle"):
                record["handle"] = fields["handle"]
            records.append(record)
            continue
        record = {"element_id": fields.get("element_id", ""),
                  "kind": fields.get("kind", ""),
                  "rule_id": fields.get("rule", ""),
                  "layer": fields.get("layer", "")}
        if fields.get("handle"):
            record["handle"] = fields["handle"]
        elif fields.get("curve"):
            record["curve"] = fields["curve"]
        records.append(record)
    manifest["elements"] = records
    if stale_revision:
        # The answers in this run were given against other drawing bytes: they are not replayed, and
        # the record says so rather than claiming this revision was built with them.
        manifest["revision_changed"] = {"answered_against": previous_hash, "building": dwg_hash}

    try:
        manifest["dwg_sha256"] = dwg_hash
    except OSError:
        manifest["dwg_sha256"] = ""

    counts = dict(manifest.get("counts") or {})
    for counter in ("resolved_by_mapping", "resolved_by_project_answer",
                    "resolved_by_correction", "needed_question"):
        counts.setdefault(counter, 0)
    created_now = int(counts_now.get("created_curves") or 0)
    refused_now = int(counts_now.get("refused_curves") or 0)
    asked_now = int(counts_now.get("questions_open") or 0)
    if counts_source == "events":
        # Nothing reconciled these numbers for us, so the invariant is met by construction: every
        # candidate curve this attempt met is created, refused, or held by an open question.
        candidate_now = created_now + refused_now + asked_now
    else:
        candidate_now = int(counts_now.get("read") or 0)
    counts.update({
        "candidate_curves": candidate_now,
        "created": created_now,
        "refused": refused_now,
        "questions_open": asked_now,
    })
    manifest["counts"] = counts
    manifest["counts_source"] = counts_source
    manifest["coverage"] = mf.coverage_line(counts)
    # How much of the drawing this run settled without needing a question, against how much needed
    # one, on the same per-curve denominator as the coverage invariant. The model stays in the loop
    # for anything new; this measures interruptions avoided, not the model's absence.
    manifest["resolution"] = {
        "candidate_curves": counts["candidate_curves"],
        "resolved_without_a_question": counts["created"],
        "needed_a_question": counts["questions_open"],
        "questions_pending": len([item for item in manifest.get("questions", [])
                                  if item.get("status") == "pending"]),
    }
    # Entities this run saw: read from the dump when there is one, otherwise the curves it built or
    # refused. Restored after an edit dropped the two names this line uses.
    read = int(counts_now.get("read") or 0)
    built = int(counts_now.get("created_curves") or 0) + int(counts_now.get("refused_curves") or 0)
    seen_this_attempt = read if read else built + int(counts_now.get("curves") or 0)
    # How many entities the drawing holds is a property of the drawing, not of how many attempts
    # ran. Adding each attempt's read onto the last one counted a resumed drawing twice.
    if seen_this_attempt:
        manifest["entities_total"] = seen_this_attempt
    else:
        manifest["entities_total"] = int(manifest.get("entities_total") or 0)
    manifest["elements_total"] = len(records)
    problems = mf.validate(manifest)
    if problems:
        manifest["manifest_problems"] = problems
    qpath.save_manifest(base_dir(), manifest)

    result = {
        "run_id": run_id,
        "log": log,
        "coverage": state["coverage"],
        "counts": coverage_fields(state["coverage"]),
        "refusals": state["refusals"],
        "events": len(state["events"]),
    }
    result["coverage"] = manifest["coverage"]
    result["manifest"] = mf.summary(manifest)
    if asked:
        result["questions"] = asked
    marker = "FAILED" if state["failed"] else ("COMPLETE" if state["complete"] else "none")
    damaged = state["malformed_count"]
    damaged_note = ("" if not damaged else
                    " (" + str(damaged) + " line(s) of the log could not be read)")
    result["host_exit"] = host_exit
    result["terminal_marker"] = marker
    result["malformed_lines"] = damaged
    result["log_damaged"] = bool(damaged)
    if host_exit not in (None, 0):
        result.update({"status": "failed", "code": "HOST_EXIT", "decided_by": "host_exit",
                       "message": "the host process exited with code " + str(host_exit) +
                                  " while the log's terminal marker was " + marker +
                                  "; a non-zero exit is a failure even when the marker says "
                                  "COMPLETE" + damaged_note})
    elif state["failed"]:
        result.update({"status": "failed", "code": "RUN_FAILED", "decided_by": "marker",
                       "message": state["failed"] + damaged_note})
    elif paused_events or asked:
        result.update({"status": "paused", "code": "PAUSED", "decided_by": "marker",
                       "message": (manifest.get("paused_reason") or
                                   "the run paused on a question") + damaged_note})
    elif state["complete"]:
        result.update({"status": "ok", "code": "COMPLETE", "decided_by": "marker",
                       "message": (state["coverage"] or "run completed") +
                                  ("" if host_exit == 0 else
                                   " (marker read while the host was still running: exit code "
                                   "not known yet)") + damaged_note})
    elif damaged:
        # A log with lines that could not be read is a damaged log, not a slow run, and saying
        # "no COMPLETE marker within N seconds" would hide the damage behind a reassuring reason.
        result.update({"status": "failed", "code": "LOG_DAMAGED", "decided_by": "log_damage",
                       "message": "the log had " + str(damaged) + " line(s) that could not be "
                                  "read, so no terminal marker can be trusted; the first was: " +
                                  state["malformed"][0]})
    else:
        result.update({"status": "failed", "code": "RUN_TIMEOUT", "decided_by": "timeout",
                       "message": "no COMPLETE marker within " + str(ARGS.timeout) + " seconds"})
    return result


def latest_run():
    root = runs_dir()
    if not os.path.isdir(root):
        return None
    names = sorted(os.listdir(root))
    return names[-1] if names else None


def run_dir(run_id):
    return os.path.join(runs_dir(), run_id)



def tool_questions_catalog(arguments):
    base = base_dir()
    catalogue = qpath.load_catalogue(base)
    problems = qpath.validate(catalogue, qpath.load_knowledge(base))
    return {"status": "ok" if not problems else "failed",
            "code": "CATALOGUE" if not problems else "CATALOGUE_INVALID",
            "version": catalogue["_version"],
            "max_questions_per_run": catalogue.get("max_questions_per_run"),
            "questions": [{"id": item["id"], "ask": item["ask"], "when": item["when"],
                           "answers_change": item["answers_change"],
                           "options": [option["value"] for option in item["options"]]}
                          for item in catalogue.get("questions", [])],
            "problems": problems}


def tool_questions_pending(arguments):
    return qpath.pending(base_dir(), arguments.get("run_id") or latest_run() or "")


def tool_questions_answer(arguments):
    run_id = arguments.get("run_id") or latest_run() or ""
    return qpath.answer(base_dir(), run_id, arguments.get("question_id", ""),
                        arguments.get("answer", ""), arguments.get("answered_by", ""),
                        project=arguments.get("project"), layer=arguments.get("layer"))


def tool_knowledge_list(arguments):
    return qpath.knowledge_list(base_dir(), arguments.get("kind"), arguments.get("status"))


def tool_knowledge_propose(arguments):
    return qpath.propose(base_dir(), arguments.get("id", ""), arguments.get("kind", ""),
                         arguments.get("key", ""), arguments.get("value", ""),
                         arguments.get("evidence", ""), arguments.get("lang", "en"),
                         arguments.get("source_run"))


def tool_knowledge_test(arguments):
    return qpath.test_entry(base_dir(), arguments.get("id", ""))


def tool_knowledge_promote(arguments):
    return qpath.promote(base_dir(), arguments.get("id", ""), arguments.get("approver", ""),
                         arguments.get("note", ""))


def tool_knowledge_coverage(arguments):
    return qpath.coverage(base_dir(), arguments.get("run_id") or latest_run() or "")


def tool_run_resume(arguments):
    run_id = arguments.get("run_id") or latest_run()
    if not run_id:
        return {"status": "refused", "code": "NO_RUNS", "message": "No runs on this machine yet."}
    manifest = qpath.load_manifest(base_dir(), run_id)
    dwg = manifest.get("drawing")
    if not dwg:
        return {"status": "refused", "code": "RESUME_NEEDS_DRAWING",
                "message": "the manifest for " + run_id + " does not name the drawing, so a resume "
                           "cannot be queued"}
    return run_job("resume", dwg, template=manifest.get("template"),
                   output=manifest.get("output"), dump=manifest.get("dump"),
                   run_id=run_id, project=manifest.get("project"))


def tool_plan_renew(arguments):
    return gate.renew(base_dir(), arguments.get("plan_digest", ""),
                      window=getattr(ARGS, "plan_window", gate.DEFAULT_WINDOW_SECONDS))


# ---------------------------------------------------------------- tools

def slim(payload):
    """The message rule: the smallest shape that carries the same information.

    Empty values are dropped, a coverage string is dropped when the counts already carry the same
    numbers, and a long list is cut to its first five plus a count. Nothing a caller needs to decide
    is removed; everything that only repeats what another field already said is.
    """
    if isinstance(payload, dict):
        trimmed = {}
        for key, value in payload.items():
            if value is None or value == "" or value == [] or value == {}:
                continue
            if key == "coverage" and "counts" in payload:
                continue
            if isinstance(value, list) and len(value) > 5 and key in ("refusals", "questions", "pending"):
                trimmed[key] = [slim(item) for item in value[:5]]
                trimmed[key + "_more"] = len(value) - 5
                continue
            trimmed[key] = slim(value)
        return trimmed
    if isinstance(payload, list):
        return [slim(item) for item in payload]
    return payload


def tool_dwg_inspect(arguments):
    drawing = str(arguments.get("dwg_path", ""))
    suffix = os.path.splitext(drawing)[1].lower()
    # Route by what the file is, and only by that. A .dwg and a .dxf are both read here, on this
    # machine, with our own reader - neither needs Revit or AutoCAD, and neither needs anything
    # running. Only an .rvt goes to the Revit bridge. Before this, a .dxf fell through to the
    # Revit path and came back as "No Revit executable is configured" - a refusal about the
    # wrong program for a file that never needed it. The result names the route that ran, so
    # nobody has to guess which one answered.
    if suffix == ".dwg":
        return _inspect_dwg(drawing, arguments)
    if suffix == ".dxf":
        return _inspect_dxf(drawing, arguments)
    if suffix != ".rvt":
        return {"status": "refused", "code": "not_a_drawing",
                "message": (f"{os.path.basename(drawing) or drawing} is not a drawing this build "
                            f"reads: it takes a .dwg or a .dxf here, and a .rvt through Revit.")}
    dump = arguments.get("dump_path") or (os.path.splitext(drawing)[0] + ".dump.json")
    result = run_job("inspect", drawing, dump=dump)
    if result.get("status") == "ok":
        result["dump"] = dump
        result["layers"] = [event.get("detail") for event in read_log(result["log"])["events"]
                            if str(event.get("step", "")).startswith("inspect:")]
    return result


def _inspect_dxf(path, arguments):
    """A DXF read by our own walk of its ENTITIES section - no converter, no Revit.

    The same reader the DWG route uses on what dwg2dxf hands it, so a person who exports a DXF
    and a person who opens the DWG beside it are not told two different things about one
    drawing.
    """
    from continuum_mcp.drawing.dwg_route import dxf_geometry

    if not os.path.exists(path):
        return {"status": "refused", "code": "no_such_file",
                "message": f"no such file: {path}"}
    try:
        got = dxf_geometry(path)
    except Exception as exc:
        return {"status": "refused", "code": "dxf_read_failed", "message": str(exc)[:400]}
    entities = got.get("entities") or []
    layers: dict[str, int] = {}
    classes: dict[str, int] = {}
    for entity in entities:
        layer = str(entity.get("layer") or "")
        layers[layer] = layers.get(layer, 0) + 1
        kind = str(entity.get("type") or "")
        classes[kind] = classes.get(kind, 0) + 1
    blocks = int(got.get("block_elements") or 0)
    if not entities and not blocks:
        return {"status": "refused", "code": "no_geometry",
                "message": (f"{os.path.basename(path)} has no entities in model or paper space: "
                            f"it is not unreadable, it has nothing drawn in it")}
    drawable = got.get("drawable") or []
    result = {
        "status": "blocks_only" if not entities and blocks else "ok",
        "route": "dxf",
        "version": "",
        "version_name": "DXF",
        "elements": len(entities),
        "geometry_count": int(got.get("geometry_count") or 0),
        # `pts`, the one name the model-facing tools use: the canonical reader (`core_geometry`),
        # the recogniser (`programs/autodesk/tools/model.py:_segments`) and the drawing server's
        # own adapter all read `pts`. This projection used to emit `points`, so `dwg.inspect`
        # answered in one vocabulary and `geometry_to_model` asked in another, and the chain
        # between them was a KeyError rather than a model.
        "geometry": [{"type": e.get("type"), "layer": e.get("layer"),
                      "pts": e.get("points")} for e in drawable[:2000]],
        "layers": [{"layer": name, "curves": count}
                   for name, count in sorted(layers.items(), key=lambda kv: (-kv[1], kv[0]))],
        "classes": dict(sorted(classes.items(), key=lambda kv: (-kv[1], kv[0]))),
        "blocks": blocks,
        # The counts a caller reads to know what happened, in the reader's own terms. `converted`
        # and `refused` counted the layers the old reader mapped or refused; this route reads
        # every layer, so those two numbers described a behaviour that no longer exists.
        "counts": {"elements": len(entities), "geometry": int(got.get("geometry_count") or 0),
                   "layers": len(layers), "classes": len(classes),
                   "routes_tried": 1, "routes_refused": 0},
        # Nothing refused on this route: it read the file or it refused the whole file. An empty
        # list here is a measured zero, and the count above is the same zero.
        "refusals": [],
    }
    if result["status"] == "blocks_only":
        result["message"] = (f"the drawing's content is inside blocks and none of it is placed: "
                             f"{blocks} entities sit in block definitions")
    return result


def _inspect_dwg(path, arguments):
    """A DWG read through the router: LibreDWG for the versions it handles, the native path
    where it is better, and a loud refusal when no route produces geometry."""
    # Absolute, not relative: the chat bridge loads this file by path under the name
    # 'revit_dwg_seed', which gives the module no package, so `from ..` raised
    # 'attempted relative import with no known parent package' on every dwg.inspect a
    # model asked for. The absolute form does not depend on how the loader names it.
    from continuum_mcp.drawing.dwg_route import DwgRouteError, NoGeometryError, read_dwg

    try:
        record = read_dwg(path, include_geometry=bool(arguments.get("include_entities")))
    except NoGeometryError as exc:
        return {"status": "refused", "code": "no_geometry", "message": str(exc)}
    except DwgRouteError as exc:
        code = "dwg_no_converter" if getattr(exc, "code", 0) == 4 else "dwg_read_failed"
        return {"status": "refused", "code": code, "message": str(exc)}
    result = {
        "status": "blocks_only" if record.get("blocks_only") else "ok",
        "route": record.get("path") or "",
        "version": record.get("version") or "",
        "version_name": record.get("version_name") or "",
        "elements": record.get("elements", 0),
        "geometry_count": record.get("geometry_count", 0),
        # The same projection as the DXF route, and for the same reason: one name on the surface.
        "geometry": [{"type": e.get("type"), "layer": e.get("layer"),
                      "pts": e.get("points")} for e in (record.get("geometry") or [])],
        "attempts": record.get("attempts") or [],
        # The counts a caller reads to know what happened, by name, and the routes that refused,
        # listed rather than only totalled. `converted` and `refused` used to count layers the
        # old reader mapped or refused; this reader reads every layer, so those two numbers
        # described a behaviour that no longer exists and the field is stated in the terms the
        # reader now works in.
        "counts": {"elements": record.get("elements", 0),
                   "geometry": record.get("geometry_count", 0),
                   "routes_tried": len(record.get("attempts") or []),
                   "routes_refused": sum(
                       1 for attempt in (record.get("attempts") or [])
                       if str(attempt.get("status", "")).lower() not in ("ok", ""))},
        "refusals": [attempt for attempt in (record.get("attempts") or [])
                     if str(attempt.get("status", "")).lower() not in ("ok", "")],
        "layers": sorted({element.get("layer") for element in (record.get("geometry") or [])
                          if element.get("layer")}),
    }
    if record.get("blocks_only"):
        # A drawing whose content lives inside block definitions is not an empty drawing and not
        # a no-geometry failure: it has content, and none of it is placed. Saying so is the whole
        # difference between a person opening their file and a person told their file is blank.
        result["message"] = (f"the drawing's content is inside blocks and none of it is placed: "
                             f"{record.get('elements', 0)} entities sit in block definitions")
    return result


def tool_model_build(arguments):
    result = run_job("build", arguments.get("dwg_path", ""),
                     template=arguments.get("template", ""),
                     output=arguments.get("output", ""),
                     project=arguments.get("project"))
    if not arguments.get("detail"):
        # Summary by default: the counts, the coverage line and the manifest verdict. The event
        # list and the element records are what run.log and entities.list are for.
        result.pop("events", None)
    return result


def tool_rebar_generate(arguments):
    # The add-in has no rebar mode yet. The contract is defined here so the model gets a named
    # refusal instead of an invented success.
    return {"status": "refused", "code": "REBAR_MODE_NOT_IMPLEMENTED",
            "message": "Rebar is generated inside model.build today: one bar on the floor the run "
                       "created. A separate rebar.generate pass is specified but not built.",
            "run_id": arguments.get("run_id", "")}


def tool_drawing_export(arguments):
    dwg = arguments.get("dwg_path", "")
    out = arguments.get("out_dir", "")
    if not dwg or not os.path.exists(dwg):
        return {"status": "failed", "code": "DWG_NOT_FOUND", "message": "no drawing at " + str(dwg)}
    if not ARGS.exporter:
        return {"status": "refused", "code": "EXPORTER_NOT_CONFIGURED",
                "message": "The AutoCAD exporter DLL is not configured. Pass --exporter, or run "
                           "accoreconsole with the exporter as export/README.md describes."}
    if not os.path.exists(ARGS.exporter):
        return {"status": "refused", "code": "EXPORTER_NOT_FOUND",
                "message": "No exporter at " + ARGS.exporter}
    # No directory is created on the way to this refusal. The exporter is an AutoCAD add-in, so
    # this server cannot export anything; making the output directory first was a side effect of
    # saying no, and it made the tool's write set larger than the description admitted.
    return {"status": "refused", "code": "EXPORT_NEEDS_AUTOCAD",
            "message": "The exporter is an AutoCAD add-in and needs accoreconsole or AutoCAD. "
                       "This server will not fake a dump, and it wrote nothing: no directory and "
                       "no file. A 2D drawing without AutoCAD is still available two other ways: "
                       "unified_export writes model.svg and model.dxf from the model, and "
                       "LibreDWG's dwg2SVG draws a DWG directly (local_runtime.libredwg.svg_of).",
            "exporter": ARGS.exporter, "out_dir": out}


def tool_map_list(arguments):
    entries = read_layers()
    if not entries:
        return {"status": "ok", "code": "NO_TABLE",
                "message": "No mapping table yet at " + layers_path() + ". The add-in writes the "
                           "defaults on its first run.",
                "version": "none", "entries": []}
    return {"status": "ok", "code": "TABLE", "version": layers_version(), "entries": entries}


def tool_map_set(arguments):
    layer = (arguments.get("layer") or "").strip()
    target = (arguments.get("target") or "").strip().lower()
    reason = (arguments.get("reason") or "").strip()
    allowed = ("wall", "floor", "column", "grid", "refuse")
    if not layer:
        return {"status": "failed", "code": "LAYER_REQUIRED", "message": "layer is required"}
    if target not in allowed:
        return {"status": "failed", "code": "TARGET_NOT_ALLOWED",
                "message": "target must be one of " + ", ".join(allowed)}
    if target == "refuse" and not reason:
        return {"status": "failed", "code": "REASON_REQUIRED",
                "message": "a refusal needs a written reason the model can show"}
    entries = read_layers()
    if not entries:
        entries = [{"layer": l, "target": t, "reason": r} for (l, t, r) in DEFAULT_LAYERS]
    replaced = False
    for entry in entries:
        if entry["layer"].lower() == layer.lower():
            entry["target"], entry["reason"] = target, reason
            replaced = True
    if not replaced:
        entries.append({"layer": layer, "target": target, "reason": reason})
    write_layers(entries)
    return {"status": "ok", "code": "TABLE_UPDATED", "version": layers_version(),
            "entries": entries, "message": layer + " now maps to " + target}


def tool_run_manifest(arguments):
    run_id = arguments.get("run_id") or latest_run()
    if not run_id:
        return {"status": "failed", "code": "NO_RUN", "message": "no run to read a manifest for"}
    if not os.path.exists(qpath.manifest_path(base_dir(), run_id)):
        return {"status": "failed", "code": "NO_MANIFEST", "message": "no manifest for " + str(run_id)}
    record = qpath.load_manifest(base_dir(), run_id)
    if not record:
        return {"status": "failed", "code": "NO_MANIFEST", "message": "no manifest for " + str(run_id)}
    if arguments.get("detail"):
        return {"status": "ok", "run_id": run_id, "manifest": record,
                "problems": mf.validate(record)}
    return dict({"status": "ok"}, **mf.summary(record))


def tool_entities_list(arguments):
    run_id = arguments.get("run_id") or latest_run()
    if not run_id:
        return {"status": "failed", "code": "NO_RUN", "message": "no run to read elements from"}
    if not os.path.exists(qpath.manifest_path(base_dir(), run_id)):
        return {"status": "failed", "code": "NO_MANIFEST", "message": "no manifest for " + str(run_id)}
    record = qpath.load_manifest(base_dir(), run_id)
    if not record:
        return {"status": "failed", "code": "NO_MANIFEST", "message": "no manifest for " + str(run_id)}
    page = mf.element_page(record, arguments.get("handle_from"), arguments.get("handle_to"),
                           arguments.get("limit") or 50)
    return dict({"status": "ok", "run_id": run_id}, **page)


def tool_run_status(arguments):
    run_id = arguments.get("run_id") or latest_run()
    if not run_id:
        return {"status": "refused", "code": "NO_RUNS", "message": "No runs on this machine yet."}
    log = os.path.join(run_dir(run_id), "run.log")
    manifest = qpath.load_manifest(base_dir(), run_id)
    # The same bytes run_job judged: this attempt's lines, not the whole history of the run. Reading
    # from zero made run.status report the first attempt's FAILED while run.resume reported the last
    # attempt's COMPLETE, on the same run, on the exact fail-answer-resume path this design exists
    # to support.
    offset = manifest.get("log_offset") or 0
    state = read_log(log, offset)
    host_exit = manifest.get("host_exit")
    if host_exit not in (None, 0):
        status, code = "failed", "HOST_EXIT"
    elif state["failed"]:
        status, code = "failed", "RUN_FAILED"
    elif manifest.get("status") == "paused" or state.get("paused"):
        status, code = "paused", "PAUSED"
    elif state["complete"]:
        status, code = "ok", "COMPLETE"
    elif state["malformed_count"]:
        status, code = "failed", "LOG_DAMAGED"
    elif state["events"]:
        status, code = "running", "IN_PROGRESS"
    else:
        status, code = "refused", "NO_LOG"
    marker_text = "FAILED" if state["failed"] else ("COMPLETE" if state["complete"] else "none")
    damaged_note = ("" if not state["malformed_count"] else
                    " (" + str(state["malformed_count"]) +
                    " line(s) of the log could not be read)")
    message = (state["failed"] or state["coverage"] or "") + damaged_note
    if host_exit not in (None, 0):
        message = ("the host process exited with code " + str(host_exit) +
                   " while the log's terminal marker was " + marker_text + damaged_note)
    return {"status": status, "code": code, "run_id": run_id, "log": log,
            "host": manifest.get("host"), "console_available": manifest.get("console_available"),
            "host_exit": host_exit, "malformed_lines": state["malformed_count"],
            "log_damaged": bool(state["malformed_count"]),
            "coverage": state["coverage"], "counts": coverage_fields(state["coverage"]),
            "refusals": state["refusals"], "message": message}


def tool_run_log(arguments):
    run_id = arguments.get("run_id") or latest_run()
    if not run_id:
        return {"status": "refused", "code": "NO_RUNS", "message": "No runs on this machine yet."}
    log = os.path.join(run_dir(run_id), "run.log")
    if not os.path.exists(log):
        return {"status": "refused", "code": "NO_LOG", "message": "No log at " + log}
    with open(log, "r", encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    limit = int(arguments.get("limit") or 200)
    lines = text.splitlines()
    return {"status": "ok", "code": "LOG", "run_id": run_id, "log": log,
            "lines": len(lines), "tail": lines[-limit:]}


TOOLS = [
    {
        "name": "dwg.inspect",
        "description": "Open a drawing and read it: opens the .dwg/.dxf file and reports its layers, curve counts and the "
                       "element type each layer maps to. Reads .dwg and .dxf with our own "
                       "reader - no Revit, no AutoCAD, nothing running. Changes nothing. Run it "
                       "before model.build so a refusal comes before any element exists.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dwg_path": {"type": "string", "description": "Absolute path: .dwg, .dxf, or .rvt for the Revit bridge"},
                "dump_path": {"type": "string", "description": "Where to write the dump JSON"},
            },
            "required": ["dwg_path"],
        },
    },
    {
        "name": "model.build",
        "description": "Build a Revit model from a DWG's curves and save it. Needs Revit "
                       "here; writes job.txt, runs/<run_id>/ and the .rvt. Without Revit, use "
                       "geometry_to_model.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dwg_path": {"type": "string"},
                "template": {"type": "string", "description": "Template .rvt to open"},
                "output": {"type": "string", "description": "Where to save the result .rvt"},
            },
            "required": ["dwg_path", "template", "output"],
        },
    },
    {
        "name": "rebar.generate",
        "description": "Place rebar on an existing host from a description. Specified, not built: "
                       "it answers with REBAR_MODE_NOT_IMPLEMENTED rather than a guess.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "host_id": {"type": "string"},
                "description": {"type": "string"},
            },
            "required": ["run_id", "host_id", "description"],
        },
    },
    {
        "name": "drawing.export",
        "description": "Export the open drawing through the AutoCAD add-in. Writes nothing "
                       "here; refuses with EXPORT_NEEDS_AUTOCAD when the add-in is missing. "
                       "Without AutoCAD, use model_to_dxf.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dwg_path": {"type": "string"},
                "out_dir": {"type": "string"},
            },
            "required": ["dwg_path", "out_dir"],
        },
    },
    {
        "name": "map.list",
        "description": "Read the layer to element-type mapping table and its version.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "map.set",
        "description": "Map one layer to wall, floor, column or grid, or refuse it with a written "
                       "reason. Writes the mapping table to <base>/layers.txt and returns the "
                       "table and its new version.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "layer": {"type": "string"},
                "target": {"type": "string", "enum": ["wall", "floor", "column", "grid", "refuse"]},
                "reason": {"type": "string"},
            },
            "required": ["layer", "target"],
        },
    },
    {
        "name": "run.manifest",
        "description": "Read a run's manifest. Summary by default: the route, the counts, the "
                       "coverage line and the validator's verdict. Pass detail to get the whole "
                       "record.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string", "description": "Defaults to the latest run"},
                "detail": {"type": "boolean", "description": "Return the whole manifest"},
            },
        },
    },
    {
        "name": "entities.list",
        "description": "One page of element records for a run, selected by source handle range. "
                       "Each record carries the rule id only; resolve it against the mapping table "
                       "you already hold.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string", "description": "Defaults to the latest run"},
                "handle_from": {"type": "string", "description": "Lowest source handle, hex"},
                "handle_to": {"type": "string", "description": "Highest source handle, hex"},
                "limit": {"type": "integer", "description": "Records per page, default 50"},
            },
        },
    },
    {
        "name": "run.status",
        "description": "One run: queued, running, complete, refused or failed, with the "
                       "coverage line, counts and refusals.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string"}},
        },
    },
    {
        "name": "run.log",
        "description": "The tail of a run's log, one JSON line per action.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string"}, "limit": {"type": "integer"}},
        },
    },
    {
        "name": "questions.catalog",
        "description": "The fixed question catalogue and its version, with the validation result. "
                       "Every question is checked to change what happens, so asking is never theatre.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "questions.pending",
        "description": "Questions waiting on a run, why the run paused if it did, and how many "
                       "questions a run may ask before it pauses.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string"}},
        },
    },
    {
        "name": "questions.answer",
        "description": "Answer one pending question. Returns one of three outcomes: a new mapping "
                       "(recorded in the project map with the answer as evidence), a small "
                       "correction (recorded in the manifest), or a refusal whose reason names this "
                       "question. It writes the answer into the run's record under runs/.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "question_id": {"type": "string"},
                "answer": {"type": "string"},
                "answered_by": {"type": "string", "description": "Who gave this answer"},
                "project": {"type": "string", "description": "Project the mapping is recorded for"},
                "layer": {"type": "string", "description": "The layer this answer settles. One "
                          "catalogue id can be pending for several layers at once, and without "
                          "this the answer settles whichever came first."},
            },
            "required": ["question_id", "answer", "answered_by"],
        },
    },
    {
        "name": "knowledge.list",
        "description": "The vocabulary: layer conventions, terms in Arabic and English, entity "
                       "classes, block names, failure signatures and corrections, each with its "
                       "status and evidence.",
        "inputSchema": {
            "type": "object",
            "properties": {"kind": {"type": "string"}, "status": {"type": "string"}},
        },
    },
    {
        "name": "knowledge.propose",
        "description": "Propose a candidate entry with its evidence. The candidate is written to "
                       "knowledge.proposals.json and the approved vocabulary in knowledge.json is "
                       "not touched until the entry passes a test on recorded drawings and a "
                       "person approves it.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string"}, "kind": {"type": "string"}, "key": {"type": "string"},
                "value": {"type": "string"}, "evidence": {"type": "string"},
                "lang": {"type": "string"}, "source_run": {"type": "string"},
            },
            "required": ["id", "kind", "key", "value", "evidence"],
        },
    },
    {
        "name": "knowledge.test",
        "description": "Run an entry's test against the recorded runs. A test on zero drawings "
                       "does not pass, and a disagreement with a recorded answer fails it. Writes "
                       "the result into knowledge.proposals.json for a candidate, or into "
                       "knowledge.json for an entry already in the table.",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string"}},
            "required": ["id"],
        },
    },
    {
        "name": "knowledge.promote",
        "description": "Move an entry into the approved table. Requires a passing test and the "
                       "name of the person who reviewed it. Writes the entry into knowledge.json "
                       "and removes it from knowledge.proposals.json.",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string"}, "approver": {"type": "string"},
                           "note": {"type": "string"}},
            "required": ["id", "approver"],
        },
    },
    {
        "name": "knowledge.coverage",
        "description": "How much the unit knew on a run, measured in entities: coverage, the "
                       "resolution mix, questions per hundred entities, and the state of the "
                       "vocabulary behind it.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string"}},
        },
    },
    {
        "name": "run.resume",
        "description": "Queue the rest of a paused run once its questions are answered. Writes "
                       "<base>/job.txt and appends this attempt to runs/<run_id>/run.log.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string"}},
        },
    },
    {
        "name": "plan.renew",
        "description": "Re-confirm a checked plan without rebuilding it: same steps, same "
                       "digest, a new expiry, provided the target still holds the bytes the plan "
                       "names and the path policy still allows it. Writes the plan record under "
                       "plans/ and nothing else.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "plan_digest": {"type": "string",
                                "description": "The digest plan.check returned"},
            },
            "required": ["plan_digest"],
        },
    },
]

# Every gated tool carries the same two fields: the plan itself, or the digest of a plan the gate
# already checked. They are added here instead of being repeated in nine schemas that would drift
# apart, and they are added only to the tools the gate governs.
for _entry in TOOLS:
    if _entry["name"] in gate.WRITE_COMMANDS:
        _properties = _entry["inputSchema"].setdefault("properties", {})
        _properties["plan"] = {
            "type": "object",
            "description": "The plan this gate checks, as named steps with id, command, "
                           "target and args."}
        _properties["plan_digest"] = {
            "type": "string",
            "description": "Digest of a plan the gate already checked. A write without it is "
                           "refused."}

HANDLERS = {
    "dwg.inspect": tool_dwg_inspect,
    "model.build": tool_model_build,
    "rebar.generate": tool_rebar_generate,
    "drawing.export": tool_drawing_export,
    "map.list": tool_map_list,
    "map.set": tool_map_set,
    "run.manifest": tool_run_manifest,
    "entities.list": tool_entities_list,
    "run.status": tool_run_status,
    "run.log": tool_run_log,
    "questions.catalog": tool_questions_catalog,
    "questions.pending": tool_questions_pending,
    "questions.answer": tool_questions_answer,
    "knowledge.list": tool_knowledge_list,
    "knowledge.propose": tool_knowledge_propose,
    "knowledge.test": tool_knowledge_test,
    "knowledge.promote": tool_knowledge_promote,
    "knowledge.coverage": tool_knowledge_coverage,
    "run.resume": tool_run_resume,
    "plan.renew": tool_plan_renew,
}


# ---------------------------------------------------------------- protocol

def send(message):
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def result(request_id, payload):
    send({"jsonrpc": "2.0", "id": request_id, "result": payload})


def error(request_id, code, message):
    send({"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}})


def handle(message):
    method = message.get("method")
    request_id = message.get("id")
    params = message.get("params") or {}

    if method == "initialize":
        result(request_id, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
            "instructions": "Inspect before you build. Every refusal names a layer and a count.",
        })
        return

    if method in ("notifications/initialized", "notifications/cancelled"):
        return

    if method == "ping":
        result(request_id, {})
        return

    if method == "tools/list":
        result(request_id, {"tools": TOOLS})
        return

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        handler = HANDLERS.get(name)
        if handler is None:
            error(request_id, -32602, "unknown tool: " + str(name))
            return
        # One gate for every tool call, before the handler runs, so no tool can forget it. A
        # refusal comes back as a normal result with status refused: the call worked, the request
        # is refused.
        grant = gate.check_call(base_dir(), name, arguments, sorted(HANDLERS),
                                window=getattr(ARGS, "plan_window",
                                               gate.DEFAULT_WINDOW_SECONDS))
        if isinstance(grant, dict):
            result(request_id, {
                "content": [{"type": "text", "text": json.dumps(grant, ensure_ascii=False,
                                                                separators=(",", ":"))}],
                "isError": False,
            })
            return
        try:
            with gate.executing(grant):
                payload = handler(arguments)
            payload = gate.settle(base_dir(), grant, name, arguments, payload)
        except Exception as failure:  # a broken tool is a tool error, not a protocol error
            result(request_id, {
                "content": [{"type": "text", "text": json.dumps({
                    "status": "failed", "code": "TOOL_EXCEPTION", "message": str(failure)})}],
                "isError": True,
            })
            return
        result(request_id, {
            "content": [{"type": "text", "text": json.dumps(slim(payload), ensure_ascii=False,
                                                            separators=(",", ":"))}],
            "isError": False,
        })
        return

    if request_id is not None:
        error(request_id, -32601, "method not found: " + str(method))


def main():
    global ARGS
    parser = argparse.ArgumentParser(description="Revit DWG Seed MCP server")
    parser.add_argument("--base", help="State directory (default: %%LOCALAPPDATA%%\\RevitDwgSeed)")
    parser.add_argument("--revit-exe", help="Revit.exe to launch for a queued job")
    parser.add_argument("--exporter", help="AutoCAD exporter DLL used by drawing.export")
    parser.add_argument("--revit-console",
                        help="A local revitcoreconsole.exe, if one is already on the machine. "
                             "Recorded as available and unsupported; never used as the normal route.")
    parser.add_argument("--timeout", type=int, default=900, help="Seconds to wait for a run")
    parser.add_argument("--plan-window", type=int, default=gate.DEFAULT_WINDOW_SECONDS,
                        help="Seconds a checked plan stays valid before it must be renewed")
    ARGS = parser.parse_args()

    qpath.ensure_artefacts(base_dir())

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        handle(message)


if __name__ == "__main__":
    main()
