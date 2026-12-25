"""Unified Autodesk MCP server — tool surface.
Run:  python -m autodesk_mcp          (stdio; add to any MCP host)
"""
from __future__ import annotations

import base64
import json
from pathlib import Path

from . import da as DA, lessons, model as M, pipelines as P
from .adapters import PRODUCTS, resolve_engine
from .aps import APS
from .protocol import MCPServer, ToolError

from . import __version__  # one source: tools/version.txt
mcp = MCPServer("autodesk-unified", __version__)
_aps: APS | None = None


def aps() -> APS:
    global _aps
    if _aps is None:
        _aps = APS()
    return _aps


def _load_model(model: dict | None, model_path: str | None) -> dict:
    if model is not None:
        return model
    if model_path:
        return json.loads(Path(model_path).read_text(encoding="utf-8"))
    raise ToolError("pass model or model_path")


S = {"type": "string"}
I = {"type": "integer"}
N = {"type": "number"}
B = {"type": "boolean"}
O = {"type": "object"}
YEAR = {"type": "integer", "description": "Product year, e.g. 2026 or 2027. Omit for latest engine."}


# ------------------------------------------------------------------ status
@mcp.tool("aps_status", "Check credentials, Automation nickname, region and dry-run mode.")
def aps_status():
    a = aps()
    out = {"dry_run": a.dry_run, "region": a.region}
    out["nickname"] = a.nickname()
    out["token_ok"] = True
    return out


@mcp.tool("products", "Autodesk products, how each is reachable (cloud/data/local), and limits.")
def products():
    return PRODUCTS


@mcp.tool("engines", "List live Automation engines, or resolve one for product+year.",
          {"product": S, "year": YEAR})
def engines(product: str | None = None, year: int | None = None):
    live = aps().engines()
    if product:
        return {"engine": resolve_engine(product, year, live)}
    return {"engines": live}


# ------------------------------------------------------------------ OSS
@mcp.tool("oss_upload", "Upload a local file to an OSS bucket (created if missing).",
          {"path": S, "bucket": S, "key": S}, ["path", "bucket"])
def oss_upload(path: str, bucket: str, key: str | None = None):
    a = aps(); a.ensure_bucket(bucket)
    oid = a.upload(bucket, key or Path(path).name, Path(path).read_bytes())
    return {"objectId": oid, "urn": APS.urn(oid)}


@mcp.tool("oss_download", "Download an OSS object to a local path.",
          {"bucket": S, "key": S, "dest": S}, ["bucket", "key", "dest"])
def oss_download(bucket: str, key: str, dest: str):
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    Path(dest).write_bytes(aps().download(bucket, key))
    return {"saved": dest}


@mcp.tool("oss_signed_url", "Create a signed URL (read|write|readwrite) for an OSS object.",
          {"bucket": S, "key": S, "access": S, "minutes": I}, ["bucket", "key"])
def oss_signed_url(bucket: str, key: str, access="read", minutes=60):
    return {"url": aps().signed_url(bucket, key, access, minutes)}


# ------------------------------------------------------------------ Model Derivative
@mcp.tool("md_translate", "Start Model Derivative translation (any APS-supported format: DWG, RVT, IFC, NWD...).",
          {"urn": S, "format": S}, ["urn"])
def md_translate(urn: str, format="svf2"):
    return aps().translate(urn, format)


@mcp.tool("md_manifest", "Translation status/manifest for a URN.", {"urn": S}, ["urn"])
def md_manifest(urn: str):
    return aps().manifest(urn)


@mcp.tool("md_properties", "Read element properties of a translated model (SENSE for any product).",
          {"urn": S, "guid": S}, ["urn"])
def md_properties(urn: str, guid: str | None = None):
    return aps().properties(urn, guid)


# ------------------------------------------------------------------ Automation (generic)
@mcp.tool("da_upsert_appbundle", "Create or version an appbundle from a local .zip and alias it 'prod'.",
          {"bundle_id": S, "product": S, "year": YEAR, "zip_path": S, "description": S},
          ["bundle_id", "product", "zip_path"])
def da_upsert_appbundle(bundle_id, product, zip_path, year=None, description=""):
    a = aps()
    eng = resolve_engine(product, year, a.engines())
    return a.upsert_appbundle(bundle_id, eng, Path(zip_path).read_bytes(), description)


@mcp.tool("da_upsert_activity", "Create or version an activity from a full Automation activity spec (JSON).",
          {"spec": O}, ["spec"])
