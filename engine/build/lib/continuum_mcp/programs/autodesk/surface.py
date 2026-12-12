"""The Autodesk program's tool surface: one typed function per tool.

GENERATED - do not edit by hand. `python -m continuum_mcp.programs.autodesk.build_surface`
rewrites this file from the program's own tool table, and `tests/test_autodesk_program.py`
fails when the two disagree, so the surface cannot drift from the tools it offers.

Each function's signature is the tool's own arguments, because the MCP SDK derives the schema
a client reads from it. A single `payload: dict` wrapper would have shown all forty tools as
"one object" and thrown away the schemas the program already carries.

`ticket` and `answers` are the application's gate, not the tool's: a tool that writes returns
{status: needs_answers, ticket, questions} on its first call and acts only when called again
with the ticket and the answers. Nothing is written before that.
"""
from __future__ import annotations

from typing import Any

from .gate import dispatch


def tool_aps_status(ticket: str = "", answers: dict | None = None) -> dict:
    """Check credentials, Automation nickname, region and dry-run mode.

    read tool.
    """
    return dispatch('aps_status', {}, ticket=ticket, answers=answers)


def tool_products(ticket: str = "", answers: dict | None = None) -> dict:
    """List Autodesk products, how each is reachable (cloud/data/local) and limits.

    read tool.
    """
    return dispatch('products', {}, ticket=ticket, answers=answers)


def tool_engines(product: str = None, year: int = None, ticket: str = "", answers: dict | None = None) -> dict:
    """List live Automation engines, or resolve one for product+year.

    read tool.
    """
    return dispatch('engines', {'product': product, 'year': year}, ticket=ticket, answers=answers)


def tool_oss_upload(path: str = None, bucket: str = None, key: str = None, ticket: str = "",
                    answers: dict | None = None) -> dict:
    """Upload a local file to an OSS bucket (created if missing).

    mutate tool.
    """
    return dispatch('oss_upload', {'path': path, 'bucket': bucket, 'key': key}, ticket=ticket, answers=answers)


def tool_oss_download(bucket: str = None, key: str = None, dest: str = None, ticket: str = "",
                      answers: dict | None = None) -> dict:
    """Download an OSS object to a local path.

    mutate tool.
    """
    return dispatch('oss_download', {'bucket': bucket, 'key': key, 'dest': dest}, ticket=ticket, answers=answers)


def tool_oss_signed_url(bucket: str = None, key: str = None, access: str = None, minutes: int = None,
                        ticket: str = "", answers: dict | None = None) -> dict:
    """Create a signed URL (read|write|readwrite) for an OSS object.

    read tool.
    """
    return dispatch('oss_signed_url', {'bucket': bucket, 'key': key, 'access': access, 'minutes': minutes}, ticket=ticket, answers=answers)


def tool_md_translate(urn: str = None, format: str = None, ticket: str = "", answers: dict | None = None) -> dict:
    """Start Model Derivative translation (any APS-supported format: DWG, RVT, IFC, NWD...).

    mutate tool.
    """
    return dispatch('md_translate', {'urn': urn, 'format': format}, ticket=ticket, answers=answers)


def tool_md_manifest(urn: str = None, ticket: str = "", answers: dict | None = None) -> dict:
    """Translation status/manifest for a URN.

    read tool.
    """
    return dispatch('md_manifest', {'urn': urn}, ticket=ticket, answers=answers)


def tool_md_properties(urn: str = None, guid: str = None, ticket: str = "", answers: dict | None = None) -> dict:
    """Read element properties of a translated model (SENSE for any product).

    read tool.
    """
    return dispatch('md_properties', {'urn': urn, 'guid': guid}, ticket=ticket, answers=answers)


def tool_da_upsert_appbundle(bundle_id: str = None, product: str = None, year: int = None,
                             zip_path: str = None, description: str = None, ticket: str = "",
                             answers: dict | None = None) -> dict:
    """Create or version an appbundle from a local .zip and alias it 'prod'.

    mutate tool.
    """
    return dispatch('da_upsert_appbundle', {'bundle_id': bundle_id, 'product': product, 'year': year, 'zip_path': zip_path, 'description': description}, ticket=ticket, answers=answers)


