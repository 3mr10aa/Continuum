# Running the Design Automation client

Python 3.8+, standard library only. No packages to install.

## Credentials

An APS application with Design Automation and Data Management (OSS) access: a
Client ID and a Client Secret. They are read from `APS_CLIENT_ID` and
`APS_CLIENT_SECRET` in the environment, never written to disk, never printed, and
never put in an artefact. On 2026-12-07 the first live run used an application on
this account, supplied from the vault into the shell environment and nowhere else.

The client creates, on first use and only if absent: a transient bucket
(`--bucket`, default `adsk_mcp_handover`; it must be globally unique), an Activity
under the client id, and the `prod` alias that the WorkItem references. It does
not modify anything else on the account.

## The commands

```bash
export APS_CLIENT_ID=...        # from the APS app; never written to disk
export APS_CLIENT_SECRET=...    # from the APS app; never written to disk
export APS_BUCKET=adsk_mcp_handover   # optional, must be globally unique

# 1. Prove the payload and the record without sending anything.
python3 adsk_da_client.py submit --dwg drawing.dwg --outdir runs/r1 --dry-run

# 2. The real run: upload, submit, poll to a terminal state, download, judge.
#    submit refuses an outdir that already holds a job.json (see below), so the dry
#    run's record is kept and a fresh one starts: --new-record.
python3 adsk_da_client.py submit --dwg drawing.dwg --outdir runs/r1 --new-record

# 3. If the process died after submission:
python3 adsk_da_client.py poll --job runs/r1/job.json

# 4. Re-judge from the artefacts already on disk, without touching the network:
python3 adsk_da_client.py verdict --job runs/r1/job.json

# 5. What to do about an unknown submission. This command cannot submit.
python3 adsk_da_client.py recover --job runs/r1/job.json
```

`--activity` defaults to `adsk_mcp_console_job+prod`; the Activity is created on
first use and left alone after that (a 409 means it exists). `--engine` defaults
to `Autodesk.AutoCAD+26_0`. `--appbundle` is empty by default: the console job
needs no DLL. Pass it only for the mass-report route in `../03-mass-report`.

## One record per directory

`submit` refuses to run in a directory that already holds a `job.json`, and it says
why: a second submit from the same directory is how the same job gets sent twice. The
refusal is a guard, not a usage error - nothing is sent, and the existing record is
left exactly as it was.

Two ways forward, both named in the message:

* `recover --job runs/r1/job.json` - read what that record needs, including whether a
  WorkItem has to be looked up before anything else happens;
* `submit ... --new-record` - start a fresh record deliberately. The old one is kept
  byte for byte as `job-superseded-<stamp>.json`, and the new record notes where it
  went. A record is evidence and may be the only trace of a WorkItem whose submission
  was never confirmed, so it is never overwritten.

## A crash between the record and the POST

The record is written before anything is sent. Immediately before the POST the state
itself moves to `SUBMISSION_UNKNOWN` and is flushed to disk, next to the line
"submission attempted": a process killed at that instant leaves `job.json` already
saying `SUBMISSION_UNKNOWN`, so `cat job.json` tells the truth without any tool having
to interpret it. `recover` answers "Do not resubmit", and the WorkItem is found by its
JobTag rather than sent again. A record left `PREPARED` by an older build, or edited by
hand, still promotes on read: `Job.load` reconciles `PREPARED` plus that note to
`SUBMISSION_UNKNOWN` and writes the promotion down.

The record, the transition table and this rule live in one place,
`../engine/continuum_mcp/da_core.py`, which the engine's own Design Automation tools
import as well: one implementation, two entry points. This folder therefore needs the
engine tree beside it (or the `continuum-mcp` package installed); nothing else, and
no third-party package, is required.

## What a run leaves on disk

| File | What it is |
|---|---|
| `job.json` | The record. Written before any network call, every state change appended with a time and a reason |
| `job.scr`, `job.lsp` | The exact payload submitted, generated before the POST |
| `workitem-report.txt` | The service report, re-fetched on every poll and stored redacted: bearer tokens, session tokens and URL signatures are masked before the write |
| `job.json` → `workitem.report_url` | The report URL, stored redacted for the same reason: it is a presigned link and carries a security token |
| `out.dwg` | The saved drawing. Its existence and size are half the verdict |
| `aa_markers.log` | The marker file the LISP writes. The other half |

## How the verdict is decided

`service_state` is whatever the service said. `operation_verdict` is computed from
`aa_markers.log` and `out.dwg` only:

- `succeeded` needs `START:script`, `OK:script`, `END:1` and a non-empty `out.dwg`.
- `failed` if any `FAIL:` line is present, or the markers are incomplete, or the
  drawing is missing or empty.
- `unproven` if no marker file came back at all: the record then says the
  verdict is `unproven` rather than calling the operation failed.

When the two disagree the record carries a `defect` naming both states. Neither
side wins. That is the property the brief asks to be shown, and
`tests_offline.py` shows it on both sides (service success over a failed step, and
service failure over completed work).

## What the first live run cost

Five submit invocations, four failures, one accepted WorkItem. Each failure is now
a rule in the code, and each one is written down in `../05-artifacts/live-run/NOTE.md`:

- an OSS object key containing `/` must be percent-encoded as `%2F`; sent raw the
  call answers 404 "the requested resource does not exist" for every region;
- an Activity is created with the unqualified name under your client id, never
  with `+prod` inside the create id (HTTP 400 `Invalid input: prod.`);
- the alias is a separate object: `POST activities/{unqualified}/aliases` with
  `{"id": "prod", "version": 1}`; the qualified name in the path answers
  `Cannot parse id.`;
- `+$LATEST` is not a usable WorkItem reference, so the alias has to exist.

A fifth rule came from reading the record afterwards: the presigned report URL is
a credential (`X-Amz-Security-Token`, `X-Amz-Signature`) and is stored at the point
of writing with its query stripped whole: scheme, host and path, then
`?[query stripped]`.

## What the dry run proves, and what it does not

The dry run writes the job record, `job.scr`, `job.lsp` and the exact request body
that would be posted. It proves the payload and the record. It proves nothing
about the service, the engine, or the drawing.

## Traps this client is built around

- **No MASSPROP.** Five attempts sat silent for 60 s and the engine killed the job.
  See `../03-mass-report/mass_report.md`.
- **No `vl-catch-all-apply`.** The handler that fires inside a command is `*error*`.
- **No logic in the `.scr`.** A script cannot stop on error; every space is an
  Enter key feeding whatever prompt is live.
- **No `CLOSE`.** It is on the Core Console unsupported list.
- **No stdout in the verdict.** Autodesk does not document how console output is
  captured, so stdout is kept as a diagnostic and never as evidence.
- **Output links are minted by the caller.** Design Automation does not issue
  them; the WorkItem gets a presigned PUT URL we created.
- **No stated report-link lifetime.** Autodesk's own pages disagree (one hour vs
  24 hours), so the report is fetched immediately and stored.
- **No blind resubmit.** A POST that raises or returns no id leaves the job in
  `SUBMISSION_UNKNOWN` with `resubmit_permitted: false`. `recover` prints what to
  check (the `JobTag` argument, which the LISP echoes into the marker log) and
  nothing in this file posts a second WorkItem for the same job.
