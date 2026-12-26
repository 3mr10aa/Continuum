"""Executable pipelines on top of APS: SENSE -> PLAN -> ACT -> VERIFY.
Each run writes a journal under $AUTODESK_MCP_HOME/runs/<run_id>/ (inputs, outputs, steps)
so the testing agent and the engineer can audit exactly what happened."""
from __future__ import annotations

import json
import os
import time
import uuid
from importlib import resources
from pathlib import Path

from . import da as DA, lessons, model as M
from .adapters import resolve_engine
from .aps import APS

from ....units import declared_or_refused
EXTRACT_ACTIVITY = "JxExtractEntities"
REVIT_ACTIVITY = "CanonicalToRevit"
REVIT_BUNDLE = "CanonicalToRevit"


def scale_or_refuse(data):
    """The factor this extract's numbers are in, or a refusal that names why there is none.

    The extract carried no unit. Scaling by one and calling the numbers millimetres is how an
    absent declaration became a measurement; the job stops and names it instead. This is a
    function rather than four lines inside the job so the refusal can be tested without a cloud
    session: a rule nobody can run is a rule nobody has checked.
    """
    declaration = declared_or_refused(data.get("insunits"))
    if not declaration["declared"]:
        raise RuntimeError(f"extraction refused: {declaration['reason']}")
    return declaration["mm_per_unit"]


class Run:
    def __init__(self, kind: str):
        self.id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        home = Path(os.environ.get("AUTODESK_MCP_HOME", Path.home() / ".autodesk_mcp"))
        self.dir = home / "runs" / self.id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.steps = []
        self.kind = kind

    def step(self, phase: str, name: str, **info):
        self.steps.append({"t": time.strftime("%H:%M:%S"), "phase": phase, "step": name, **info})
        self.save("journal.json", {"run": self.id, "kind": self.kind, "steps": self.steps})

    def save(self, name: str, data):
        p = self.dir / name
        if isinstance(data, (bytes, bytearray)):
            p.write_bytes(data)
        else:
            p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return str(p)


def _bucket(aps: APS) -> str:
    b = os.environ.get("APS_BUCKET") or f"agbim-{aps.nickname().lower()}"[:60]
    aps.ensure_bucket(b)
    return b


def extract_lisp() -> str:
    return resources.files(__package__).joinpath("resources/extract_entities.lsp").read_text(encoding="utf-8")


def ensure_extract_activity(aps: APS, year: int | None):
    """The extract activity's qualified id, and the engine it resolved to."""
    eng = resolve_engine("autocad", year, aps.engines())
    spec = {"id": EXTRACT_ACTIVITY, "engine": eng,
            "commandLine": ['$(engine.path)\\accoreconsole.exe /i "$(args[inputFile].path)" '
                            '/s "$(settings[script].path)"'],
            "parameters": {"inputFile": {"verb": "get", "localName": "input.dwg"},
                           "entities": {"verb": "put", "localName": "entities.json"}},
            "settings": {"script": {"value": extract_lisp() + "\n"}},
            "description": "Dump model-space geometry to JSON"}
    return aps.upsert_activity(spec)["qualifiedId"], eng


def ensure_revit_activity(aps: APS, year: int | None):
    """The Revit activity's qualified id, and the engine it resolved to."""
    eng = resolve_engine("revit", year, aps.engines())
    nick = aps.nickname()
    spec = {"id": REVIT_ACTIVITY, "engine": eng,
            "commandLine": [f'$(engine.path)\\revitcoreconsole.exe /al "$(appbundles[{REVIT_BUNDLE}].path)"'],
            "appbundles": [f"{nick}.{REVIT_BUNDLE}+prod"],
            "parameters": {"model": {"verb": "get", "localName": "model.json"},
                           "template": {"verb": "get", "localName": "template.rvt", "required": False},
                           "result": {"verb": "put", "localName": "result.rvt"},
                           "readback": {"verb": "put", "localName": "readback.json"},
                           "report": {"verb": "put", "localName": "report.json"}},
            "description": "canonical-bim/1 -> Revit"}
    return aps.upsert_activity(spec)["qualifiedId"], eng


def _put_arg(aps, bucket, key):
    return {"verb": "put", "url": aps.signed_url(bucket, key, "readwrite")}