def da_upsert_activity(spec: dict):
    return aps().upsert_activity(spec)


@mcp.tool("da_run", "Submit a workitem (activity qualified id + arguments) and optionally wait for it.",
          {"activity": S, "arguments": O, "wait": B, "timeout": I}, ["activity", "arguments"])
def da_run(activity: str, arguments: dict, wait=True, timeout=900):
    a = aps()
    run = P.Run("da_run")
    wid, job = DA.submit(a, run, activity, arguments)
    if not wait:
        return {"workitem": wid, "record": str(job.path), "run": run.id}
    st = a.wait_workitem(wid, timeout)
    DA.finish(job, st["status"])
    if st["status"] != "success":
        lessons.record(f"da:{activity}", f"{st['status']}: {st.get('reportTail', '')[-1500:]}")
    st["record"] = str(job.path)
    st["run"] = run.id
    return st


@mcp.tool("da_status", "Status (and report tail) of a workitem.", {"id": S}, ["id"])
def da_status(id: str):
    return aps().workitem(id)


@mcp.tool("autocad_run_script",
          "Run an AutoCAD script/AutoLISP headless on a DWG; returns modified DWG. Most AutoCAD tasks need no appbundle.",
          {"dwg_path": S, "script": S, "year": YEAR, "out_path": S}, ["dwg_path", "script", "out_path"])
def autocad_run_script(dwg_path: str, script: str, out_path: str, year=None):
    a = aps(); run = P.Run("autocad_script"); bucket = P._bucket(a)
    eng = resolve_engine("autocad", year, a.engines())
    qid = a.upsert_activity({
        "id": "JxRunScript", "engine": eng,
        "commandLine": ['$(engine.path)\\accoreconsole.exe /i "$(args[inputFile].path)" /s "$(settings[script].path)"'],
        "parameters": {"inputFile": {"verb": "get", "localName": "input.dwg"},
                       "userScript": {"verb": "get", "localName": "user.scr"},
                       "result": {"verb": "put", "localName": "input.dwg"}},
        "settings": {"script": {"value": '(command "_.SCRIPT" "user.scr")\n_.QSAVE\n'}}})
    a.upload(bucket, f"{run.id}/input.dwg", Path(dwg_path).read_bytes())
    a.upload(bucket, f"{run.id}/user.scr", script.encode())
    wid, job = DA.submit(a, run, qid, {
        "inputFile": {"url": a.signed_url(bucket, f"{run.id}/input.dwg")},
        "userScript": {"url": a.signed_url(bucket, f"{run.id}/user.scr")},
        "result": {"verb": "put", "url": a.signed_url(bucket, f"{run.id}/out.dwg", "readwrite")}},
        engine=eng, input_path=dwg_path)
    st = a.wait_workitem(wid)
    DA.finish(job, st["status"])
    if st["status"] != "success":
        lessons.record("autocad:script", f"{st['status']}: {st.get('reportTail', '')[-1500:]}", product="autocad")
        raise ToolError(
            f"the design automation workitem ended {st['status']}: "
            f"{(st.get('reportTail') or '').strip()[-300:] or 'the service returned no report'}")
    Path(out_path).write_bytes(a.download(bucket, f"{run.id}/out.dwg"))
    return {"run": run.id, "saved": out_path}


# ------------------------------------------------------------------ SENSE / PLAN / VERIFY
@mcp.tool("dwg_extract", "SENSE: read every line/polyline/block/text from a DWG via AutoCAD engine (units -> mm).",
          {"dwg_path": S, "year": YEAR, "include_entities": B}, ["dwg_path"])
def dwg_extract(dwg_path: str, year=None, include_entities=False):
    r = P.dwg_extract(aps(), dwg_path, year)
    if not include_entities:
        r.pop("entities")
    return r


@mcp.tool("geometry_to_model",
          "PLAN: convert extracted entities (file or list) into canonical-bim/1 (walls, openings, columns). "
          "wall_height is None unless a caller declares one: a drawing does not carry a storey height, "
          "and the 3,000 mm that used to stand here reached every wall as if it had been read.",
          {"entities_path": S, "entities": {"type": "array"}, "wall_height": N, "save_to": S})