def tool_da_upsert_activity(spec: dict = None, ticket: str = "", answers: dict | None = None) -> dict:
    """Create or version an activity from a full Automation activity spec (JSON).

    mutate tool.
    """
    return dispatch('da_upsert_activity', {'spec': spec}, ticket=ticket, answers=answers)


def tool_da_run(activity: str = None, arguments: dict = None, wait: bool = None, timeout: int = None,
                ticket: str = "", answers: dict | None = None) -> dict:
    """Submit a workitem (activity qualified id + arguments) and optionally wait for it.

    mutate tool.
    """
    return dispatch('da_run', {'activity': activity, 'arguments': arguments, 'wait': wait, 'timeout': timeout}, ticket=ticket, answers=answers)


def tool_da_status(id: str = None, ticket: str = "", answers: dict | None = None) -> dict:
    """Status (and report tail) of a workitem.

    read tool.
    """
    return dispatch('da_status', {'id': id}, ticket=ticket, answers=answers)


def tool_autocad_run_script(dwg_path: str = None, script: str = None, year: int = None,
                            out_path: str = None, ticket: str = "", answers: dict | None = None) -> dict:
    """Run an AutoCAD script/AutoLISP headless on a DWG; returns modified DWG. Most AutoCAD tasks need no appbundle.

    mutate tool.
    """
    return dispatch('autocad_run_script', {'dwg_path': dwg_path, 'script': script, 'year': year, 'out_path': out_path}, ticket=ticket, answers=answers)


def tool_dwg_extract(dwg_path: str = None, year: int = None, include_entities: bool = None,
                     ticket: str = "", answers: dict | None = None) -> dict:
    """SENSE: read every line/polyline/block/text from a DWG via AutoCAD engine (units -> mm).

    read tool.
    """
    return dispatch('dwg_extract', {'dwg_path': dwg_path, 'year': year, 'include_entities': include_entities}, ticket=ticket, answers=answers)


def tool_geometry_to_model(entities_path: str = None, entities: list = None, wall_height: float = None,
                           save_to: str = None, ticket: str = "", answers: dict | None = None) -> dict:
    """PLAN: convert extracted entities (file or list) into canonical-bim/1 (walls, openings, columns).

    mutate tool.
    """
    return dispatch('geometry_to_model', {'entities_path': entities_path, 'entities': entities, 'wall_height': wall_height, 'save_to': save_to}, ticket=ticket, answers=answers)


def tool_model_verify(model: dict = None, model_path: str = None, rules: dict = None, ticket: str = "",
                      answers: dict | None = None) -> dict:
    """VERIFY: deterministic checks with fix hints (overlaps, hosts, sizes, clashes).

    read tool.
    """
    return dispatch('model_verify', {'model': model, 'model_path': model_path, 'rules': rules}, ticket=ticket, answers=answers)


def tool_model_quantities(model: dict = None, model_path: str = None, ticket: str = "",
                          answers: dict | None = None) -> dict:
    """Quantity takeoff from a canonical model.

    read tool.
    """
    return dispatch('model_quantities', {'model': model, 'model_path': model_path}, ticket=ticket, answers=answers)


def tool_model_compare(expected: dict = None, actual: dict = None, expected_path: str = None,
                       actual_path: str = None, ticket: str = "", answers: dict | None = None) -> dict:
    """VERIFY round trip: expected canonical model vs model read back from the product.

    read tool.
    """
    return dispatch('model_compare', {'expected': expected, 'actual': actual, 'expected_path': expected_path, 'actual_path': actual_path}, ticket=ticket, answers=answers)


def tool_model_to_revit(model: dict = None, model_path: str = None, year: int = None,
                        template_path: str = None, out_dir: str = None, force: bool = None,
                        ticket: str = "", answers: dict | None = None) -> dict:
    """ACT: build a Revit model from canonical JSON in the cloud (needs CanonicalToRevit appbundle). Returns .rvt path, Revit report and round-trip verification.

    mutate tool.
    """
    return dispatch('model_to_revit', {'model': model, 'model_path': model_path, 'year': year, 'template_path': template_path, 'out_dir': out_dir, 'force': force}, ticket=ticket, answers=answers)