def dwg_extract(aps: APS, dwg_path: str, year: int | None = None, run: Run | None = None) -> dict:
    run = run or Run("dwg_extract")
    bucket = _bucket(aps)
    key_in = f"{run.id}/input.dwg"
    aps.upload(bucket, key_in, Path(dwg_path).read_bytes())
    run.step("sense", "uploaded", key=key_in)
    act, eng = ensure_extract_activity(aps, year)
    wid, job = DA.submit(aps, run, act, {
        "inputFile": {"url": aps.signed_url(bucket, key_in, "read")},
        "entities": _put_arg(aps, bucket, f"{run.id}/entities.json")},
        engine=eng, input_path=dwg_path)
    st = aps.wait_workitem(wid)
    DA.finish(job, st["status"])
    run.step("sense", "workitem", id=wid, status=st["status"])
    if st["status"] != "success":
        lessons.record("autocad:extract", f"workitem {st['status']}: {st.get('reportTail', '')[-1500:]}",
                       product="autocad")
        raise RuntimeError(f"extraction failed: {st['status']} (see run {run.id})")
    data = json.loads(aps.download(bucket, f"{run.id}/entities.json") or b"{}")
    scale = scale_or_refuse(data)
    ents = data.get("entities", [])
    for e in ents:
        e["pts"] = [[p[0] * scale, p[1] * scale] for p in e["pts"]]
        if "radius" in e:
            e["radius"] *= scale
    run.save("entities.json", ents)
    return {"run": run.id, "entities": ents, "count": len(ents), "scale_to_mm": scale,
            "path": str(run.dir / "entities.json")}


def model_to_revit(aps: APS, model: dict, year: int | None = None, template_path: str | None = None,
                   run: Run | None = None, out_dir: str | None = None) -> dict:
    run = run or Run("model_to_revit")
    bucket = _bucket(aps)
    k = lambda n: f"{run.id}/{n}"
    aps.upload(bucket, k("model.json"), json.dumps(model).encode())
    args = {"model": {"url": aps.signed_url(bucket, k("model.json"), "read")},
            "result": _put_arg(aps, bucket, k("result.rvt")),
            "readback": _put_arg(aps, bucket, k("readback.json")),
            "report": _put_arg(aps, bucket, k("report.json"))}
    if template_path:
        aps.upload(bucket, k("template.rvt"), Path(template_path).read_bytes())
        args["template"] = {"url": aps.signed_url(bucket, k("template.rvt"), "read")}
    act, eng = ensure_revit_activity(aps, year)
    wid, job = DA.submit(aps, run, act, args, engine=eng)
    st = aps.wait_workitem(wid)
    DA.finish(job, st["status"])
    run.step("act", "revit_workitem", id=wid, status=st["status"])
    if st["status"] != "success":
        lessons.record("revit:create", f"workitem {st['status']}: {st.get('reportTail', '')[-1500:]}",
                       product="revit")
        raise RuntimeError(f"Revit workitem failed: {st['status']} (see run {run.id})")
    rvt = aps.download(bucket, k("result.rvt"))
    readback = json.loads(aps.download(bucket, k("readback.json")) or b"{}")
    report = json.loads(aps.download(bucket, k("report.json")) or b"{}")
    rvt_path = run.save("result.rvt", rvt)
    if out_dir:
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        rvt_path = str(Path(out_dir) / f"{run.id}.rvt")
        Path(rvt_path).write_bytes(rvt)
    run.save("readback.json", readback)
    run.save("report.json", report)
    cmp = M.compare(model, readback) if readback.get("walls") is not None else {"match": None}
    run.step("verify", "roundtrip", **cmp)
    return {"run": run.id, "rvt": rvt_path, "report": report, "roundtrip": cmp,
            "object_urn": APS.urn(f"urn:adsk.objects:os.object:{bucket}/{k('result.rvt')}")}


def dwg_to_revit(aps: APS, dwg_path: str, autocad_year=None, revit_year=None, wall_height=3000.0,
                 template_path=None, out_dir=None, allow_errors=False) -> dict:
    run = Run("dwg_to_revit")
    ex = dwg_extract(aps, dwg_path, autocad_year, run)                       # SENSE
    mdl = M.recognize(ex["entities"], height=wall_height)                    # PLAN
    run.save("model.json", mdl)
    v = M.verify(mdl)                                                        # VERIFY (pre-act)
    run.save("verify_pre.json", v)
    run.step("plan", "recognized", walls=len(mdl["walls"]), openings=len(mdl["openings"]),
             columns=len(mdl["columns"]), errors=v["errors"])
    if not mdl["walls"]:
        return {"run": run.id, "status": "needs_input",
                "question": "No walls recognized. Which layer(s) hold the walls, and what is the drawing unit?",
                "layers": sorted({e.get('layer', '') for e in ex["entities"]})}
    if v["errors"] and not allow_errors:
        return {"run": run.id, "status": "blocked_by_verification", "verify": v,
                "next": "fix model (edit model.json) and call model_to_revit, or rerun with allow_errors"}
    res = model_to_revit(aps, mdl, revit_year, template_path, run, out_dir)  # ACT + VERIFY (post)
    return {"run": run.id, "status": "draft_ready_for_engineer_review", "verify": v,
            "quantities": M.quantities(mdl), **res}