def geometry_to_model(entities_path=None, entities=None, wall_height=None, save_to=None):
    """A model, with no height unless a caller declares one.

    A body needs a height and a plan drawing does not carry one. The 3,000 mm that used to stand
    in this default reached every wall of every model as if it had been read from the file.
    """

    if entities is None and entities_path is not None:
        # A file has one reader: the same one the Core page draws with.
        m = M.model_from_path(entities_path, height=wall_height)
    else:
        ents = entities if entities is not None else json.loads(Path(entities_path).read_text(encoding="utf-8"))
        m = M.recognize(ents, height=wall_height)
    if save_to:
        Path(save_to).write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"model": m, "saved": save_to,
            "summary": {k: len(m[k]) for k in ("walls", "openings", "columns")}}


@mcp.tool("model_verify", "VERIFY: deterministic checks with fix hints (overlaps, hosts, sizes, clashes).",
          {"model": O, "model_path": S, "rules": O})
def model_verify(model=None, model_path=None, rules=None):
    return M.verify(_load_model(model, model_path), rules)


@mcp.tool("model_quantities", "Quantity takeoff from a canonical model.", {"model": O, "model_path": S})
def model_quantities(model=None, model_path=None):
    return M.quantities(_load_model(model, model_path))


@mcp.tool("model_compare", "VERIFY round trip: expected canonical model vs model read back from the product.",
          {"expected": O, "actual": O, "expected_path": S, "actual_path": S})
def model_compare(expected=None, actual=None, expected_path=None, actual_path=None):
    return M.compare(_load_model(expected, expected_path), _load_model(actual, actual_path))


# ------------------------------------------------------------------ ACT
@mcp.tool("model_to_revit",
          "ACT: build a Revit model from canonical JSON in the cloud (needs CanonicalToRevit appbundle). "
          "Returns .rvt path, Revit report and round-trip verification.",
          {"model": O, "model_path": S, "year": YEAR, "template_path": S, "out_dir": S, "force": B})
def model_to_revit(model=None, model_path=None, year=None, template_path=None, out_dir=None, force=False):
    m = _load_model(model, model_path)
    v = M.verify(m)
    if v["errors"] and not force:
        return {"status": "blocked_by_verification", "verify": v}
    return P.model_to_revit(aps(), m, year, template_path, out_dir=out_dir)


@mcp.tool("pipeline_dwg_to_revit",
          "Full loop DWG -> Revit: sense, plan, verify, act, verify round trip. Output is a DRAFT for engineer approval.",
          {"dwg_path": S, "autocad_year": YEAR, "revit_year": YEAR, "wall_height": N,
           "template_path": S, "out_dir": S, "allow_errors": B}, ["dwg_path"])
def pipeline_dwg_to_revit(dwg_path, autocad_year=None, revit_year=None, wall_height=None,
                          template_path=None, out_dir=None, allow_errors=False):
    return P.dwg_to_revit(aps(), dwg_path, autocad_year, revit_year, wall_height, template_path,
                          out_dir, allow_errors)


# ------------------------------------------------------------------ LEARN
@mcp.tool("lessons_record", "Store a lesson (problem + fix). Set verified only after confirming in the real software.",
          {"topic": S, "problem": S, "fix": S, "verified": B, "product": S, "tags": {"type": "array", "items": S}},
          ["topic", "problem"])
def lessons_record(topic, problem, fix="", verified=False, product="", tags=None):
    return lessons.record(topic, problem, fix, verified, product, tags)


@mcp.tool("lessons_query", "Search past lessons before retrying a failed step.",
          {"text": S, "product": S, "verified_only": B, "limit": I})
def lessons_query(text="", product="", verified_only=False, limit=20):
    return {"lessons": lessons.query(text, product, verified_only, limit)}


@mcp.tool("run_journal", "Read the journal of a pipeline run (steps, statuses, files).", {"run": S}, ["run"])
def run_journal(run: str):
    import os
    home = Path(os.environ.get("AUTODESK_MCP_HOME", Path.home() / ".autodesk_mcp"))
    d = home / "runs" / run
    if not d.exists():
        raise ToolError(f"no run {run}")
    j = json.loads((d / "journal.json").read_text(encoding="utf-8")) if (d / "journal.json").exists() else {}
    return {**j, "files": sorted(p.name for p in d.iterdir())}


def main():
    mcp.serve_stdio()


# ------------------------------------------------------------------ offline AutoCAD (DXF)
from . import dxf as _dxf, local as _local  # noqa: E402


@mcp.tool("dxf_extract", "SENSE offline: read a plain AutoCAD DXF (no cloud, no Autodesk install). Units -> mm.",
          {"dxf_path": S, "include_entities": B, "save_to": S}, ["dxf_path"])
