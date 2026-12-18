# Existing component reuse map

The rule from the blueprint (section 0.3): extend these, do not build a second system beside them.

| need | what already exists | where | what to add |
|---|---|---|---|
| record an experience | `Collector.record(kind, payload, session_id, run_id)`, append-only, redacted, fsynced | `continuum_mcp/collector.py` | an outcome field on the row; nothing new |
| the raw run record | `RunLog.append/read`, one JSONL per day | `continuum_mcp/security/runlog.py` | an `answered_providers()` index (also closes REL-003) |
| distinguish measured from predicted | `KeyStateRegistry.record_call`, `ladder_state` | `continuum_mcp/security/keystate.py` | the same rule for other claims |
| retrieve an earlier run by meaning | `HistoryIndex.record/recall` over the vector store | `continuum_mcp/orchestration/history.py` | a comparison of two runs on the same task |
| a corpus to learn from | `knowledge/ingestion.py`, `chunking.py`, `hub.py`, `hybrid.py`, `coverage.py` | `continuum_mcp/knowledge/` | a candidate store kept apart from the corpus |
| approve something before it happens | `require_approval`, `claim_once`, `settle_once`, `PermissionGate` | `agent/mutations.py`, `security/permission.py` | an approval record for a *change*, not a call |
| one decision point | `PolicyEngine.authorize` (10 lines) | `agent/policy.py` | the canonical policy the mandate's item 2 asks for |
| redaction of anything learned | `redact`, `redact_obj`, `register_secret` | `continuum_mcp/security/redaction.py` | reuse unchanged |
| a place a learned value could be read | - | - | **does not exist**; this is the real build |

Two components must not be duplicated: the collector (one sink) and the permission gate (one
record). A second of either is the failure the blueprint names.
