# Evolution baseline audit - what exists for the self-evolution loop

The blueprint's loop is Experience -> Evidence -> Learning Candidate -> Evaluation -> Approved
Change -> New Behavior -> Measured Outcome. This file records, with the code, which parts of that
loop already exist in the tree at `8560b0c`, because the blueprint's section 0.3 forbids building
a competing system beside them.

## Experience: exists

`collector.py` (97 lines) is a single append-only sink: model calls, full streaming replies, tool
questions and answers, key events, refusals, run records. One file per day, flushed and fsynced
per record, redacted through `security/redaction.py` before it is written, and every row carries
`ts`, `kind`, `session_id`, `run_id`. `security/runlog.py` (32 lines) is the narrower run log.

**Gap:** the collector records what happened; nothing marks an experience as *good* or *bad*.
There is no outcome field on a row, so "evidence" cannot yet be separated from "activity".

## Evidence: partial

`security/keystate.py` already distinguishes a measured fact from a prediction - `verified` comes
only from `record_call`, never from configuration - and `http_api.py` refuses to call a provider
`callable` without a call that answered. That is the shape the loop needs, applied to one thing.

## Learning candidate, evaluation, approved change: missing

There is no store for a candidate change, no evaluation harness, and no approval record for a
change to behaviour (as opposed to a tool call). `agent/policy.py` is ten lines; `mutations.py`
holds `require_approval`, `claim_once`, `settle_once`. Nothing here can propose, evaluate or
record a change to its own behaviour.

## New behaviour: missing by construction

Every tool's behaviour is fixed in `server.py`. There is no place a learned parameter could be
read from.

## Measured outcome: missing

`orchestration/history.py` (36 lines) indexes runs for retrieval by meaning; it does not compare
a later run with an earlier one. The blueprint's governing test - show that an earlier experience
produced a measurable improvement in a later one - cannot pass on this tree, and no scenario was
invented to pretend it did.

## Conclusion at the gate

The loop is missing at its middle, exactly as the blueprint says. What exists and must be extended
rather than replaced is listed in `EXISTING_COMPONENT_REUSE_MAP.md`.