def dxf_extract(dxf_path: str, include_entities=False, save_to=None):
    r = _dxf.read_dxf(dxf_path)
    if save_to:
        Path(save_to).write_text(json.dumps(r["entities"], ensure_ascii=False), encoding="utf-8")
    out = {"count": len(r["entities"]), "insunits": r["insunits"], "scale_to_mm": r["scale_to_mm"],
           "layers": sorted({e["layer"] for e in r["entities"]}), "saved": save_to}
    if include_entities:
        out["entities"] = r["entities"]
    return out


@mcp.tool("model_to_dxf", "ACT offline: write a canonical model back to AutoCAD as DXF linework (any AutoCAD opens it).",
          {"model": O, "model_path": S, "dxf_path": S}, ["dxf_path"])
def model_to_dxf(dxf_path: str, model=None, model_path=None):
    m = _load_model(model, model_path)
    if Path(dxf_path).suffix.lower() != ".dxf":
        raise ToolError("dxf_path must end with .dxf")
    res = _dxf.write_dxf(m, dxf_path)
    back = M.recognize(_dxf.read_dxf(dxf_path)["entities"])        # verify after write
    cmp = M.compare(m, back)
    return {**res, "bytes": Path(dxf_path).stat().st_size, "ok": cmp["match"], "readback": cmp}


@mcp.tool("pipeline_dxf_roundtrip",
          "Offline full loop: DXF -> model -> verify -> DXF -> re-read -> compare. Proves the PLAN/VERIFY layers locally.",
          {"dxf_path": S, "out_dxf": S, "wall_height": N}, ["dxf_path", "out_dxf"])
def pipeline_dxf_roundtrip(dxf_path: str, out_dxf: str, wall_height=None):
    m = M.model_from_path(dxf_path, height=wall_height)
    v = M.verify(m)
    _dxf.write_dxf(m, out_dxf)
    m2 = M.model_from_path(out_dxf, height=wall_height)
    return {"summary": {k: len(m[k]) for k in ("walls", "openings", "columns")}, "verify": v,
            "quantities": M.quantities(m), "roundtrip": M.compare(m, m2), "out_dxf": out_dxf}


# ------------------------------------------------------------------ live desktop (AutoCAD / Civil 3D)
@mcp.tool("local_status", "Is a live AutoCAD/Civil 3D with AgbimBridge running? Returns product, version, open drawing.")
def local_status():
    return _local.call("/status")


@mcp.tool("local_extract", "SENSE live: read geometry of the drawing open in AutoCAD/Civil 3D (units -> mm).",
          {"include_entities": B})
def local_extract(include_entities=False):
    from ....units import declared_or_refused
    d = _local.call("/extract")
    declaration = declared_or_refused(d.get("insunits"))
    if not declaration["declared"]:
        # No unit on the wire. The old line read that as 4 - millimetres - and every length came
        # back as a measurement nobody had declared.
        return {"count": len(d["entities"]), "scale_to_mm": None,
                "refused": "no_declared_unit", "reason": declaration["reason"]}
    s = declaration["mm_per_unit"]
    for e in d["entities"]:
        e["pts"] = [[p[0] * s, p[1] * s] for p in e["pts"]]
    out = {"count": len(d["entities"]), "scale_to_mm": s}
    if include_entities:
        out["entities"] = d["entities"]
    return out


@mcp.tool("local_draw_model", "ACT live: draw a canonical model (walls, columns) into the open drawing. "
          "Returns entities confirmed in the database after commit (verified_in_db), not just attempted.",
          {"model": O, "model_path": S})
def local_draw_model(model=None, model_path=None):
    return _local.call("/draw", {"model": _load_model(model, model_path)})


@mcp.tool("local_command", "QUEUE a command line in live AutoCAD (fire-and-forget: returns executed=false). "
          "Confirm the effect with local_extract before claiming success.",
          {"command": S}, ["command"])
def local_command(command: str):
    return _local.call("/command", {"command": command})


@mcp.tool("local_open", "Open an existing .dwg/.dxf READ-ONLY in live AutoCAD/Civil 3D.", {"path": S}, ["path"])
def local_open(path: str):
    if Path(path).suffix.lower() not in (".dwg", ".dxf"):
        raise ToolError(
            f"this opens .dwg and .dxf only; {Path(path).suffix or 'the path has no extension'} was given")
    return _local.call("/open", {"path": path})


