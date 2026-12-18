# Tool inventory - generated from the running registry

Source: `continuum_mcp.server.tool_registry()` at commit 8560b0c with the section-3 fixes.
100 tools are offered; the registry is the authority, so this file is a reading, not a list.

| tool | arguments | required | offered to clients | description (first line) |
|---|---|---|---|---|
| `agent_execute_plan` | answers, calls, ticket | calls | yes | Input: ordered tool-call objects; output: plan results and execution audit; limit: allowlisted tools and configured maximum steps. |
| `agent_run` | answers, task, ticket | task | yes | Input: task text; output: agent answer and tool-call audit; limit: configured local Ollama endpoint and bounded tool steps/time. |
| `apps_call` | answers, app, arguments, ticket, tool | app, tool | yes | Call an allowed tool of a configured program. |
| `apps_list` | - | - | yes | Other programs' MCP servers configured by the person. |
| `apps_tools` | app, query | app | yes | Search the tools of one configured program and see which are allowed. |
| `aps_auth_status` | - | - | yes | Input: none; output: cached APS authentication metadata without credentials; limit: never requests or returns an access token. |
| `aps_status` | answers, ticket | - | yes | Check credentials, Automation nickname, region and dry-run mode. |
| `arena_run` | answers, batched, blinded, messages, models, purpose, ticket | messages, models | yes | Inputs: 1 to 10 models (eight is a full arena), messages, purpose, blinded and batched flags; output: every raw output with start/finish/latency, every review w |
| `autocad_run_script` | answers, dwg_path, out_path, script, ticket, year | - | yes | Run an AutoCAD script/AutoLISP headless on a DWG; returns modified DWG. Most AutoCAD tasks need no appbundle. |
| `chain_run` | answers, messages, models, purpose, ticket | messages, models | yes | Inputs: ordered models, messages, purpose; output: each step's output, every later model building on the previous one, and which models are cooling down; limit: |
| `civil_alignments` | answers, ticket | - | yes | Civil 3D only: alignments with length, stations and sampled XY. |
| `civil_surfaces` | answers, ticket | - | yes | Civil 3D only: surfaces with elevation range and point count. |
| `clarify_check` | facts, operation | facts, operation | yes | Inputs: operation name and known facts; output: the questions still missing; limit: execution is refused while any question is open. |
| `csi_gaps` | answers, ticket | - | yes | Ranked list of CSI divisions with no tool (and those with only partial coverage). Says plainly when section-level sizes are unknown. |
| `csi_lookup` | answers, number, ticket | - | yes | Look up one MasterFormat number (e.g. '03 30 00') and the tools that serve its division. found=false means 'not loaded', never 'does not exist'. |
| `csi_map` | answers, division, ticket | - | yes | Division-to-tool map: for each non-reserved division the tools that serve it (partial/direct) or an explicit 'none' with the reason. |
| `csi_tree` | answers, depth, division, ticket | - | yes | CSI MasterFormat tree from the local data file: divisions 00-49 with status/confidence and how many sections are loaded. depth>=2 includes loaded sections. Alwa |
| `csi_verify` | answers, ticket | - | yes | Completeness check of the CSI data: recounts everything and returns status 'incomplete' with reasons, or 'complete_relative_to_source'. Run before trusting the  |
| `da_run` | activity, answers, arguments, ticket, timeout, wait | - | yes | Submit a workitem (activity qualified id + arguments) and optionally wait for it. |
| `da_status` | answers, id, ticket | - | yes | Status (and report tail) of a workitem. |
| `da_upsert_activity` | answers, spec, ticket | - | yes | Create or version an activity from a full Automation activity spec (JSON). |
| `da_upsert_appbundle` | answers, bundle_id, description, product, ticket, year, zip_path | - | yes | Create or version an appbundle from a local .zip and alias it 'prod'. |
| `discover` | include_categories, limit, query | - | yes | Find tools by case-insensitive substring in name, title, or description. Returns names, titles and one-line descriptions only, never input schemas, so a client  |
| `drawing.export` | answers, arguments, ticket | - | yes | Check a drawing and the exporter configuration, then refuse with EXPORT_NEEDS_AUTOCAD: the exporter is an AutoCAD add-in and cannot run inside this server. Writ |
| `dwg.inspect` | answers, arguments, ticket | - | yes | Read a DWG through Revit and report every layer with its curve count, curve classes and the element type the mapping table gives it. This is a write: it queues  |
| `dwg_extract` | answers, dwg_path, include_entities, ticket, year | - | yes | SENSE: read every line/polyline/block/text from a DWG via AutoCAD engine (units -> mm). |
| `dxf_extract` | answers, dxf_path, include_entities, save_to, ticket | - | yes | SENSE offline: read a plain AutoCAD DXF (no cloud, no Autodesk install). Units -> mm. |
| `engines` | answers, product, ticket, year | - | yes | List live Automation engines, or resolve one for product+year. |
| `entities.list` | answers, arguments, ticket | - | yes | One page of element records for a run, selected by source handle range. Each record carries the rule id only; resolve it against the mapping table you already h |
| `geometry_to_model` | answers, entities, entities_path, save_to, ticket, wall_height | - | yes | PLAN: convert extracted entities (file or list) into canonical-bim/1 (walls, openings, columns). |
| `knowledge.coverage` | answers, arguments, ticket | - | yes | How much the unit knew on a run, measured in entities: coverage, the resolution mix, questions per hundred entities, and the state of the vocabulary behind it. |
| `knowledge.list` | answers, arguments, ticket | - | yes | The vocabulary: layer conventions, terms in Arabic and English, entity classes, block names, failure signatures and corrections, each with its status and eviden |
| `knowledge.promote` | answers, arguments, ticket | - | yes | Move an entry into the approved table. Requires a passing test and the name of the person who reviewed it. Writes the entry into knowledge.json and removes it f |
| `knowledge.propose` | answers, arguments, ticket | - | yes | Propose a candidate entry with its evidence. The candidate is written to knowledge.proposals.json and the approved vocabulary in knowledge.json is not touched u |
| `knowledge.test` | answers, arguments, ticket | - | yes | Run an entry's test against the recorded runs. A test on zero drawings does not pass, and a disagreement with a recorded answer fails it. Writes the result into |
| `knowledge_hub_search` | limit, question | question | yes | Input: a question; output: hub passages with the file each came from; limit: reads the public hub link only, never a Google credential. |
| `knowledge_ingest` | path | path | yes | Input: workspace-relative file path; output: source ID and indexed chunk count; limit: workspace scope, 25 MB documents and 15 MB images. |
| `knowledge_search` | query, top_k | query | yes | Inputs: query and top-k; output: ranked local text chunks with source metadata; limit: top-k is clamped by the vector-store adapter. |
| `knowledge_search_by_image` | path, top_k | path | yes | Inputs: workspace-relative image path and top-k; output: ranked similar image matches; limit: workspace scope and 15 MB image maximum. |
| `knowledge_search_images` | query, top_k | query | yes | Inputs: text query and top-k; output: ranked indexed image matches; limit: requires configured CLIP support. |
| `lessons_query` | answers, limit, product, text, ticket, verified_only | - | yes | Search past lessons before retrying a failed step. |
| `lessons_record` | answers, fix, problem, product, tags, ticket, topic, verified | - | yes | Store a lesson (problem + fix). Set verified only after confirming in the real software. |
| `local_command` | answers, command, ticket | - | yes | QUEUE a command line in live AutoCAD (fire-and-forget: returns executed=false). Confirm the effect with local_extract before claiming success. |
| `local_draw_model` | answers, model, model_path, ticket | - | yes | ACT live: draw a canonical model (walls, columns) into the open drawing. Returns entities confirmed in the database after commit (verified_in_db), not just atte |
| `local_extract` | answers, include_entities, ticket | - | yes | SENSE live: read geometry of the drawing open in AutoCAD/Civil 3D (units -> mm). |
| `local_open` | answers, path, ticket | - | yes | Open an existing .dwg/.dxf READ-ONLY in live AutoCAD/Civil 3D. |
| `local_saveas` | answers, name, overwrite, ticket | - | yes | Save a COPY of the live drawing as <name>.dwg inside the bridge output root (AGBIM_BRIDGE_ROOT). The open drawing stays linked to its original file. Returns ver |
| `local_status` | answers, ticket | - | yes | Is a live AutoCAD/Civil 3D with AgbimBridge running? Returns product, version, open drawing. |
| `map.list` | answers, arguments, ticket | - | yes | Read the layer to element-type mapping table and its version. |
| `map.set` | answers, arguments, ticket | - | yes | Map one layer to wall, floor, column or grid, or refuse it with a written reason. Writes the mapping table to <base>/layers.txt and returns the table and its ne |
| `md_manifest` | answers, ticket, urn | - | yes | Translation status/manifest for a URN. |
| `md_properties` | answers, guid, ticket, urn | - | yes | Read element properties of a translated model (SENSE for any product). |
| `md_translate` | answers, format, ticket, urn | - | yes | Start Model Derivative translation (any APS-supported format: DWG, RVT, IFC, NWD...). |
| `model.build` | answers, arguments, ticket | - | yes | Import the DWG, create native Revit elements from its curves by the mapping table, place one rebar bar on the floor it created, save the model and return the co |
| `model_call` | answers, base_url, keyless, messages, model, provider, purpose, ticket | base_url, messages, model, provider | yes | Inputs: provider, OpenAI-compatible base URL, model, messages, keyless flag; output: reply text plus latency and token usage; limit: the key is read from the lo |
| `model_compare` | actual, actual_path, answers, expected, expected_path, ticket | - | yes | VERIFY round trip: expected canonical model vs model read back from the product. |
| `model_quantities` | answers, model, model_path, ticket | - | yes | Quantity takeoff from a canonical model. |
| `model_to_dxf` | answers, dxf_path, model, model_path, ticket | - | yes | ACT offline: write a canonical model back to AutoCAD as DXF linework (any AutoCAD opens it). |
| `model_to_revit` | answers, force, model, model_path, out_dir, template_path, ticket, year | - | yes | ACT: build a Revit model from canonical JSON in the cloud (needs CanonicalToRevit appbundle). Returns .rvt path, Revit report and round-trip verification. |
| `model_verify` | answers, model, model_path, rules, ticket | - | yes | VERIFY: deterministic checks with fix hints (overlaps, hosts, sizes, clashes). |
| `models_refresh` | answers, api_base, documented, provider, ticket | provider | yes | Inputs: provider id, optional base URL, documented model ids; output: the ids the provider's own /models returned with a timestamp and a diff; limit: a model co |
| `oss_download` | answers, bucket, dest, key, ticket | - | yes | Download an OSS object to a local path. |
| `oss_signed_url` | access, answers, bucket, key, minutes, ticket | - | yes | Create a signed URL (read\|write\|readwrite) for an OSS object. |
| `oss_upload` | answers, bucket, key, path, ticket | - | yes | Upload a local file to an OSS bucket (created if missing). |
| `panel_discuss` | answers, messages, models, purpose, rounds, ticket | messages, models | yes | Inputs: same as panel_run plus rounds; output: each round's answers, every model seeing the others' work; limit: same permission gate, nothing executes. |
| `panel_run` | answers, messages, models, purpose, ticket | messages, models | yes | Inputs: models (name, provider, base_url, model), messages, purpose; output: one run file with every model's output, start/finish time and latency on identical  |
| `permission_status` | - | - | yes | Input: none; output: granted scopes with time and issuer; limit: absence means denied. |
| `ping` | message | - | yes | Input: optional message string; output: a pong string; limit: message is bounded by the MCP transport. |
| `pipeline_dwg_to_revit` | allow_errors, answers, autocad_year, dwg_path, out_dir, revit_year, template_path, ticket, wall_height | - | yes | Full loop DWG -> Revit: sense, plan, verify, act, verify round trip. Output is a DRAFT for engineer approval. |
| `pipeline_dxf_roundtrip` | answers, dxf_path, out_dxf, ticket, wall_height | - | yes | Offline full loop: DXF -> model -> verify -> DXF -> re-read -> compare. Proves the PLAN/VERIFY layers locally. |
| `plan.renew` | answers, arguments, ticket | - | yes | Re-confirm a checked plan without rebuilding it: same steps, same digest, a new expiry, provided the target still holds the bytes the plan names and the path po |
| `products` | answers, ticket | - | yes | List Autodesk products, how each is reachable (cloud/data/local) and limits. |
| `provider_key_status` | - | - | yes | Input: none; output: protection mode and provider names only; limit: never returns key material. |
| `questions.answer` | answers, arguments, ticket | - | yes | Answer one pending question. Returns one of three outcomes: a new mapping (recorded in the project map with the answer as evidence), a small correction (recorde |
| `questions.catalog` | answers, arguments, ticket | - | yes | The fixed question catalogue and its version, with the validation result. Every question is checked to change what happens, so asking is never theatre. |
| `questions.pending` | answers, arguments, ticket | - | yes | Questions waiting on a run, why the run paused if it did, and how many questions a run may ask before it pauses. |
| `rebar.generate` | answers, arguments, ticket | - | yes | Place rebar on an existing host from a description. Specified, not built: it answers with REBAR_MODE_NOT_IMPLEMENTED rather than a guess. |
| `run.log` | answers, arguments, ticket | - | yes | The tail of a run's log, one JSON line per action. |
| `run.manifest` | answers, arguments, ticket | - | yes | Read a run's manifest. Summary by default: the route, the counts, the coverage line and the validator's verdict. Pass detail to get the whole record. |
| `run.resume` | answers, arguments, ticket | - | yes | Queue the rest of a paused run once its questions are answered. Writes <base>/job.txt and appends this attempt to runs/<run_id>/run.log. |
| `run.status` | answers, arguments, ticket | - | yes | State of one run: queued, running, complete, refused or failed, with the coverage line, the counts and every refusal. |
| `run_approve` | answers, run_id, ticket | run_id | yes | Input: run id awaiting approval; output: the executed record; limit: refuses without the automation.execute grant and logs the refusal. |
| `run_get` | run_id | run_id | yes | Input: run id; output: status, per-model name, start and finish times, output and artifact path; limit: reads the run file only. |
| `run_journal` | answers, run, ticket | - | yes | Read the journal of a pipeline run (steps, statuses, files). |
| `run_log_read` | limit | - | yes | Input: number of rows; output: chronological run-log rows with secrets redacted; limit: rows are redacted before they were written. |
| `run_recall` | query, top_k | query | yes | Inputs: a question and a result count; output: earlier runs whose outputs match, with their run:// uri; limit: reads the local history index only. |
| `solid_extrude` | holes, points, z0, z1 | points | yes | Turn a plan polygon into a closed solid with the geometry kernel, its openings cut out by a real boolean. The same call the interface makes for «اعمل سوليد»: on |
| `unified_build_model` | previous_report, project | project | yes | Read every drawing in a project file, build the unified 3D model and run the checks. |
| `unified_export` | answers, out_dir, ticket | - | yes | Write the document, the DXF, IFC4, BCF, OBJ, the HTML viewer and the report. |
| `unified_get_element` | element_id | element_id | yes | One element with its layer, the objects it came from, and what was inferred. |
| `unified_inspect_drawing` | path | path | yes | Read one DXF/DWG: layers, entity counts, units, and what is not supported. |
| `unified_list_issues` | limit, rule, severity | - | yes | Issues of the current model, worst first. severity: critical, major or minor. |
| `unified_quantities` | - | - | yes | Counts, lengths and volumes per category from the current model. |
| `unified_status` | - | - | yes | What is loaded now: workspace folder, project, element and issue counts. |
| `web_fetch` | url | url | yes | Input: public HTTP(S) URL; output: extracted page text and response metadata; limit: public IPs only, bounded redirects and response bytes. |
| `web_ingest` | url | url | yes | Input: public HTTP(S) URL; output: source ID and indexed chunk count; limit: safe fetch policy and bounded page size. |
| `web_search` | limit, query | query | yes | Inputs: query and result limit; output: public search hits; limit: requires the optional web extra and results are untrusted. |
| `workspace_list` | limit, path | - | yes | Inputs: relative path and result limit; output: workspace-relative file paths; limit: configured roots only and at most 500 entries. |
| `workspace_read` | max_chars, path | path | yes | Inputs: relative path and maximum characters; output: UTF-8 text; limit: regular files up to 1 MB and at most 50,000 characters. |
| `workspace_write` | content, path | content, path | yes | Inputs: relative path and UTF-8 content; output: write metadata; limit: writes require configuration, 1 MB maximum, and overwrites are blocked. |