def tool_pipeline_dwg_to_revit(dwg_path: str = None, autocad_year: int = None, revit_year: int = None,
                               wall_height: float = None, template_path: str = None, out_dir: str = None,
                               allow_errors: bool = None, ticket: str = "", answers: dict | None = None) -> dict:
    """Full loop DWG -> Revit: sense, plan, verify, act, verify round trip. Output is a DRAFT for engineer approval.

    mutate tool.
    """
    return dispatch('pipeline_dwg_to_revit', {'dwg_path': dwg_path, 'autocad_year': autocad_year, 'revit_year': revit_year, 'wall_height': wall_height, 'template_path': template_path, 'out_dir': out_dir, 'allow_errors': allow_errors}, ticket=ticket, answers=answers)


def tool_lessons_record(topic: str = None, problem: str = None, fix: str = None, verified: bool = None,
                        product: str = None, tags: list = None, ticket: str = "",
                        answers: dict | None = None) -> dict:
    """Store a lesson (problem + fix). Set verified only after confirming in the real software.

    mutate tool.
    """
    return dispatch('lessons_record', {'topic': topic, 'problem': problem, 'fix': fix, 'verified': verified, 'product': product, 'tags': tags}, ticket=ticket, answers=answers)


def tool_lessons_query(text: str = None, product: str = None, verified_only: bool = None,
                       limit: int = None, ticket: str = "", answers: dict | None = None) -> dict:
    """Search past lessons before retrying a failed step.

    read tool.
    """
    return dispatch('lessons_query', {'text': text, 'product': product, 'verified_only': verified_only, 'limit': limit}, ticket=ticket, answers=answers)


def tool_run_journal(run: str = None, ticket: str = "", answers: dict | None = None) -> dict:
    """Read the journal of a pipeline run (steps, statuses, files).

    read tool.
    """
    return dispatch('run_journal', {'run': run}, ticket=ticket, answers=answers)


def tool_dxf_extract(dxf_path: str = None, include_entities: bool = None, save_to: str = None,
                     ticket: str = "", answers: dict | None = None) -> dict:
    """SENSE offline: read a plain AutoCAD DXF (no cloud, no Autodesk install). Units -> mm.

    mutate tool.
    """
    return dispatch('dxf_extract', {'dxf_path': dxf_path, 'include_entities': include_entities, 'save_to': save_to}, ticket=ticket, answers=answers)


def tool_model_to_dxf(model: dict = None, model_path: str = None, dxf_path: str = None, ticket: str = "",
                      answers: dict | None = None) -> dict:
    """ACT offline: write a canonical model back to AutoCAD as DXF linework (any AutoCAD opens it).

    mutate tool.
    """
    return dispatch('model_to_dxf', {'model': model, 'model_path': model_path, 'dxf_path': dxf_path}, ticket=ticket, answers=answers)


def tool_pipeline_dxf_roundtrip(dxf_path: str = None, out_dxf: str = None, wall_height: float = None,
                                ticket: str = "", answers: dict | None = None) -> dict:
    """Offline full loop: DXF -> model -> verify -> DXF -> re-read -> compare. Proves the PLAN/VERIFY layers locally.

    mutate tool.
    """
    return dispatch('pipeline_dxf_roundtrip', {'dxf_path': dxf_path, 'out_dxf': out_dxf, 'wall_height': wall_height}, ticket=ticket, answers=answers)


def tool_local_status(ticket: str = "", answers: dict | None = None) -> dict:
    """Is a live AutoCAD/Civil 3D with AgbimBridge running? Returns product, version, open drawing.

    read tool.
    """
    return dispatch('local_status', {}, ticket=ticket, answers=answers)