@mcp.tool("local_saveas",
          "Save a COPY of the live drawing as <name>.dwg inside the bridge output root (AGBIM_BRIDGE_ROOT). "
          "The open drawing stays linked to its original file. Returns verified facts (bytes, re-read entity count).",
          {"name": S, "overwrite": B}, ["name"])
def local_saveas(name: str, overwrite=False):
    r = _local.call("/saveas", {"name": _local.check_output_name(name), "overwrite": overwrite})
    if not r.get("ok"):
        raise ToolError(f"save not verified: {r}")
    return r


@mcp.tool("civil_alignments", "Civil 3D only: alignments with length, stations and sampled XY.")
def civil_alignments():
    return _local.call("/civil/alignments")


@mcp.tool("civil_surfaces", "Civil 3D only: surfaces with elevation range and point count.")
def civil_surfaces():
    return _local.call("/civil/surfaces")


# ------------------------------------------------------------------ CSI MasterFormat (read-only, offline)
from . import csi as _csi  # noqa: E402


def _csi_data():
    return _csi.load_tree(), _csi.load_map()


@mcp.tool("csi_tree", "CSI MasterFormat tree from the local data file: divisions 00-49 with status/confidence and how many "
          "sections are loaded. depth>=2 includes loaded sections. Always states whether sections are loaded.",
          {"division": S, "depth": I})
def csi_tree(division=None, depth=1):
    tree, _ = _csi_data()
    try:
        return _csi.tree_view(tree, division, depth)
    except KeyError as e:
        raise ToolError(str(e))


@mcp.tool("csi_lookup", "Look up one MasterFormat number (e.g. '03 30 00') and the tools that serve its division. "
          "found=false means 'not loaded', never 'does not exist'.", {"number": S}, ["number"])
def csi_lookup(number: str):
    tree, tmap = _csi_data()
    return _csi.lookup(tree, tmap, number)


@mcp.tool("csi_map", "Division-to-tool map: for each non-reserved division the tools that serve it (partial/direct) "
          "or an explicit 'none' with the reason.", {"division": S})
def csi_map(division=None):
    tree, tmap = _csi_data()
    try:
        return _csi.tool_map(tree, tmap, division)
    except KeyError as e:
        raise ToolError(str(e))


@mcp.tool("csi_gaps", "Ranked list of CSI divisions with no tool (and those with only partial coverage). "
          "Says plainly when section-level sizes are unknown.")
def csi_gaps():
    tree, tmap = _csi_data()
    return _csi.gaps(tree, tmap)


@mcp.tool("csi_verify", "Completeness check of the CSI data: recounts everything and returns status "
          "'incomplete' with reasons, or 'complete_relative_to_source'. Run before trusting the tree.")
def csi_verify():
    tree, tmap = _csi_data()
    return _csi.verify(tree, tmap, set(mcp.tools))


GROUPS = {
    "csi": ["csi_tree", "csi_lookup", "csi_map", "csi_gaps", "csi_verify"],
    "status":["aps_status", "products", "engines", "local_status"],
    "data": ["oss_upload", "oss_download", "oss_signed_url", "md_translate", "md_manifest", "md_properties"],
    "automation": ["da_upsert_appbundle", "da_upsert_activity", "da_run", "da_status", "autocad_run_script"],
    "sense": ["dwg_extract", "dxf_extract", "local_extract", "civil_alignments", "civil_surfaces"],
    "plan": ["geometry_to_model"],
    "verify": ["model_verify", "model_quantities", "model_compare"],
    "act": ["model_to_revit", "model_to_dxf", "local_draw_model", "local_command", "local_open", "local_saveas"],
    "pipeline": ["pipeline_dwg_to_revit", "pipeline_dxf_roundtrip"],
    "learn": ["lessons_record", "lessons_query", "run_journal"],
}
# Every tool that writes a file or changes a drawing is audited (success AND failure).
mcp.audit_tools = {"oss_upload", "oss_download", "da_upsert_appbundle", "da_upsert_activity", "da_run",
                   "autocad_run_script", "model_to_revit", "model_to_dxf", "geometry_to_model",
                   "pipeline_dwg_to_revit", "pipeline_dxf_roundtrip", "dxf_extract", "local_draw_model",
                   "local_command", "local_open", "local_saveas", "lessons_record"}
for _g, _names in GROUPS.items():
    for _n in _names:
        mcp.tools[_n].group = _g
