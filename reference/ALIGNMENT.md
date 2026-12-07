# Alignment with the other account's tree (adskhub-7eb607c)

Written 2026-12-07 after reading the snapshot in `adskhub-7eb607c/`. Every path
below is a path inside that snapshot. Read in the order asked: their manifest,
their ledgers, their Design Automation adapter, then my client.

## What I read, and what was not there

- **A tree manifest listing every file by sha256 is not in this snapshot.** The
  nearest things are `data/corpus_manifest.json` (per-product corpus counts and
  the source note for each) and `data/artefacts.json` (a provenance ledger: every
  product-format file, its sha256, the seat that produced it, whether it may ship).
  If the sha256 manifest exists in another archive, it is not in 7eb607c.
- **The three ledgers**, as I found them: `data/artefacts.json` (file provenance),
  `data/console-runs.json` (17 runs, each with activity id, bucket, script,
  seconds, outcome), `data/corpus_manifest.json` (corpus counts per product).
- **Their Design Automation adapter**: `adskhub/adapters/console.py` (the client
  wire to the service), `adskhub/jobrecord.py` (the record), `adskhub/jobs.py`,
  and `tools/aps_run.py` (the command that drives a run).

## Where we decide the same thing

| Decision | Theirs | Mine | Result |
|---|---|---|---|
| The seven states | `adskhub/jobrecord.py` `STATES` | `adsk_da_client.py` `STATES` | Identical, name for name |
| The record is written before the POST, atomically | `jobrecord.py` `create()` + `write()` with `os.replace` | `Job.create()` + `save()` with fsync and `os.replace` | Same rule, same mechanism |
| No resubmission after an ambiguous answer | `jobrecord.py` `may_resubmit()` returns False, reason in the docstring: no idempotency key, a second POST is a second charge | `resubmit_permitted` is `false` from creation, `recover` cannot submit, a source-level test asserts one call site | Same rule; mine also enforces it with a test that fails if a resubmit flag appears |
| The verdict is read from artefacts, never from the service status | `console.py` `ConsoleOutcome` + `agreement()` | `compute_verdict()` over `aa_markers.log` and `out.dwg` | Same rule |
| A disagreement is a defect, not a judgement | `console.py` `agreement()` | `compute_verdict()` records `service_success_operation_failed` / `service_failure_operation_succeeded` | Same rule |
| The LISP handler is `*error*`, not `vl-catch-all-apply` | `console.py` `build_driver()` | `console_payload.py` | Same shape; theirs is measured, mine is not |
| MASSPROP is out | `console.py` (empty by default, with the reason) | `console_payload.py` (absent, with the reason) | Same |
| Marker file name | `aa_markers.log` | `aa_markers.log` | Same |
| No credential in the tree or in a log | token is a callable, never a string | credentials read from the environment, never written | Same rule |

## Where I changed mine to theirs

Four things, all because theirs is measured and mine was not:

1. **Signed URLs.** Theirs uses `POST /oss/v2/buckets/{b}/objects/{k}/signed?access=Read|Write`
   (`console.py` `_signed`), and the docstring records why: the reference requires a
   signed OSS url for a `get` argument. Mine used the S3-presigned
   `signeds3upload`/`signeds3download` form. **Aligned**: `signed_url()` now does
   what theirs does.
2. **Output read URLs are signed only after the job is terminal.** Theirs
   (`console.py` `poll()`) signs reads only when the status is no longer pending or
   inprogress, because an output object does not exist before the engine writes it
   and a 404 at that moment loses the run to a storage error. **Aligned**: mine
   signs at download time, after terminal, and the reason is now in the code.
3. **The report is re-fetched on every poll, and what gets stored is redacted.**
   Their adapter's docstring (`adskhub/adapters/console.py` line 109) says `reportUrl`
   is "fetched fresh from every poll rather than stored", and my first version of
   this note repeated that. **It is wrong.** `console.py` line 555 writes
   `report_url` into the run record, and `data/console-runs.json` stores
   `report_text` for nine of its seventeen runs (entries 8 to 16). The docstring
   and the code disagree, and the code is the fact.

   What that costs, measured in 7eb607c: redaction arrived in **266607c**, which
   adds `adskhub/redact.py` and its tests in `tests/test_phase1_contract.py`, and
   the stored data was not rewritten in this snapshot. **Ten of the seventeen runs
   in `data/console-runs.json` still contain an `X-Amz-Security-Token`, nineteen
   occurrences in the file.** The commit said to rewrite the seventeen records,
   **2389576, is not in the commit list handed over**, so that rewrite cannot be
   verified from what we hold.

   **Aligned**: mine re-fetches on every poll, and the body it stores goes through a
   redactor using their ordered patterns (`Bearer`, `Basic`, `access_token`,
   `X-Amz-Signature`, `X-Amz-Credential`, `X-Amz-Security-Token`, `Signature`,
   `signedUrl`). A test plants a bearer token, a session token and a signature, and
   asserts none of them survives into the stored report. Difference kept: their
   redactor truncates at 200 characters by default; mine redacts without truncating,
   because a report is evidence and its length is part of it.
