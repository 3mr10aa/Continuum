#!/usr/bin/env python3
"""The question path, end to end, with the records it writes.

This is the demonstration the plan asks for: one unmapped entity that is not refused, but asked
about, answered, recorded, and then resolved without a question next time.
"""
import json
import os
import shutil
import sys

import questions as qpath

DEMO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "demo")
BASE = os.path.join(DEMO, "state")
PROJECT = "zagazig-tower"
RUN = "run-20261207-203000-demo01"
FAILS = []


def check(name, condition, detail=""):
    print(("PASS  " if condition else "FAIL  ") + name + (("  -> " + str(detail)) if detail and not condition else ""))
    if not condition:
        FAILS.append(name)


def main():
    if os.path.isdir(DEMO):
        shutil.rmtree(DEMO)
    os.makedirs(BASE)
    qpath.ensure_artefacts(BASE)

    catalogue = qpath.load_catalogue(BASE)
    knowledge = qpath.load_knowledge(BASE)
    problems = qpath.validate(catalogue, knowledge)
    check("the shipped catalogue validates", problems == [], problems)
    check("ten questions, five per run before a pause",
          len(catalogue["questions"]) == 10 and catalogue["max_questions_per_run"] == 5,
          (len(catalogue["questions"]), catalogue["max_questions_per_run"]))

    # ---- the catalogue has two readers, and they read the same rules
    compiled_path = qpath.compile_for_addin(BASE)
    compiled = [line for line in open(compiled_path, encoding="utf-8").read().splitlines()
                if line.strip() and not line.startswith("#")]
    version = compiled[0].split("=", 1)[1]
    cap = compiled[1].split("=", 1)[1]
    questions_in_file = [line.split("|") for line in compiled if line.startswith("Q|")]
    options_in_file = [line.split("|") for line in compiled if line.startswith("O|")]
    check("the compiled catalogue carries the JSON catalogue's version",
          version == catalogue["_version"], (version, catalogue["_version"]))
    check("the compiled catalogue carries the question cap", cap == "5", cap)
    check("every question survives the compile", len(questions_in_file) == 10,
          len(questions_in_file))
    check("every question keeps at least two options in the add-in form",
          all(len([o for o in options_in_file if o[1] == q[1]]) >= 2 for q in questions_in_file),
          [q[1] for q in questions_in_file])
    check("the add-in form selects the same question for an unmapped Latin layer",
          questions_in_file[0][1] == "Q-LAYER-TARGET" and "layer_unmapped" in questions_in_file[0][2],
          questions_in_file[0][:3])

    manifest = qpath.load_manifest(BASE, RUN)
    manifest["drawing"] = "C:/jobs/zagazig-tower/plan.dwg"
    manifest["entities_total"] = 65
    manifest["catalogue_version"] = catalogue["_version"]
    manifest["knowledge_version"] = knowledge["_version"]
    qpath.save_manifest(BASE, manifest)

    # ---- 1. an unmapped entity gets a question, not a refusal
    gap = {"kind": "layer_unmapped", "layer": "S-BEAM", "count": 34,
           "curve_classes": "Line", "script": "latin"}
    first = qpath.ask(BASE, RUN, gap, project=PROJECT)
    check("an unmapped layer is asked about, not refused", first["status"] == "question",
          first)
    check("the question is the one the catalogue selects for this gap",
          first["question"]["question_id"] == "Q-LAYER-TARGET", first["question"]["question_id"])
    check("the question is rendered with the layer, the count and the class",
          "S-BEAM" in first["question"]["asked"] and "34" in first["question"]["asked"],
          first["question"]["asked"])
    print("      question shown to the person: " + first["question"]["asked"])

    # ---- 2. outcome one: a new mapping, with the answer as evidence
    mapped = qpath.answer(BASE, RUN, "Q-LAYER-TARGET", "wall", "Amr", project=PROJECT)
    check("answering with an element type maps the layer", mapped["outcome"] == "mapped", mapped)
    project_map = qpath.read_json(qpath.project_map_path(BASE, PROJECT))
    row = project_map["mappings"][0]
    check("the project map records the layer, the target and the question",
          row["layer"] == "S-BEAM" and row["target"] == "wall"
          and row["question_id"] == "Q-LAYER-TARGET", row)
    check("the project map carries the answer as its evidence",
          row["answered_by"] == "Amr" and row["evidence"]["count"] == 34, row["evidence"])
    check("the answer is written as a line in answers.jsonl",
          os.path.exists(os.path.join(BASE, "runs", RUN, "answers.jsonl")))

    # ---- 3. the same gap next time is resolved without a question
    again = qpath.ask(BASE, RUN, dict(gap), project=PROJECT)
    check("the same layer is resolved from the project map, with no question",
          again["status"] == "resolved" and again["question"] is None, again)

    # ---- 4. outcome two: a small correction, recorded in the manifest
    small = {"kind": "small_closed_loop", "layer": "S-COLS", "count": 4,
             "width_mm": 300, "height_mm": 300, "curve_classes": "Line"}
    asked = qpath.ask(BASE, RUN, small)
    check("a small closed loop is asked about",
          asked["status"] == "question" and asked["question"]["question_id"] == "Q-SMALL-RECT",
          asked.get("question"))
    corrected = qpath.answer(BASE, RUN, "Q-SMALL-RECT", "column", "Amr")
    check("answering column produces a recorded correction", corrected["outcome"] == "corrected",
          corrected)
    correction = corrected["manifest"]["corrections"][0]
    check("the correction names the rule and keeps the before state",
          correction["id"] == "C-COLUMN-FROM-LOOP" and correction["before"]["width_mm"] == 300,
          correction)

    # ---- 5. outcome three: a refusal that names the question that settled it
    dims = {"kind": "dimension_entities", "layer": "A-DIM", "count": 12}
    qpath.ask(BASE, RUN, dims)
    refused = qpath.answer(BASE, RUN, "Q-DIMENSION-ROLE", "refuse", "Amr")
    check("answering refuse produces a refusal", refused["outcome"] == "refused", refused)
    refusal = refused["manifest"]["refusals"][0]
    check("the refusal names the question and the answer that settled it",
          refusal["question_id"] == "Q-DIMENSION-ROLE" and refusal["answer"] == "refuse"
          and "driven dimensions" in refusal["reason"], refusal)

    # ---- 6. a run pauses at the cap instead of refusing
    for index in range(5):
        qpath.ask(BASE, RUN, {"kind": "layer_unmapped", "layer": "X-LAYER-" + str(index),
                              "count": 3, "curve_classes": "Line", "script": "latin"})
    paused = qpath.ask(BASE, RUN, {"kind": "layer_unmapped", "layer": "X-LAYER-9",
                                   "count": 3, "curve_classes": "Line", "script": "latin"})
    check("the sixth question pauses the run instead of asking or refusing",
          paused["status"] == "paused", paused)
    waiting = qpath.pending(BASE, RUN)
    check("five questions are waiting and the run says it is paused",
          waiting["count"] == 5 and waiting["run_state"] == "paused", waiting.get("count"))
    qpath.answer(BASE, RUN, "Q-LAYER-TARGET", "grid", "Amr")
    still = qpath.pending(BASE, RUN)
    check("answering one of five leaves the run paused on the other four",
          still["run_state"] == "paused" and still["count"] == 4, (still["run_state"], still["count"]))
    for _ in range(4):
        qpath.answer(BASE, RUN, "Q-LAYER-TARGET", "grid", "Amr")
    check("answering the last one resumes the run", qpath.pending(BASE, RUN)["run_state"] == "running")

    # ---- 7. an answer becomes durable knowledge only through test and review
    proposed = qpath.propose(BASE, "L-S-BEAM", "layer_convention", "S-BEAM", "wall",
                             "answered on " + PROJECT + " by Amr, 34 lines, one wall per line",
                             source_run=RUN)
    check("a proposal is accepted with its evidence", proposed["status"] == "ok", proposed)
    blocked = qpath.promote(BASE, "L-S-BEAM", "Amr", "")
    check("a proposal cannot be promoted before it has a passing test",
          blocked["code"] == "TEST_NOT_PASSED", blocked)
    tested = qpath.test_entry(BASE, "L-S-BEAM")
    check("the test runs against the recorded runs and passes on the recorded answer",
          tested["test"]["passed"] and tested["test"]["entities_matched"] >= 1, tested["test"])
    unapproved = qpath.promote(BASE, "L-S-BEAM", "", "")
    check("a passing test still needs a named reviewer",
          unapproved["code"] == "APPROVER_REQUIRED", unapproved)
    promoted = qpath.promote(BASE, "L-S-BEAM", "Amr", "reviewed on the tower drawing")
    check("promotion with a test and a reviewer succeeds", promoted["code"] == "PROMOTED", promoted)
    check("promotion changes the vocabulary version",
          promoted["version"] != knowledge["_version"], promoted["version"])
    empty = qpath.propose(BASE, "L-NO-EVIDENCE", "layer_convention", "X", "wall", "")
    check("a proposal without evidence is refused", empty["code"] == "EVIDENCE_REQUIRED", empty)

    # ---- 8. the measured number, not the file size
    cover = qpath.coverage(BASE, RUN)
    check("coverage is measured in entities", cover["entities_total"] == 65, cover["entities_total"])
    resolved = (cover["mix"]["by_approved_mapping"] + cover["mix"]["by_project_answer"]
                + cover["mix"]["by_correction"])
    check("the coverage percentage is the resolved and refused share of the entities read",
          cover["coverage_pct"] == round(100.0 * (resolved + cover["mix"]["refused"]) / 65, 2),
          (cover["coverage_pct"], resolved))
    check("coverage reports the resolution mix",
          set(cover["mix"]) == {"by_approved_mapping", "by_project_answer", "by_correction",
                                "needed_question", "refused"}, cover["mix"])
    check("coverage reports the vocabulary state behind it",
          cover["knowledge"]["entries"] > 50 and "approved" in cover["knowledge"]["by_status"],
          cover["knowledge"])
    print("      coverage: " + json.dumps(cover["mix"]) + " -> " + str(cover["coverage_pct"]) + "%")

    # ---- 9. the record set that a run leaves behind
    print()
    for path in sorted([os.path.join(BASE, "projects", PROJECT, "mappings.json"),
                        os.path.join(BASE, "runs", RUN, "manifest.json"),
                        os.path.join(BASE, "runs", RUN, "answers.jsonl"),
                        os.path.join(BASE, "runs", RUN, "questions.jsonl"),
                        os.path.join(BASE, "knowledge.json")]):
        print("      record " + path + ("  (" + str(os.path.getsize(path)) + " bytes)" if os.path.exists(path) else "  MISSING"))
        check("record exists: " + os.path.basename(path), os.path.exists(path))

    print()
    if FAILS:
        print("FAILED: " + ", ".join(FAILS))
        return 1
    print("all question-path checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
