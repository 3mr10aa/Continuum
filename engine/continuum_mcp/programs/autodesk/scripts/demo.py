"""End-to-end demo that runs anywhere (no Autodesk, no network).
Writes real outputs to examples/demo_output/ — RUNBOOK.md quotes them.
  python scripts/demo.py
"""
import json, os, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
os.environ.setdefault("AUTODESK_MCP_HOME", tempfile.mkdtemp())
from autodesk_mcp import server, dxf, model as M
from autodesk_mcp.aps import APS, FakeTransport

out = ROOT / "examples" / "demo_output"; out.mkdir(parents=True, exist_ok=True)
call = lambda n, a: server.mcp.call_tool(n, a)
def save(name, r):
    if r["isError"]:
        sys.exit(f"{name} FAILED: {r['content'][0]['text']}")
    text = json.dumps(r["structuredContent"], ensure_ascii=False, indent=2)
    for base in (str(ROOT), os.environ["AUTODESK_MCP_HOME"]):  # keep archive self-contained
        text = text.replace(json.dumps(base + os.sep)[1:-1], "").replace(base + os.sep, "")
    (out / f"{name}.json").write_text(text, encoding="utf-8")
    return r["structuredContent"]

sample = str(ROOT / "examples" / "sample_plan.dxf")
# 1) offline AutoCAD channel
save("1_dxf_extract", call("dxf_extract", {"dxf_path": sample, "save_to": str(out / "entities.json")}))
g = save("2_geometry_to_model", call("geometry_to_model", {"entities_path": str(out / "entities.json"),
                                                           "save_to": str(out / "model.json")}))
v = save("3_model_verify", call("model_verify", {"model_path": str(out / "model.json")}))
q = save("4_model_quantities", call("model_quantities", {"model_path": str(out / "model.json")}))
rt = save("5_pipeline_dxf_roundtrip", call("pipeline_dxf_roundtrip", {"dxf_path": sample,
                                                                       "out_dxf": str(out / "roundtrip.dxf")}))
# 2) cloud channel, simulated APS (same code path the real token uses)
fake = FakeTransport()
ents = dxf.read_dxf(sample)["entities"]
fake.workitem_outputs = {
    "JxExtractEntities": {"entities": json.dumps({"insunits": 4, "entities": ents}).encode()},
    "CanonicalToRevit": {"result": b"(simulated rvt)", "readback": (out / "model.json").read_bytes(),
                         "report": b'{"failures":[]}'}}
server._aps = APS(fake)
dwg = out / "input.dwg"; dwg.write_bytes(b"(simulated dwg)")
p = save("6_pipeline_dwg_to_revit_dryrun", call("pipeline_dwg_to_revit",
         {"dwg_path": str(dwg), "autocad_year": 2026, "revit_year": 2026, "out_dir": str(out)}))
save("7_run_journal", call("run_journal", {"run": p["run"]}))
dwg.unlink(); [f.unlink() for f in out.glob("*.rvt")]
print(json.dumps({"model": g["summary"], "verify_ok": v["ok"], "walls_m": q["walls"]["length_m"],
                  "dxf_roundtrip": rt["roundtrip"]["match"], "cloud_dryrun": p["status"],
                  "revit_roundtrip": p["roundtrip"]["match"], "aps_calls": len(fake.calls)}, indent=1))
