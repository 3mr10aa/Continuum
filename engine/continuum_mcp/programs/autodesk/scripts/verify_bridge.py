"""Acceptance run for the desktop bridge — run ONCE on Windows with AutoCAD (or Civil 3D) open
and AgbimBridge.dll NETLOADed on an empty drawing. Produces evidence, not claims:
  python scripts/verify_bridge.py
Writes examples/bridge_evidence/<timestamp>.json. Until such a file exists in the repo,
the bridge status in RUNBOOK.md stays UNVERIFIED (enforced by tests).
Exit code 0 only if every check passed."""
import json, platform, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
from autodesk_mcp import local, model as M

checks, ev = [], {"started": time.strftime("%Y-%m-%dT%H:%M:%S"), "host": platform.platform()}


def check(name, cond, detail=None):
    checks.append({"check": name, "pass": bool(cond), "detail": detail})
    print(("PASS " if cond else "FAIL ") + name, "" if cond else detail)


try:
    st = local.call("/status"); ev["status"] = st
    check("status reachable + authenticated", "acad" in st, st)
    before = local.call("/extract")
    n0 = len(before["entities"])
    mdl = json.loads((ROOT / "examples" / "sample_model.json").read_text(encoding="utf-8"))
    d = local.call("/draw", {"model": mdl}); ev["draw"] = d
    expected = 2 * len(mdl["walls"]) + len(mdl["columns"])
    check("draw: all entities confirmed in DB", d.get("ok") and d.get("verified_in_db") == expected, d)
    after = local.call("/extract")
    check("extract sees exactly the new entities", len(after["entities"]) - n0 == expected,
          {"before": n0, "after": len(after["entities"])})
    walls = M.recognize([e for e in after["entities"] if e.get("layer") in ("A-WALL", "S-COLS")])
    check("re-recognized walls == drawn walls", len(walls["walls"]) == len(mdl["walls"]),
          {"walls": len(walls["walls"])})
    name = f"verify_{int(time.time())}.dwg"
    sv = local.call("/saveas", {"name": name, "overwrite": False}); ev["saveas"] = sv
    check("saveas verified (bytes, re-read count, association kept)", sv.get("ok"), sv)
    try:
        local.call("/saveas", {"name": "..\\escape.dwg"})
        check("saveas rejects path escape", False, "accepted")
    except local.BridgeError as e:
        check("saveas rejects path escape", "HTTP 500" in str(e) or "bare file name" in str(e), str(e))
    try:
        local.call("/saveas", {"name": name})
        check("saveas refuses silent overwrite", False, "overwrote")
    except local.BridgeError as e:
        check("saveas refuses silent overwrite", "exists" in str(e), str(e))
    try:
        local.call("/civil/alignments"); check("civil route answers (Civil 3D)", True)
    except local.BridgeError as e:
        check("civil route gives clear error on plain AutoCAD", "plain AutoCAD" in str(e), str(e))
    print("\nNow check by hand: <output root>\\bridge_audit.jsonl has one line per write (ok AND error),")
    print("and pressing Ctrl+S in AutoCAD still saves to the ORIGINAL drawing path.")
except local.BridgeError as e:
    check("bridge reachable", False, str(e))

ev["checks"] = checks
ev["all_passed"] = all(c["pass"] for c in checks)
out = ROOT / "examples" / "bridge_evidence"; out.mkdir(parents=True, exist_ok=True)
f = out / f"{time.strftime('%Y%m%d-%H%M%S')}.json"
f.write_text(json.dumps(ev, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"\nevidence: {f.relative_to(ROOT)}  all_passed={ev['all_passed']}")
sys.exit(0 if ev["all_passed"] else 1)
