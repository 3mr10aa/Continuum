# The live run, 2026-12-07

One operation, one engine, one drawing, on this account's APS application, from
`02-da-client/adsk_da_client.py`. Nothing here is reconstructed: these are the
files the client wrote and downloaded during the run.

| Fact | Value |
|---|---|
| WorkItem | `c4d9944c6e5a412db634041b90931751` |
| Activity | `GBNGuFHRAmMEgwpZqPLYfAOjPbSHahtjG9EGdJukxcnZr5E1.adsk_mcp_console_job+prod` |
| Engine | `Autodesk.AutoCAD+26_0` (service report: `Autodesk.AutoCAD_26_0!46`) |
| Bucket | `adsk-mcp-handover-amr-1207`, transient policy, US region |
| PREPARED | 15:57:03Z |
| POST accepted | 15:57:09Z |
| TERMINAL | 15:57:15Z |
| Polls | 3 |
| service_state | `success` |
| operation_verdict | `succeeded`, computed from the marker log and the drawing |
| defect | none: the two agreed |

| File | Bytes | sha256 |
|---|---|---|
| `aa_markers.log` | 113 | `e0812fcfe3ef359b8b9b0252481bf91da62514de4cd19ec5b7b92a4aaa862175` |
| `out.dwg` | 39,356 | `233a965f477e7192b21a5d8d4ca780ae56dc4fabec2482dff78532258fcf9c8c` |
| input drawing (not shipped) | 36,175 | `8a4f2952a9693e3926199472c6e3871b879540b9b49924774fa618a03f7b4671` |

The input was Autodesk's public `autocad_sample_file.dwg` from the
`autodesk-platform-services/aps-design-automation-dotnet` repository: 36,175
bytes, AC1027. It is Autodesk's sample, not a drawing of the user's, and it is not
redistributed here.

## Five attempts, four failures

The successful run is attempt 5. Every failure, with the reason it failed:

1. `signeds3upload` HTTP 404 for every region. Cause: an object key containing
   `/` sent raw instead of percent-encoded as `%2F`. It reads like a missing
   bucket and is not one.
2. Activity create HTTP 400 `Invalid input: prod. Expected to be empty.` Cause:
   the `+prod` alias was inside the create id.
3. The same 400 after prefixing the client id: the alias, not the prefix, was
   the cause.
4. WorkItem POST HTTP 400 `Cannot use the alias $LATEST ... as a reference`.
   Cause: `+$LATEST` is not a usable reference; the alias has to be created
   explicitly, and `POST activities/{unqualified}/aliases` takes the unqualified
   activity name in the path (the qualified one answers `Cannot parse id.`).
5. Accepted. The record in this folder is its record.

Attempts 1 to 3 never reached the WorkItem endpoint; attempt 4 was rejected by it;
one POST was accepted. No job was submitted twice.

## The redaction defect, kept in the record

The client as first run stored `workitem.report_url` raw. That URL is a presigned
S3 link carrying `X-Amz-Security-Token` and `X-Amz-Signature`, so for about thirty
seconds the record held a live token. It was replaced with the redacted form at
15:57:45Z, and `job.json` carries a note saying what was there and when it changed.
That note is part of the record on purpose. The client now redacts the field before
the write, and a scan of this folder for a token pattern with a value after it
returns nothing. Since 2026-12-09 it goes further: any URL it stores keeps scheme,
host and path and loses its query whole (`?[query stripped]`), and the two records in
this folder were rewritten the same way on that date.

`workitem-report.txt` is the service's report as it came back, written through the
redactor: the bound-argument URLs in it are the service's own `Masked:` form, and
the one literal occurrence of a token parameter name is followed by `[redacted]`.