4. **The verdict's word for "no artefact to judge".** Theirs is `unproven`. Mine
   was `unavailable`. **Aligned** to `unproven`, while the state stays
   `VERDICT_UNAVAILABLE` as the brief names it.
5. **The transition table.** Their `ALLOWED` (`adskhub/jobrecord.py`) differs from my
   first version in three specific places, not in the abstract: **`PREPARED` has no
   path to `ABANDONED`**, **`VERDICT_UNAVAILABLE` is terminal, with an empty set**,
   and `SUBMISSION_UNKNOWN` may only move to `SUBMITTED`, by reconciliation. Mine
   allowed `ABANDONED` from `PREPARED`, from `SUBMISSION_UNKNOWN`, from `TERMINAL`
   and from `VERDICT_UNAVAILABLE`. **Aligned** to their table exactly: abandoning an
   unknown submission throws away the only trail that could find the WorkItem, and a
   job whose verdict cannot be read has nothing left to abandon.

Offline tests still 8 of 8 after the changes (`05-artifacts/tests/results.json`).

## Where mine differs, deliberately

1. **The defect is a coded object, not a sentence.** Theirs returns a string from
   `agreement()`. Mine records `{code, detail}` with a code per direction, so a
   caller can branch without parsing English. It renders to their string when a
   sentence is wanted. Proposal, not a correction: their string is fine for a
   person, a code is better for a client.
2. **The recovery hook is a WorkItem argument.** Their record carries
   `request_fingerprint`, but the WorkItem body their adapter posts carries no such
   field (`console.py` `submit()`), so a WorkItem in the account cannot be tied back
   to a record by that fingerprint alone. Mine sends `JobTag` as a `read` argument,
   and the LISP echoes it into `aa_markers.log`, so the artefact stream itself
   carries the job id. Proposal with evidence; it costs one argument and one line.
3. **One file, not an adapter behind a server.** Theirs is a layer inside a product
   with a registry, a surface and a transport; mine is a single stdlib script a
   person can run against a drawing. That is scope, not disagreement.
4. **My package ships its own corpus, theirs ships the harvest.** Mine carries this
   account's three product files (357/71/30 term rows) for the resolver and its
   tests; it does not carry their `corpus_src/` or `data/`. If the package is to
   leave this machine, the nocorpus form is the right one, and the resolver already
   reads the corpus from a path given on the command line, so a nocorpus package is
   a copy step, not a rewrite.

## The timing question, answered from the record only

What the record itself says (`data/jobs/job-503734ded57c4506.json`):

- `PREPARED` at `2026-12-07T15:20:59+00:00`, `SUBMITTED` and `POLLING` at
  `15:21:04`, `TERMINAL` at `15:21:18`, note `success`.
- **The record carries no application id, no endpoint, no response body.** Its only
  identifiers are `workitem_id` (`79f89a0c36b54454b374c98aa0fff707`), `plan_digest`,
  `input_digest` and `request_fingerprint`. From this file alone, which application
  ran the job cannot be established.
- One correction to the question as posed: the WorkItem did not complete at
  `15:21:04`. `15:21:04` is submission and the first poll; completion is
  `15:21:18`, fourteen seconds later.
- All timestamps are UTC. In Cairo time that is 17:20:59 to 17:21:18, so any
  comparison with a purchase time has to be made in the same zone before it means
  anything.

What the tree does say, outside the record (`data/console-runs.json`): every run
carries the Activity id, and its prefix is the APS client id the run used —
`GBNGuFHRAmMEgwpZqPLYfAOjPbSHahtjG9EGdJukxcnZr5E1` — with bucket
`aa-universal-ad-5af1bd` and engine `Autodesk.AutoCAD+26_0`. The job in the record is
entry 16 of 17: `ok: true`, 20.4 seconds, WorkItem `79f89a0c…`. Entry 15 is the
earlier success (`3bb0640f…`, 14.1 s). Twelve entries before them failed, seven of
them at submit with `service_unreachable`.

So: the record cannot place the application, the run ledger can, and neither
records when that application or its APS access was created. A client id is a
public identifier, not a secret; no secret appears in any of these records.

**What would settle the purchase-time question:** the APS account's own app
creation date or the subscription start date for that client id. Nothing in this
tree carries either.