def tool_local_extract(include_entities: bool = None, ticket: str = "", answers: dict | None = None) -> dict:
    """SENSE live: read geometry of the drawing open in AutoCAD/Civil 3D (units -> mm).

    read tool.
    """
    return dispatch('local_extract', {'include_entities': include_entities}, ticket=ticket, answers=answers)


def tool_local_draw_model(model: dict = None, model_path: str = None, ticket: str = "",
                          answers: dict | None = None) -> dict:
    """ACT live: draw a canonical model (walls, columns) into the open drawing. Returns entities confirmed in the database after commit (verified_in_db), not just attempted.

    mutate tool.
    """
    return dispatch('local_draw_model', {'model': model, 'model_path': model_path}, ticket=ticket, answers=answers)


def tool_local_command(command: str = None, ticket: str = "", answers: dict | None = None) -> dict:
    """QUEUE a command line in live AutoCAD (fire-and-forget: returns executed=false). Confirm the effect with local_extract before claiming success.

    mutate tool.
    """
    return dispatch('local_command', {'command': command}, ticket=ticket, answers=answers)


def tool_local_open(path: str = None, ticket: str = "", answers: dict | None = None) -> dict:
    """Open an existing .dwg/.dxf READ-ONLY in live AutoCAD/Civil 3D.

    mutate tool.
    """
    return dispatch('local_open', {'path': path}, ticket=ticket, answers=answers)


def tool_local_saveas(name: str = None, overwrite: bool = None, ticket: str = "",
                      answers: dict | None = None) -> dict:
    """Save a COPY of the live drawing as <name>.dwg inside the bridge output root (AGBIM_BRIDGE_ROOT). The open drawing stays linked to its original file. Returns verified facts (bytes, re-read entity count).

    mutate tool.
    """
    return dispatch('local_saveas', {'name': name, 'overwrite': overwrite}, ticket=ticket, answers=answers)


def tool_civil_alignments(ticket: str = "", answers: dict | None = None) -> dict:
    """Civil 3D only: alignments with length, stations and sampled XY.

    read tool.
    """
    return dispatch('civil_alignments', {}, ticket=ticket, answers=answers)


def tool_civil_surfaces(ticket: str = "", answers: dict | None = None) -> dict:
    """Civil 3D only: surfaces with elevation range and point count.

    read tool.
    """
    return dispatch('civil_surfaces', {}, ticket=ticket, answers=answers)


def tool_csi_tree(division: str = None, depth: int = None, ticket: str = "", answers: dict | None = None) -> dict:
    """CSI MasterFormat tree from the local data file: divisions 00-49 with status/confidence and how many sections are loaded. depth>=2 includes loaded sections. Always states whether sections are loaded.

    read tool.
    """
    return dispatch('csi_tree', {'division': division, 'depth': depth}, ticket=ticket, answers=answers)


def tool_csi_lookup(number: str = None, ticket: str = "", answers: dict | None = None) -> dict:
    """Look up one MasterFormat number (e.g. '03 30 00') and the tools that serve its division. found=false means 'not loaded', never 'does not exist'.

    read tool.
    """
    return dispatch('csi_lookup', {'number': number}, ticket=ticket, answers=answers)


def tool_csi_map(division: str = None, ticket: str = "", answers: dict | None = None) -> dict:
    """Division-to-tool map: for each non-reserved division the tools that serve it (partial/direct) or an explicit 'none' with the reason.

    read tool.
    """
    return dispatch('csi_map', {'division': division}, ticket=ticket, answers=answers)


def tool_csi_gaps(ticket: str = "", answers: dict | None = None) -> dict:
    """Ranked list of CSI divisions with no tool (and those with only partial coverage). Says plainly when section-level sizes are unknown.

    read tool.
    """
    return dispatch('csi_gaps', {}, ticket=ticket, answers=answers)


def tool_csi_verify(ticket: str = "", answers: dict | None = None) -> dict:
    """Completeness check of the CSI data: recounts everything and returns status 'incomplete' with reasons, or 'complete_relative_to_source'. Run before trusting the tree.

    read tool.
    """
    return dispatch('csi_verify', {}, ticket=ticket, answers=answers)
