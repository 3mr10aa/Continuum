#!/usr/bin/env python3
"""The question path and the knowledge ledger.

Refusal is the last step, not the first. When the unit meets a gap it cannot resolve from the
mapping table, it selects a question from the fixed catalogue, and the answer resolves to one of
three outcomes: a new mapping, a small recorded correction, or a refusal whose reason names the
question that settled it.

Everything here is standard library and file based, because the same contract has to run in two
places: this server, and the Revit add-in which cannot host Python.
"""
import hashlib
import re
import contextlib
import json
import uuid
import os
import tempfile
import time

import filelock

HERE = os.path.dirname(os.path.abspath(__file__))
TARGETS = ("wall", "floor", "column", "grid")
EFFECT_KINDS = ("map", "correct", "refuse")


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def read_json(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path, payload):
    """Write atomically, with a temp file only this writer can name.

    A shared "<path>.tmp" is one file two writers fight over: the loser's replace either resurrects
    the other writer's bytes or fails, and a half-written temp becomes a JSONDecodeError that kills
    every later read of the project map.
    """
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    handle_fd, temporary = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(handle_fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
            handle.write("\n")
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


@contextlib.contextmanager
def project_lock(base, project):
    """One writer at a time on a project's decision map: read-modify-write needs the whole span.

    The lock itself is filelock.exclusive, because fcntl is Unix-only and this server runs on
    Windows: an unconditional `import fcntl` here killed the process at import time on the only
    machine it is meant to run on.
    """
    path = project_map_path(base, project)
    with filelock.exclusive(path + ".lock"):
        yield


def encode_token(text):
    """A layer name or value as one job-file token: "=" and "%" and newlines cannot survive raw."""
    return str(text if text is not None else "").replace("%", "%25").replace("=", "%3D") \
        .replace("\n", " ").replace("\r", " ")


def decode_token(text):
    return str(text if text is not None else "").replace("%3D", "=").replace("%25", "%")


def layer_key(name):
    """AutoCAD layer names are case-insensitive, so two spellings are one layer."""
    return str(name or "").strip().upper()


def append_decision(base, project, row):
    """Append one row to a project's map under the lock, and return the whole map as it now stands."""
    with project_lock(base, project):
        store = read_json(project_map_path(base, project), {"project": project, "mappings": []})
        store["mappings"].append(row)
        write_json(project_map_path(base, project), store)
        return store


def append_jsonl(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")


def content_version(path):
    """The version of an artefact is the hash of its bytes, not a number a person types."""
    if not os.path.exists(path):
        return "absent"
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()[:16]


# ------------------------------------------------------------------ catalogue

def ensure_artefacts(base):
    """Copy the shipped catalogue and vocabulary into the state directory on first use."""
    copied = []
    for name in ("questions.json", "knowledge.json"):
        source = os.path.join(HERE, name)
        target = os.path.join(base, name)
        if os.path.exists(source) and not os.path.exists(target):
            os.makedirs(base, exist_ok=True)
            with open(source, "rb") as reader:
                payload = reader.read()
            with open(target, "wb") as writer:
                writer.write(payload)
            copied.append(target)
    compile_for_addin(base)
    return copied


def compile_predicate(predicate):
    parts = [predicate["gap"]]
    if "script" in predicate:
        parts.append(predicate["script"])
    for key in ("max_gap_mm", "max_dim_mm"):
        if key in predicate:
            parts.append(key + "=" + str(predicate[key]))
    return ",".join(parts)


def compile_for_addin(base):
    """One catalogue, two readers. questions.json is the source; this writes the line form the
    add-in parses without a JSON library, so the rules cannot drift between the two sides."""
    catalogue = load_catalogue(base)
    lines = ["# compiled from questions.json; the add-in reads this form, never the JSON",
             "version=" + catalogue["_version"],
             "max=" + str(catalogue.get("max_questions_per_run", 5))]
    for question in catalogue.get("questions", []):
        when = ",".join(compile_predicate(p) for p in question.get("when", []))
        lines.append("|".join(["Q", question["id"], when,
                               (question.get("ask") or "").replace("|", "/"),
                               (question.get("answers_change") or "").replace("|", "/")]))
        for option in question.get("options", []):
            effect = option["effect"]
            extra = effect.get("target") or effect.get("correction") or effect.get("reason", "")
            lines.append("|".join(["O", question["id"], option["value"],
                                   (option.get("label") or "").replace("|", "/"),
                                   effect["kind"], str(extra).replace("|", "/")]))
    path = os.path.join(base, "questions.txt")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    return path


def catalogue_path(base):
    shipped = os.path.join(base, "questions.json")
    return shipped if os.path.exists(shipped) else os.path.join(HERE, "questions.json")


def knowledge_path(base):
    shipped = os.path.join(base, "knowledge.json")
    return shipped if os.path.exists(shipped) else os.path.join(HERE, "knowledge.json")


def load_catalogue(base):
    path = catalogue_path(base)
    payload = read_json(path, {"questions": [], "max_questions_per_run": 0})
    payload["_path"] = path
    payload["_version"] = content_version(path)
    return payload


def load_knowledge(base):
    path = knowledge_path(base)
    payload = read_json(path, {"entries": []})
    payload["_path"] = path
    payload["_version"] = content_version(path)
    return payload


def effect_signature(effect):
    if effect["kind"] == "map":
        return "map:" + effect["target"]
    if effect["kind"] == "correct":
        return "correct:" + effect["correction"]
    return "refuse:" + effect.get("reason", "")


def validate(catalogue, knowledge=None):
    """A question that cannot change what happens is a bug, so the catalogue is checked."""
    problems = []
    if int(catalogue.get("max_questions_per_run", 0)) < 1:
        problems.append("max_questions_per_run must be at least 1")
    seen = set()
    corrections = set()
    if knowledge:
        corrections = {entry["key"] for entry in knowledge.get("entries", [])
                       if entry.get("kind") == "correction"}
    for question in catalogue.get("questions", []):
        qid = question.get("id", "")
        if not qid:
            problems.append("a question has no id")
            continue
        if qid in seen:
            problems.append(qid + ": duplicate id")
        seen.add(qid)
        if not question.get("answers_change"):
            problems.append(qid + ": answers_change is empty, so the answer may not change anything")
        if not question.get("when"):
            problems.append(qid + ": no when predicate, so it could be asked about any gap")
        options = question.get("options") or []
        if len(options) < 2:
            problems.append(qid + ": fewer than two options, so it is not a question")
        signatures = set()
        for option in options:
            effect = option.get("effect") or {}
            if effect.get("kind") not in EFFECT_KINDS:
                problems.append(qid + ": option " + str(option.get("value")) + " has no valid effect")
                continue
            if effect["kind"] == "map" and effect.get("target") not in TARGETS:
                problems.append(qid + ": map target " + str(effect.get("target")) + " is not one the unit can create")
            if effect["kind"] == "correct":
                if corrections and effect.get("correction") not in corrections:
                    problems.append(qid + ": correction " + str(effect.get("correction")) + " is not in the vocabulary")
            if effect["kind"] == "refuse" and not effect.get("reason"):
                problems.append(qid + ": a refusal option without a reason")
            signatures.add(effect_signature(effect))
        if len(signatures) < 2:
            problems.append(qid + ": every option produces the same effect, so asking is theatre")
    return problems


def predicate_matches(predicate, gap):
    if predicate.get("gap") and predicate["gap"] != gap.get("kind"):
        return False
    if "max_gap_mm" in predicate:
        value = gap.get("gap_mm")
        if value is None or float(value) > float(predicate["max_gap_mm"]):
            return False
    if "max_dim_mm" in predicate:
        for field in ("width_mm", "height_mm"):
            value = gap.get(field)
            if value is None or float(value) > float(predicate["max_dim_mm"]):
                return False
    if "script" in predicate:
        if (gap.get("script") or "latin") != predicate["script"]:
            return False
    return True


def select(catalogue, gap):
    """Deterministic: the first question whose every predicate matches the gap, in file order."""
    for question in catalogue.get("questions", []):
        predicates = question.get("when") or []
        if predicates and all(predicate_matches(p, gap) for p in predicates):
            return question
    return None


def render(question, gap):
    text = question.get("ask", "")
    values = {key: ("" if value is None else str(value)) for key, value in gap.items()}
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    # An add-in that did not send a field leaves its placeholder in the sentence. A person reading
    # the question must not see "{curve_classes}", so an unfilled one is dropped and the sentence is
    # closed up around it.
    text = re.sub(r"\{[A-Za-z_]+\}", "", text)
    text = re.sub(r"\s+", " ", text).replace(" .", ".").replace(" ,", ",").strip()
    return text


def gloss_for(knowledge, layer):
    """The vocabulary's reading of a layer name, used to fill the Arabic-name question."""
    layer_lower = (layer or "").lower()
    for entry in knowledge.get("entries", []):
        if entry.get("kind") == "term" and entry["key"] and entry["key"] in (layer or ""):
            return entry["value"]
        if entry.get("kind") == "layer_convention" and entry["key"].lower() == layer_lower:
            return entry["value"]
    return "unknown"


# ------------------------------------------------------------------ records

def project_map_path(base, project):
    return os.path.join(base, "projects", project, "mappings.json")


def decision_rows(base, project):
    return read_json(project_map_path(base, project), {"project": project, "mappings": []})["mappings"]


def project_decisions(base, project, dwg_sha256=None):
    """The decision in force per layer, for this project and this drawing revision.

    Rows are append-only and in order, so the last non-withdrawn row for a layer wins. A row taken
    for different drawing bytes does not apply: the drawing changed under it.
    """
    latest = {}
    for row in decision_rows(base, project):
        if dwg_sha256 and row.get("dwg_sha256") and row["dwg_sha256"] != dwg_sha256:
            continue
        layer = layer_key(row.get("layer"))
        if row.get("withdrawn"):
            # A tombstone is the latest state for its layer: the decision is gone, not overridden.
            latest.pop(layer, None)
            continue
        latest[layer] = row
    return {layer: row.get("target") for layer, row in latest.items() if row.get("target")}


def gap_kind_for_question(base, question_id):
    """The gap kind a catalogue question answers, for an add-in that does not send gap=."""
    if not question_id:
        return ""
    for question in load_catalogue(base).get("questions", []):
        if question.get("id") == question_id:
            for predicate in question.get("when") or []:
                if predicate.get("gap"):
                    return predicate["gap"]
    return ""


def answered_decisions(base, run_id, dwg_sha256=None):
    """Every answered question of this run, as (kind, scope, value), whatever its kind.

    A layer answer becomes map.<layer>=<target>. Everything else - a correction, a refusal, a gap
    that has no layer at all - becomes <kind>.<scope>=<value>, because the add-in reads the job file
    and nothing else, and an answer it never sees is an answer that never happened.
    """
    manifest = load_manifest(base, run_id)
    # A resume after the drawing changed must not replay a decision taken on other bytes. The
    # manifest records the revision the answers were given against; a different one asks again.
    if dwg_sha256 and manifest.get("dwg_sha256") and manifest["dwg_sha256"] != dwg_sha256:
        return []
    rows = []
    seen = {}
    for item in manifest.get("questions", []):
        if item.get("status") != "answered":
            continue
        effect = item.get("effect") or {}
        gap = item.get("gap") or {}
        if gap.get("layer"):
            scope = "layer:" + gap["layer"]
        elif gap.get("block_name"):
            scope = "block:" + gap["block_name"]
        elif gap.get("block"):
            scope = "block:" + gap["block"]
        else:
            scope = "drawing:*"
        kind = effect.get("kind")
        row = None
        if kind == "map" and effect.get("target"):
            row = ("map", scope, effect["target"])
        elif kind == "correct" and effect.get("correction"):
            row = ("correct", scope, effect["correction"])
        elif kind == "refuse":
            row = ("refuse", scope, effect.get("reason") or "refused")
        if row is None:
            continue
        # One line per layer: the last answer given is the one in force, never two contradictory
        # lines for the same AutoCAD layer in different case.
        key = (row[0], scope.split(":", 1)[0] + ":" + layer_key(scope.split(":", 1)[-1]))
        if key in seen:
            rows[seen[key]] = row
        else:
            seen[key] = len(rows)
            rows.append(row)
    return rows


def manifest_path(base, run_id):
    return os.path.join(base, "runs", run_id, "manifest.json")


def load_manifest(base, run_id):
    return read_json(manifest_path(base, run_id), {
        "run_id": run_id,
        "route": "desktop-revit",
        "entities_total": 0,
        "counts": {"resolved_by_mapping": 0, "resolved_by_project_answer": 0,
                   "resolved_by_correction": 0, "needed_question": 0, "refused": 0},
        "questions": [], "corrections": [], "refusals": [],
    })


def save_manifest(base, manifest):
    write_json(manifest_path(base, manifest["run_id"]), manifest)


def answered_mappings(base, run_id, dwg_sha256=None):
    """The layer mappings this run already has an answer for.

    This is the return path. The add-in reads job.txt and layers.txt and nothing else, so an answer
    that lives only in the manifest or the project map never reaches it. Every answered mapping is
    written into the next job file, in the order the answers were given.
    """
    manifest = load_manifest(base, run_id)
    if dwg_sha256 and manifest.get("dwg_sha256") and manifest["dwg_sha256"] != dwg_sha256:
        return []
    rows = []
    for item in manifest.get("questions", []):
        if item.get("status") != "answered":
            continue
        effect = item.get("effect") or {}
        if effect.get("kind") != "map":
            continue
        layer = (item.get("gap") or {}).get("layer")
        if layer and effect.get("target"):
            rows.append((layer, effect["target"]))
    return rows


def ask(base, run_id, gap, project=None, dwg_sha256=None, question_id=None):
    """Put a gap to the catalogue. Returns the question, the pending record, and whether the run
    has to pause. An answer already recorded for this layer short circuits the question."""
    catalogue = load_catalogue(base)
    knowledge = load_knowledge(base)
    manifest = load_manifest(base, run_id)
    manifest.setdefault("catalogue_version", catalogue["_version"])
    manifest.setdefault("knowledge_version", knowledge["_version"])

    if project:
        in_force = project_decisions(base, project, dwg_sha256)
        if gap.get("layer") in in_force:
            manifest["counts"]["resolved_by_project_answer"] += 1
            manifest.setdefault("resolved_from_project", []).append({
                "layer": gap.get("layer"), "target": in_force[gap["layer"]],
                "asked_at": now()})
            save_manifest(base, manifest)
            return {"status": "resolved", "question": None, "target": in_force[gap["layer"]],
                    "record": project_map_path(base, project)}

    # An add-in that names the question it is asking is taken at its word when the catalogue has it:
    # its gap may be missing a field the catalogue's predicate wants, and that is the add-in's
    # evidence to give, not a reason to substitute a different question.
    question = None
    if question_id:
        question = next((item for item in catalogue.get("questions", [])
                         if item.get("id") == question_id), None)
    if question is None:
        question = select(catalogue, gap)
    if question is None:
        manifest["counts"]["refused"] += 1
        manifest["refusals"].append({"layer": gap.get("layer"), "count": gap.get("count"),
                                     "question_id": None,
                                     "reason": "no question in catalogue " + catalogue["_version"]
                                               + " covers gap " + str(gap.get("kind"))})
        save_manifest(base, manifest)
        return {"status": "refused", "question": None,
                "reason": "no question covers this gap; refused with the gap kind named",
                "record": manifest_path(base, run_id)}

    asked = [item for item in manifest["questions"] if item.get("status") == "pending"]
    if len(asked) >= int(catalogue.get("max_questions_per_run", 5)):
        manifest["status"] = "paused"
        manifest["paused_reason"] = ("reached max_questions_per_run="
                                     + str(catalogue.get("max_questions_per_run"))
                                     + " with " + str(len(asked)) + " unanswered")
        save_manifest(base, manifest)
        return {"status": "paused", "question": None, "reason": manifest["paused_reason"],
                "pending": [item["question_id"] for item in asked],
                "record": manifest_path(base, run_id)}

    entry = {"question_id": question["id"], "asked": render(question, gap), "gap": gap,
             "options": [{"value": option["value"], "label": option.get("label", "")}
                         for option in question["options"]],
             "status": "pending", "asked_at": now()}
    manifest["questions"].append(entry)
    manifest["counts"]["needed_question"] += 1
    save_manifest(base, manifest)
    append_jsonl(os.path.join(base, "runs", run_id, "questions.jsonl"),
                 dict(entry, event="asked"))
    return {"status": "question", "question": entry, "record": manifest_path(base, run_id)}


def answer(base, run_id, question_id, value, answered_by, project=None, layer=None):
    """Apply an answer. One of three outcomes, each with its own record."""
    catalogue = load_catalogue(base)
    knowledge = load_knowledge(base)
    manifest = load_manifest(base, run_id)
    # A revision: no question id, a layer and a new value. It supersedes the decision in force for
    # the same layer and drawing revision, and is recorded as a new row, never an edit.
    if not question_id and layer and value == "withdraw":
        project = project or manifest.get("project")
        if not project:
            return {"status": "failed", "code": "REVISION_NEEDS_PROJECT",
                    "message": "a withdrawal has to name the project whose decision it removes"}
        store = read_json(project_map_path(base, project), {"project": project, "mappings": []})
        previous = None
        for row in store["mappings"]:
            if row.get("layer") == layer and not row.get("withdrawn"):
                previous = row
        if previous is None:
            return {"status": "failed", "code": "NOTHING_TO_WITHDRAW",
                    "message": "no decision in force for " + layer + " in " + project}
        decision_id = "dec-" + uuid.uuid4().hex[:12]
        # A tombstone: the row stays, and says it no longer applies and why.
        append_decision(base, project, {
            "decision_id": decision_id,
            "supersedes_decision_id": previous.get("decision_id"),
            "layer": layer, "target": None, "withdrawn": True,
            "reason": answered_by and ("withdrawn by " + answered_by) or "withdrawn",
            "answered_by": answered_by or "unknown", "ts": now(),
            "dwg_sha256": previous.get("dwg_sha256") or manifest.get("dwg_sha256") or ""})
        append_jsonl(os.path.join(base, "runs", run_id, "answers.jsonl"),
                     {"event": "withdrawn", "layer": layer, "at": now(),
                      "supersedes": previous.get("decision_id")})
        return {"status": "ok", "outcome": "withdrawn", "layer": layer,
                "decision_id": decision_id, "supersedes_decision_id": previous.get("decision_id"),
                "detail": layer + " no longer has a decision in " + project}

    if not question_id and layer and value:
        project = project or manifest.get("project")
        if not project:
            return {"status": "failed", "code": "REVISION_NEEDS_PROJECT",
                    "message": "a revision has to name the project whose decision it replaces"}
        if value not in ("wall", "column", "grid", "floor", "refuse"):
            return {"status": "failed", "code": "ANSWER_NOT_AN_OPTION",
                    "message": value + " is not a target this server knows"}
        store = read_json(project_map_path(base, project), {"project": project, "mappings": []})
        previous = None
        for row in store["mappings"]:
            if row.get("layer") == layer and not row.get("withdrawn") \
                    and row.get("dwg_sha256") == (manifest.get("dwg_sha256") or ""):
                previous = row
        decision_id = "dec-" + uuid.uuid4().hex[:12]
        append_decision(base, project, {
            "decision_id": decision_id,
            "supersedes_decision_id": previous.get("decision_id") if previous else None,
            "layer": layer, "target": value, "question_id": None, "answer": value,
            "answered_by": answered_by or "unknown", "ts": now(),
            "dwg_sha256": manifest.get("dwg_sha256") or "",
            "evidence": {"revision": True}})
        append_jsonl(os.path.join(base, "runs", run_id, "answers.jsonl"),
                     {"event": "revised", "layer": layer, "target": value,
                      "supersedes": previous.get("decision_id") if previous else None, "at": now()})
        return {"status": "ok", "outcome": "revised", "layer": layer, "target": value,
                "decision_id": decision_id,
                "supersedes_decision_id": previous.get("decision_id") if previous else None,
                "detail": layer + " now maps to " + value + " for this drawing revision"}

    question = next((item for item in catalogue.get("questions", [])
                     if item["id"] == question_id), None)
    if question is None:
        return {"status": "failed", "code": "QUESTION_NOT_IN_CATALOGUE",
                "message": "no question " + str(question_id) + " in catalogue " + catalogue["_version"]}
    # One catalogue id can be pending for several layers at once, so an answer names the layer it
    # settles. Without that, answering Q-LAYER-TARGET twice answers the same layer twice and leaves
    # the others open.
    pending = next((item for item in manifest["questions"]
                    if item.get("question_id") == question_id and item.get("status") == "pending"
                    and (layer is None or (item.get("gap") or {}).get("layer") == layer)), None)
    if pending is None:
        return {"status": "failed", "code": "QUESTION_NOT_PENDING",
                "message": question_id + " is not pending on run " + run_id}
    option = next((item for item in question["options"] if item["value"] == value), None)
    if option is None:
        return {"status": "failed", "code": "ANSWER_NOT_AN_OPTION",
                "message": str(value) + " is not an option of " + question_id + ": "
                           + ", ".join(item["value"] for item in question["options"])}
    if not answered_by:
        return {"status": "failed", "code": "ANSWERER_REQUIRED",
                "message": "an answer has to name who gave it"}

    effect = option["effect"]
    pending["status"] = "answered"
    pending["answer"] = value
    pending["answered_by"] = answered_by
    pending["answered_at"] = now()
    pending["effect"] = effect
    gap = pending.get("gap", {})
    record = {"run_id": run_id, "question_id": question_id, "answer": value,
              "answered_by": answered_by, "effect": effect, "gap": gap, "at": now()}

    counts = manifest.setdefault("counts", {})
    if effect["kind"] == "map":
        target = effect["target"]
        counts["resolved_by_mapping"] = int(counts.get("resolved_by_mapping", 0)) + 1
        project = project or manifest.get("project")
        if project:
            store = read_json(project_map_path(base, project), {"project": project, "mappings": []})
            # Append-only: a revision never edits the row it replaces, it names it.
            previous = None
            for row in store["mappings"]:
                if row.get("layer") == gap.get("layer") and not row.get("withdrawn"):
                    previous = row
            decision_id = "dec-" + uuid.uuid4().hex[:12]
            store["mappings"].append({
                "decision_id": decision_id,
                "supersedes_decision_id": previous.get("decision_id") if previous else None,
                "layer": gap.get("layer"), "target": target, "question_id": question_id,
                "answer": value, "answered_by": answered_by, "ts": now(),
                "dwg_sha256": manifest.get("dwg_sha256") or "",
                "evidence": {"count": gap.get("count"), "curve_classes": gap.get("curve_classes"),
                             "catalogue_version": catalogue["_version"]}})
            record["decision_id"] = decision_id
            write_json(project_map_path(base, project), store)
            record["project_map"] = project_map_path(base, project)
        record["outcome"] = "mapped"
        record["detail"] = (gap.get("layer") or "layer") + " now maps to " + target
    elif effect["kind"] == "correct":
        correction = {"id": effect["correction"], "question_id": question_id, "answer": value,
                      "layer": gap.get("layer"), "before": gap, "at": now(),
                      "definition": next((entry["value"] for entry in knowledge.get("entries", [])
                                          if entry.get("kind") == "correction"
                                          and entry["key"] == effect["correction"]), "")}
        manifest["corrections"].append(correction)
        counts["resolved_by_correction"] = int(counts.get("resolved_by_correction", 0)) + 1
        record["outcome"] = "corrected"
        record["detail"] = effect["correction"] + " applied to " + (gap.get("layer") or "the gap")
    else:
        refusal = {"layer": gap.get("layer"), "count": gap.get("count"),
                   "question_id": question_id, "answer": value,
                   "reason": effect.get("reason", ""), "at": now()}
        manifest["refusals"].append(refusal)
        # "refused" counts refused curves and is part of the coverage sum, so an answer that
        # decides a refusal is counted separately. It does not move the run's curve numbers.
        counts["refusals_decided"] = int(counts.get("refusals_decided", 0)) + 1
        record["outcome"] = "refused"
        record["detail"] = (gap.get("layer") or "the gap") + " refused: " + refusal["reason"]

    # questions_open is what a client watches for progress; an answer has to move it.
    if "questions_open" in counts:
        counts["questions_open"] = max(0, int(counts.get("questions_open") or 0) - 1)
    if not [item for item in manifest["questions"] if item.get("status") == "pending"]:
        manifest["status"] = "running"
        manifest.pop("paused_reason", None)
    save_manifest(base, manifest)
    append_jsonl(os.path.join(base, "runs", run_id, "answers.jsonl"),
                 dict(record, event="answered"))
    record["record"] = manifest_path(base, run_id)
    record["status"] = "ok"
    record["manifest"] = {key: manifest[key] for key in
                          ("status", "counts", "corrections", "refusals") if key in manifest}
    return record


def pending(base, run_id):
    manifest = load_manifest(base, run_id)
    items = [item for item in manifest["questions"] if item.get("status") == "pending"]
    return {"status": "ok", "code": "PENDING", "run_id": run_id, "count": len(items),
            "pending": items, "run_state": manifest.get("status", "unknown"),
            "paused_reason": manifest.get("paused_reason"),
            "max_questions_per_run": load_catalogue(base).get("max_questions_per_run")}


# ------------------------------------------------------------------ coverage

def coverage(base, run_id):
    """How much the unit actually knew on this drawing, measured in entities, not in file size."""
    manifest = load_manifest(base, run_id)
    counts = manifest.get("counts", {})
    total = int(manifest.get("entities_total") or 0)
    resolved = (int(counts.get("resolved_by_mapping", 0))
                + int(counts.get("resolved_by_project_answer", 0))
                + int(counts.get("resolved_by_correction", 0)))
    refused = int(counts.get("refused", 0))
    asked = len(manifest.get("questions", []))
    knowledge = load_knowledge(base)
    entries = knowledge.get("entries", [])
    by_status = {}
    for entry in entries:
        by_status[entry.get("status", "unknown")] = by_status.get(entry.get("status", "unknown"), 0) + 1
    tested = sum(1 for entry in entries if entry.get("test"))
    passing = sum(1 for entry in entries if entry.get("test", {}).get("passed"))
    if total:
        coverage_pct = round(100.0 * (resolved + refused) / total, 2)
        asked_pct = round(100.0 * asked / total, 2)
        refused_pct = round(100.0 * refused / total, 2)
    else:
        coverage_pct = asked_pct = refused_pct = 0.0
    return {
        "status": "ok", "code": "COVERAGE", "run_id": run_id,
        "entities_total": total,
        "resolved": resolved, "refused": refused, "questions_asked": asked,
        "coverage_pct": coverage_pct,
        "questions_per_100_entities": asked_pct,
        "refused_pct": refused_pct,
        "mix": {"by_approved_mapping": counts.get("resolved_by_mapping", 0),
                "by_project_answer": counts.get("resolved_by_project_answer", 0),
                "by_correction": counts.get("resolved_by_correction", 0),
                "needed_question": counts.get("needed_question", 0),
                "refused": refused},
        "knowledge": {"version": knowledge["_version"], "entries": len(entries),
                      "by_status": by_status, "with_a_test": tested, "tests_passing": passing,
                      "tested_share_pct": round(100.0 * tested / len(entries), 2) if entries else 0.0},
        "measured": "entities resolved or refused, over entities read; file size is not a measure",
    }

# ------------------------------------------------------------------ knowledge

PROPOSALS = "knowledge.proposals.json"
KINDS = ("layer_convention", "term", "entity_class", "block_name", "failure_signature",
         "correction")


def knowledge_path(base):
    """The vocabulary this state directory owns - and never the copy shipped beside the code.

    The old fallback returned the shipped file when the state directory had none, so a proposal
    written with no vocabulary in the base landed inside the server's own install directory. That
    is not a state directory a run may change, so the path is the state directory's, full stop,
    and a caller that finds nothing there is refused rather than redirected.
    """
    return os.path.join(base, "knowledge.json")


def proposals_path(base):
    """Candidates live here. A proposal is not the vocabulary, so it is not in the vocabulary."""
    return os.path.join(base, PROPOSALS)


def installed(base):
    return os.path.exists(knowledge_path(base))


def not_installed(base):
    return {"status": "refused", "code": "KNOWLEDGE_NOT_INSTALLED",
            "message": "No vocabulary at " + knowledge_path(base) + ", so nothing was written. "
                       "The server copies its shipped knowledge.json into a state directory when "
                       "it starts against one; this directory has none. Start the server with this "
                       "--base, or copy knowledge.json in yourself. The copy shipped beside the "
                       "code is never written to."}


def load_proposals(base):
    payload = read_json(proposals_path(base), {"entries": []})
    if not isinstance(payload.get("entries"), list):
        payload["entries"] = []
    return payload


def find_entry(knowledge, entry_id):
    return next((entry for entry in knowledge.get("entries", []) if entry.get("id") == entry_id), None)


def find_any(base, entry_id):
    """The entry and where it lives: "proposals" for a candidate, "vocabulary" for the table."""
    proposals = load_proposals(base)
    entry = find_entry(proposals, entry_id)
    if entry is not None:
        return entry, "proposals", proposals
    knowledge = load_knowledge(base)
    entry = find_entry(knowledge, entry_id)
    if entry is not None:
        return entry, "vocabulary", knowledge
    return None, "", None


def write_entries(path, entries):
    write_json(path, {"entries": entries})


def propose(base, entry_id, kind, key, value, evidence, lang="en", source_run=None):
    """A candidate, written where candidates live. The approved table is not touched.

    The old body appended the candidate straight into knowledge.json before any test or approval,
    which made the description's "a proposal changes nothing until it passes a test" false. The
    behaviour was the defect, not the sentence: an unapproved entry sitting in the approved table
    is one `knowledge.list --status approved` away from being read as agreed vocabulary.
    """
    if not installed(base):
        return not_installed(base)
    knowledge = load_knowledge(base)
    proposals = load_proposals(base)
    if find_entry(knowledge, entry_id) or find_entry(proposals, entry_id):
        return {"status": "failed", "code": "ENTRY_EXISTS",
                "message": entry_id + " already exists; propose a new id or deprecate the old one"}
    if kind not in KINDS:
        return {"status": "failed", "code": "KIND_NOT_ALLOWED",
                "message": kind + " is not a knowledge kind"}
    if not evidence:
        return {"status": "failed", "code": "EVIDENCE_REQUIRED",
                "message": "a proposal without evidence is a guess with a filename"}
    entry = {"id": entry_id, "kind": kind, "key": key, "value": value, "lang": lang,
             "status": "proposed", "evidence": evidence, "source_run": source_run,
             "proposed_at": now(), "test": None, "history": []}
    proposals["entries"].append(entry)
    write_entries(proposals_path(base), proposals["entries"])
    return {"status": "ok", "code": "PROPOSED", "entry": entry, "wrote": proposals_path(base),
            "vocabulary_version": knowledge["_version"],
            "vocabulary_entries": len(knowledge.get("entries", [])),
            "message": entry_id + " is written to " + PROPOSALS + " as a candidate. The approved "
                       "vocabulary is unchanged: still " + str(len(knowledge.get("entries", [])))
                       + " entries at version " + knowledge["_version"] + "."}


# Which recorded field an entry's key has to match before a run can agree or disagree with it.
EVIDENCE_FIELDS = {
    "layer_convention": ("layer",),
    "block_name": ("block", "block_name"),
    "entity_class": ("classes", "curve_classes"),
    "failure_signature": ("reason", "signature", "failure"),
}


def entry_test(base, entry):
    """Run one entry's test against the recorded runs. Returns the result block."""
    kind = entry.get("kind")
    runs_root = os.path.join(base, "runs")
    drawings = 0
    matched = 0
    agreements = 0
    disagreements = []
    if os.path.isdir(runs_root):
        for run_id in sorted(os.listdir(runs_root)):
            manifest = read_json(manifest_path(base, run_id))
            if not manifest:
                continue
            drawings += 1
            for item in manifest.get("questions", []):
                gap = item.get("gap") or {}
                effect = item.get("effect") or {}
                if kind == "correction":
                    if effect.get("correction") == entry.get("key"):
                        matched += 1
                        agreements += 1
                    continue
                fields = EVIDENCE_FIELDS.get(kind, ())
                recorded = ""
                for name in fields:
                    value = gap.get(name)
                    if value:
                        recorded = str(value)
                        break
                if not recorded or entry.get("key", "").lower() not in recorded.lower():
                    continue
                matched += 1
                landed = (effect.get("target") or effect.get("correction")
                          or effect.get("reason") or "")
                if landed == entry.get("value"):
                    agreements += 1
                elif effect:
                    disagreements.append({"run_id": run_id, "matched": recorded, "effect": effect})
            for refusal in manifest.get("refusals") or []:
                if kind == "failure_signature" and entry.get("key", "").lower() in str(refusal).lower():
                    matched += 1
                    if entry.get("value", "") in str(refusal):
                        agreements += 1
                    else:
                        disagreements.append({"run_id": run_id, "refusal": str(refusal)[:200]})
    testable = kind in EVIDENCE_FIELDS or kind == "correction"
    passed = bool(testable and matched and not disagreements)
    return {"drawings_seen": drawings, "entities_matched": matched, "agreements": agreements,
            "disagreements": disagreements[:20], "passed": passed, "testable": testable,
            "at": now(),
            "note": ("a " + str(kind) + " entry has no recorded run that can agree or disagree "
                     "with it, so this test cannot pass; it needs a run log that exercised the "
                     "entry" if not testable else
                     "no recorded evidence yet: a test cannot pass on zero drawings"
                     if not matched else
                     "agrees with every recorded answer" if passed else
                     "disagrees with recorded answers")}


def test_entry(base, entry_id):
    """A test needs evidence: recorded runs where this entry was exercised. No drawings, no pass."""
    if not installed(base):
        return not_installed(base)
    entry, where, _ = find_any(base, entry_id)
    if entry is None:
        return {"status": "failed", "code": "ENTRY_NOT_FOUND", "message": "no entry " + entry_id}
    result = entry_test(base, entry)
    entry["test"] = result
    if result["passed"]:
        entry["status"] = "tested"
    entry.setdefault("history", []).append({"event": "test", "passed": result["passed"],
                                            "at": result["at"]})
    if where == "proposals":
        proposals = load_proposals(base)
        proposals["entries"] = [entry if item.get("id") == entry_id else item
                                for item in proposals["entries"]]
        write_entries(proposals_path(base), proposals["entries"])
        version = content_version(proposals_path(base))
    else:
        knowledge = load_knowledge(base)
        knowledge["entries"] = [entry if item.get("id") == entry_id else item
                                for item in knowledge.get("entries", [])]
        knowledge.pop("_path", None)
        knowledge.pop("_version", None)
        write_json(knowledge_path(base), knowledge)
        version = content_version(knowledge_path(base))
    return {"status": "ok", "code": "TESTED" if result["passed"] else "TEST_FAILED",
            "entry_id": entry_id, "test": result, "entry_lives_in": where, "version": version}


def promote(base, entry_id, approver, note):
    """Promotion needs a passing test and a named person. It is the only path into the table."""
    if not installed(base):
        return not_installed(base)
    entry, where, _ = find_any(base, entry_id)
    if entry is None:
        return {"status": "failed", "code": "ENTRY_NOT_FOUND", "message": "no entry " + entry_id}
    test = entry.get("test") or {}
    if not test.get("passed"):
        return {"status": "refused", "code": "TEST_NOT_PASSED",
                "message": entry_id + " has no passing test on recorded drawings, so it cannot be "
                                       "promoted"}
    if not approver:
        return {"status": "refused", "code": "APPROVER_REQUIRED",
                "message": "promotion needs the name of the person who reviewed it"}
    entry["status"] = "approved"
    entry["approved_by"] = approver
    entry["approved_at"] = now()
    entry["approval_note"] = note or ""
    entry.setdefault("history", []).append({"event": "promote", "by": approver,
                                            "at": entry["approved_at"]})
    knowledge = load_knowledge(base)
    entries = knowledge.get("entries", [])
    if any(item.get("id") == entry_id for item in entries):
        entries = [entry if item.get("id") == entry_id else item for item in entries]
    else:
        entries.append(entry)
    knowledge["entries"] = entries
    knowledge.pop("_path", None)
    knowledge.pop("_version", None)
    write_json(knowledge_path(base), knowledge)
    if where == "proposals":
        proposals = load_proposals(base)
        proposals["entries"] = [item for item in proposals["entries"]
                                if item.get("id") != entry_id]
        write_entries(proposals_path(base), proposals["entries"])
    return {"status": "ok", "code": "PROMOTED", "entry_id": entry_id,
            "version": content_version(knowledge_path(base)),
            "message": entry_id + " approved by " + approver + "; every later run records this "
                                  "version"}


def knowledge_list(base, kind=None, status=None):
    knowledge = load_knowledge(base)
    proposals = load_proposals(base)
    entries = list(knowledge.get("entries", [])) + list(proposals.get("entries", []))
    by_status = {}
    for entry in entries:
        by_status[entry.get("status", "unknown")] = by_status.get(entry.get("status", "unknown"), 0) + 1
    shown = entries
    if kind:
        shown = [entry for entry in shown if entry.get("kind") == kind]
    if status:
        shown = [entry for entry in shown if entry.get("status") == status]
    return {"status": "ok", "code": "KNOWLEDGE", "version": knowledge["_version"],
            "installed": installed(base), "proposals": len(proposals.get("entries", [])),
            "total": len(entries), "returned": len(shown),
            "by_status": by_status, "entries": shown}
