# Master audit - state at the Phase 0 gate

## What was done

The real repository was cloned at `8560b0c` (v0.4.12): 1213 tracked files, 256 Python files under
`engine/`, 58 test files, 525 tests. The review this work answers was written against a 207-file
text export whose own text stops inside `data/corpus-terms.tsv`; that is why several of its
findings describe code that exists further down the same file.

Five defects were fixed and one review finding was recorded as false-but-correct, each with a
test that fails without the fix. The register is `DEFECT_REGISTER.md`; the numbers are
`BASELINE_TEST_RESULTS.json` and `BASELINE_BENCHMARK_RESULTS.json`.

## Architecture, as it actually is

- `server.py` (877 lines) builds one FastMCP and registers 100 tools: 40 platform, 20 drawing, 40
  Autodesk, 10 Unified. Two tools are removed from the client surface (`NOT_OFFERED_TO_CLIENTS`).
- `http_api.py` (2264 lines) is the local surface: 26 routes, bearer token from `session.json`,
  Host guard, 16 MiB body cap.
- `agent/` is the execution side: `registry.py`, `policy.py` (10 lines), `mutations.py` (94:
  `require_approval`, `claim_once`, `settle_once`), `sandbox.py` (613), `orchestrator.py`,
  `chat_tools.py`.
- `security/` holds the gates: `permission.py` (the automation setting and scope grants),
  `keystore.py` (DPAPI on Windows, explicit plaintext elsewhere), `idempotency.py`, `keystate.py`,
  `redaction.py`, `questions.py`, `clarify.py`, `runlog.py`.
- `collector.py` is the single append-only sink, redacted, one file per day, fsynced per record.
- `orchestration/` is panel, arena, chain, history, models_refresh.

## The honest summary

The permission model is real and layered: default deny, the automation setting written only by
the person's words or the settings surface, `automation.execute` deliberately not grantable as a
scope, and refusals logged. The parts that were wrong were at the edges of it - a sentence naming
one chat written as a project-wide grant, a vocabulary that did not know the word for the setting
itself.

What is not done: the mandate's security items (sandbox, SSRF, approval boundary, one policy
model) are untouched, the review's seven "contradictions" are only partly verified, and nothing
in `programs/` was audited. Those are named in the register rather than implied to be fine.
