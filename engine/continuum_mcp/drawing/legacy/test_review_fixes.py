"""The five silent wrong-model paths from the adversarial review, each as a check.

Every check here is written to fail against the build before the fix and pass after it. Run with an
optional server path argument to test an older build:

    python3 test_review_fixes.py [path/to/server.py]
"""
import json
import os
import shutil
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import manifest as mf
import questions as qpath

failures = []


def check(name, condition, detail=""):
    if condition:
        print("PASS  " + name)
    else:
        print("FAIL  " + name + "  -> " + str(detail)[:300])
        failures.append(name)


def fresh_base():
    base = tempfile.mkdtemp(prefix="review-")
    return base


def write_manifest(base, run_id, payload):
    directory = os.path.join(base, "runs", run_id)
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump(payload, handle)


def main():
    # 1. A resume must not carry a decision taken on different drawing bytes.
    base = fresh_base()
    write_manifest(base, "run-old", {
        "run_id": "run-old",
        "dwg_sha256": "f6b12539",
        "questions": [{"status": "answered", "gap": {"layer": "S-WALL", "kind": "layer_unmapped"},
                       "effect": {"kind": "map", "target": "wall"}}],
    })
    try:
        stale = qpath.answered_decisions(base, "run-old", dwg_sha256="c4772f0a")
        same = qpath.answered_decisions(base, "run-old", dwg_sha256="f6b12539")
        check("1a a decision taken on other drawing bytes does not reach the job file",
              stale == [], stale)
        check("1b and the same bytes still do", same == [("map", "layer:S-WALL", "wall")], same)
    except TypeError as error:
        check("1a a decision taken on other drawing bytes does not reach the job file", False, error)
        check("1b and the same bytes still do", False, error)
    shutil.rmtree(base, ignore_errors=True)

    # 2. entities.list must not report nothing when the manifest holds element records.
    record = {"counts": {"created": 6}, "elements": [
        {"element_id": "1", "handle": "S-WALL-" + str(n), "kind": "wall", "layer": "S-WALL"}
        for n in range(1, 7)]}
    page = mf.element_page(record)
    check("2a a manifest with 6 element records lists 6", page.get("count") == 6, page)
    check("2b and returns them rather than skipping the handles it cannot parse",
          page.get("returned") == 6, page)
    mixed = {"elements": [{"element_id": "1", "handle": "1A"}, {"element_id": "2"}]}
    check("2c an element with no handle is listed, not dropped",
          mf.element_page(mixed).get("returned") == 2, mf.element_page(mixed))

    # 3. AutoCAD layer names are case-insensitive, so two spellings are one layer.
    base = fresh_base()
    path = qpath.project_map_path(base, "p1")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"project": "p1", "mappings": [
            {"layer": "S-WALL", "target": "wall", "dwg_sha256": "aa", "decision_id": "d1"},
            {"layer": "s-wall", "target": "column", "dwg_sha256": "aa", "decision_id": "d2"},
        ]}, handle)
    decisions = qpath.project_decisions(base, "p1", "aa")
    check("3a two spellings of one layer produce one decision, not two",
          len(decisions) == 1, decisions)
    shutil.rmtree(base, ignore_errors=True)

    # 4. A layer name may contain the separator.
    encoded = qpath.encode_token("A=B")
    check("4a a layer name containing = is escaped", "=" not in encoded, encoded)
    check("4b and comes back unchanged", qpath.decode_token(encoded) == "A=B",
          qpath.decode_token(encoded))
    line = "map." + encoded + "=wall"
    check("4c so a line reader splits it into one layer and one target",
          line.split("=", 1)[0] == "map." + encoded, line)

    # 5. Two answers at once must both survive, and must not corrupt the map.
    base = fresh_base()
    errors = []

    def writer(n):
        try:
            qpath.append_decision(base, "p2", {"layer": "L" + str(n), "target": "wall",
                                               "dwg_sha256": "aa", "decision_id": "d" + str(n)})
        except Exception as error:  # noqa: BLE001 - the failure itself is the evidence
            errors.append(repr(error))

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    try:
        rows = qpath.decision_rows(base, "p2")
    except Exception as error:  # noqa: BLE001
        rows = []
        errors.append(repr(error))
    check("5a eight answers written at once all survive", len(rows) == 8, (len(rows), errors))
    check("5b and the map is still readable", not errors, errors)
    shutil.rmtree(base, ignore_errors=True)

    print("")
    if failures:
        print(str(len(failures)) + " failure(s)")
        return 1
    print("all review-fix checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
