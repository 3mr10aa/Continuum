<p align="center">
  <img src="docs/images/logo-c.png" alt="Continuum" width="380">
</p>

# Continuum

One MCP surface across Autodesk products, headless where each product's own
interfaces allow it.

Autodesk already ships MCP servers for AutoCAD/Civil 3D, Revit and Inventor. Each
stops at a signed-in desktop session, one product at a time, with its own client
and its own tool set. This project builds only the gap: one interface, headless
execution through Design Automation, session management, and one shape for data
and reports.

Status: the Design Automation client is built and measured against the live
service, one accepted WorkItem, recorded in `run-record/`. `MANIFEST.json` lists
every file with its size and hash, and carries a state (DESIGNED, BUILT or
MEASURED) wherever one has been assigned; a file with no state says `unclassified`
rather than being guessed at. Nothing here is claimed beyond what that record shows.

## Screenshots

![Our mesh against ifcopenshell](docs/images/mesh-vs-ifc-openings.jpg)

Our mesh, no opening volumes drawn: 18464 triangles, 799.280 m3 against
ifcopenshell's 799.283. Right: one wall alone (Wand-Ext-ERDG-2) with three real
window voids, the white being the page behind.

![FZK-Haus in four views](docs/images/fzk-haus-views.jpg)

FZK-Haus in four views: isometric in metres and world coordinates, front
elevation (x-z, Erdgeschoss only), ground floor plan (Erdgeschoss, looking
down), upper floor plan (Dachgeschoss, looking down).

![Core's 3D tab](docs/images/core-3d-levels.jpg)

Core's 3D tab: a three-storey model in wireframe, one storey per blue level slab.

![Core's 2D tab](docs/images/core-2d-plan.jpg)

Core's 2D tab: a floor plan with walls, door swings, a stair and columns.

![A solid view](docs/images/core-solid-interior.jpg)

A solid view: grey walls and window openings, seen from above with the roof open.

## Repository layout

| Path | What is in it |
|---|---|
| `README.md` | This page: the project, the access limits, the live run, what is proven and what is not |
| `README-ar.md` | The same handover as a one-pager in Egyptian Arabic |
| `client/` | The Design Automation client: the script, its payload generator, its offline tests, its record schema, how to run it |
| `resolution/` | The Arabic/English to command layer and its refusal rules. The vocabulary it reads is supplied separately and is not in this repository |
| `tests/` | Test artefacts: the client's 9 offline cases, the resolution suite's summary, the credential scan |
| `run-record/` | The one live run: marker log, saved drawing, job record, submitted payload, the service's report, and a dry run |
| `bridge/mass-report/` | The mass-report route: the .NET command, the AppBundle manifest, the activity, and the argument for why the console route cannot do it. DESIGNED, not built |
| `reference/` | Source documents: the headless route matrix, the capability check script, the other account's brief, and the alignment note |
| `engine/` | The application's engine: the MCP server and its `/v1` HTTP API, the provider registry, the key store, the knowledge hub reader, the arena, and the tests that hold the shell contract. `python -m continuum_mcp --api-only`. |
| `shell/` | The application's shell: the five-tab desktop client, one Rust file, `cargo build --release`, pointed at the engine's session file. |
| `docs/images/` | The repository's mark and five product screenshots |
| `MANIFEST.json` | Every file with its size, its sha256 and its state |

## The project, in the user's terms

One MCP interface across Autodesk products, capable of running headless where the
product's own interfaces allow it:

- **One interface, many products.** A single MCP surface, not one per product.
- **Headless where possible.** Tasks run without the application UI open, as far
  as each product's interfaces permit. Where they do not permit it, this package
  says so rather than pretending.
- **Sessions.** Managing open and closed sessions is part of the product, not an
  afterthought: what is running, what is not, and what can be reached from here.
- **One way to read.** Data, properties and reports come back in one shape across
  products.
- **One system for operations, errors and recovery.** One vocabulary of states,
  one place a failure is recorded, one way back from an unknown outcome.
- **Build only the gap.** Use Autodesk's own MCP server where it fits. Write an
  adapter only where it does not fit. Never rebuild something Autodesk already
  provides just to have a replacement.

The premise that Autodesk ships no MCP server is dead, and nothing in this package
leans on it. What follows is where the official servers stop, measured against
their own documentation today.

## Where Autodesk already has a server, and where it stops

| Server | Where it runs | What it serves | Stops at |
|---|---|---|---|
| **AutoCAD and Civil 3D MCP** | Locally, inside AutoCAD or Civil 3D on Windows, inside Autodesk Assistant | Autodesk Assistant only | The active drawing in a running, signed-in session. No other MCP client. No headless use |
| **Revit Public MCP** | Local, STDIO | Claude Desktop, Cursor and other local MCP clients | Revit 2027.2 or later, Technical Preview, application installed and running |
| **Inventor MCP** | Local, STDIO, same Windows machine as Inventor | Claude Desktop, Claude Code, Cursor and other local MCP clients | Inventor 2027.2 or later, application running **and signed in**; the proxy never starts Inventor |

Sources, read 2026-12-07:
`help.autodesk.com/cloudhelp/ENU/ADSKMCP-AutoCADCivil3DMcp/`,
`help.autodesk.com/cloudhelp/ENU/ADSKMCP-RevitMcp/`,
`help.autodesk.com/cloudhelp/ENU/ADSKMCP-InventorMcp/`.

So the official servers cover a signed-in desktop session, one product at a time,
with a different client and a different tool set for each. They do not cover: one
interface across products, anything headless, session management across products,
or a single shape for data and reports. That gap is the project. An adapter is
justified where it fills that gap and nowhere else.

## The headless boundary, stated honestly

The cloud route is the Autodesk Platform Services **Design Automation API**. Its
engine list is not a matter of documentation here: it was read from the service.

`GET /da/us-east/v3/engines`, 2026-12-07T16:01Z, returned **21 engine ids in three
product families plus a test family**:

| Family | Ids returned |
|---|---|
| AutoCAD | `+26_0`, `+25_1`, `+25_0`, `+24_3`, `+24_2`, `+24_1`, `+24` |
| Revit | `+2021` through `+2027` |
| Fusion | `+2705_00`, `+2706_00`, `+2707_00`, `+Upcoming`, `+Latest` |
| Test | `Autodesk.Test+Latest`, `Autodesk.Test+Updated` |

The method, since "paged to the end" is a claim about how the list was read: the
first call returns 14 ids and a `paginationToken`; the second returns the remaining
7; there is no total field in the response. Walking it again with `x-ads-region:
EMEA`, with `x-ads-region: US`, and with `?region=EMEA` returned the same 21 ids
each time, so the list did not change with the region on this date.

**No Inventor id and no 3ds Max id appeared in that list for this app.** Autodesk's
documentation describes Design Automation engines for both products; the list this
application received does not contain them. That is a fact about this app's engine
list on this date, not a claim that no Inventor or 3ds Max engine exists anywhere:
entitlement, region and app configuration can all change what is listed. Anyone who
needs those products should read the list from their own app before promising
anything.

No Civil 3D, Maya or Navisworks engine appeared either, which matches the route
matrix: those three have no headless route at all.

What this package **measured** is **AutoCAD alone, one accepted WorkItem**. Every
other family in the list above is listed by the service and unmeasured by us: no
WorkItem, no artefact, nothing. Anyone extending this to them is extending a
design, not a proven route.

## The words this package uses

The brief's three, unchanged, because they are the only ones that keep a claim
honest:

- **DESIGNED**: written down. No code implied.
- **BUILT**: code exists and its own host-free tests pass. Nothing about Autodesk implied.
- **MEASURED**: a real run against the real service produced an artefact that can be inspected.

A claim that is none of these is not a claim, and this package labels every file.

## What is here, and its state

| Item | File | State |
|---|---|---|
| The one-pager for Amr, in Egyptian Arabic | `README-ar.md` | written |
| This guide | `README.md` | written |
| **1. The runnable client** for the AutoCAD cloud route | `client/adsk_da_client.py` | **BUILT** and **MEASURED**: one accepted WorkItem against `developer.api.autodesk.com`, artefact in `run-record/` |
| Its payload generator (`.scr` + LISP, `*error*`, markers, no MASSPROP) | `client/console_payload.py` | BUILT, generated, submitted, and its markers came back |
| Its offline tests | `client/tests_offline.py` | BUILT, 11 of 11 pass (`tests/client-tests.json`) |
| How to run it | `client/RUN.md` | written |
| **2. The job record** and its state machine | `client/job-record.schema.json` + the client | **BUILT**, tested offline, and **MEASURED**: written 6 s before the POST on the live run |
| **3. The mass report**, as code and as an argument | `bridge/mass-report/` | **DESIGNED**. Not compiled, not run |
| **4. The resolution layer** | `resolution/resolve.py` + a separately supplied vocabulary | **BUILT**; 17 of 17 acceptance cases pass on a vocabulary the tests build themselves (`tests/resolution-summary.md`) |
| The artefacts from the runs that did happen | `run-record/` | MEASURED, on this machine and from the service |
| File list with hashes | `MANIFEST.json` | generated |

## The live run, and what it settles

One operation, one engine, one drawing, on this account's APS app:

| Fact | Value |
|---|---|
| WorkItem | `c4d9944c6e5a412db634041b90931751` |
| Activity | `GBNGuFHRAmMEgwpZqPLYfAOjPbSHahtjG9EGdJukxcnZr5E1.adsk_mcp_console_job+prod` |
| Engine | `Autodesk.AutoCAD+26_0`; the service report names it `Autodesk.AutoCAD_26_0!46` |
| PREPARED to TERMINAL | 15:57:03Z to 15:57:15Z, 12 s; the POST was at 15:57:09Z, so 6 s in the service, 3 polls |
| `aa_markers.log` | 113 bytes, sha256 `e0812fcfe3ef359b8b9b0252481bf91da62514de4cd19ec5b7b92a4aaa862175` |
| `out.dwg` | 39,356 bytes, sha256 `233a965f477e7192b21a5d8d4ca780ae56dc4fabec2482dff78532258fcf9c8c` |
| Input drawing | Autodesk's public `autocad_sample_file.dwg`, 36,175 bytes, AC1027, sha256 `8a4f2952a9693e3926199472c6e3871b879540b9b49924774fa618a03f7b4671` |
| Verdict | `service_state: success`, `operation_verdict: succeeded`, no defect |

The marker stream as it came back: `START:script`, `TAG:job-5b83774e7d094f17`,
`DWGNAME:input.dwg`, `ACADVER:26.0`, `SOLIDS:1`, `ENTITIES:2`, `OK:script`,
`END:1`.

It took five submit invocations, four of them failures. All five, because a run
that says so is worth more than a clean story:

1. `signeds3upload` HTTP 404 for every region: an object key containing `/` sent
   raw instead of percent-encoded as `%2F`. It reads like a missing bucket.
2. Activity create HTTP 400 `Invalid input: prod. Expected to be empty.` The
   `+prod` alias was inside the create id.
3. The same 400 after prefixing the client id: the alias, not the prefix, was the cause.
4. WorkItem POST HTTP 400 `Cannot use the alias $LATEST ... as a reference`. The
   alias has to be created explicitly, and `POST activities/{unqualified}/aliases`
   takes the unqualified name in the path; the qualified one is rejected
   `Cannot parse id.`
5. Accepted. The record above is its record.

One defect was found in this client by reading its own record after the run: it
stored `workitem.report_url` raw, and that URL is a presigned S3 link carrying
`X-Amz-Security-Token` and `X-Amz-Signature`. The field held a live token for
about thirty seconds, was replaced with the redacted form at 15:57:45Z, and the
record carries a note saying exactly that, with its timestamp. The note is part of
the record on purpose: a record that admits its own thirty-second window is worth
more than one that looks clean. The client now redacts that field before the
write, and the run directory scans clean for a token pattern with a value after it.

## Item by item, against the brief's three asks

### 1. A runnable client, with the two states kept apart

`adsk_da_client.py` submits a WorkItem, polls with bounded backoff, fetches the
report the moment a URL appears, downloads the artefacts, and returns
`service_state` and `operation_verdict` as two independent fields. The verdict is
computed from `aa_markers.log` and `out.dwg`, never from the service status and
never from stdout. The stored report is redacted first: a bearer token, a session
token and a signature in it do not survive, and a test plants all three.

When the two disagree the record carries a `defect` naming both states:
`service_success_operation_failed` or `service_failure_operation_succeeded`.
Neither is resolved in favour of the other. `tests_offline.py` shows both
directions, plus the case where no artefact came back at all (the verdict is
`unproven`, not `failed`).

The live run agreed with itself, so the disagreement path has **not** been
exercised against the service. It is exercised offline, in both directions. Making
it happen for real needs one deliberately broken payload, which is the first
build-order item below.

### 2. The job record that makes a lost submission safe

`job.json` is written to disk, with `fsync`, before any network call. States are
the brief's seven: `PREPARED`, `SUBMISSION_UNKNOWN`, `SUBMITTED`, `POLLING`,
`TERMINAL`, `VERDICT_UNAVAILABLE`, `ABANDONED`. Transitions are a table in the
code, and it is the other account's table: `PREPARED` has no path to `ABANDONED`,
`VERDICT_UNAVAILABLE` is terminal with an empty set, and `SUBMISSION_UNKNOWN` may
only move to `SUBMITTED`. An illegal transition raises rather than being written.

A POST that raises, or returns no id, lands in `SUBMISSION_UNKNOWN` with
`resubmit_permitted: false`. `recover` prints what to check and cannot submit:
there is no flag and no branch that posts a WorkItem from it, and a source-level
test asserts exactly one call site for submission in the file. The recovery hook
is the `JobTag` argument: the client sends its own job id, the LISP echoes it into
the marker log, so a WorkItem found in the account can be tied back to the record
instead of resubmitted. On the live run the tag came back in the marker log as
`TAG:job-5b83774e7d094f17`, which is that hook working rather than argued for.

### 3. The mass report

Two halves, in `bridge/mass-report/mass_report.md`:

- **Why the console route cannot do it**, structurally: MASSPROP is prompt-driven,
  a `.scr` cannot answer prompts (every space is an Enter feeding whatever prompt
  is live), and the console has no ActiveX, so LISP cannot read a solid's volume
  either. Five variations all silent for 60 seconds is one wall, not five bugs. I
  did not retry it.
- **The route the brief itself names**, in code: a .NET command in an AppBundle
  that reads `Solid3d.MassProperties` and writes `mass-report.json` itself. No
  prompts, no stdout, no density confusion. It is DESIGNED, not BUILT: there is no
  .NET toolchain and no AutoCAD reference assembly where this was written.

This is the weakest item in the package, and it is the only one of the three that
is still a design.

### 4. The resolution layer and the corpus

`resolution/` resolves a sentence, Arabic or English, to one canonical command,
using a vocabulary supplied separately from this package (see
`resolution/corpus/README.md`). The vocabulary is not shipped in this form and
its counts and contents are not described here.

The rules come from the corpus headers, not from taste:

- Per-product match order is the corpus's own `naming_pattern.order`: AutoCAD
  matches action phrasing first, Civil 3D matches the object noun first.
- A product whose `naming_pattern.state` is not `established` refuses rather than
  defaulting to an order. Revit is in that state, so an Arabic word for Revit is
  refused with `pattern_unknown`; only an exact English command name is answered,
  and the answer says the pattern state.
- Refusals, each with its own code: `pattern_unknown`, `ambiguous` (two commands at
  one score, so the resolver asks instead of choosing), `term_misleads` (a word whose
  literal meaning points at another object), `unsourced_term` (withheld by the corpus),
  `gulf_no_sourced_vocabulary`, `no_match`, `no_corpus`.
- Every resolved answer carries the confidence of the record behind it and the URL
  it came from, or says that the match was the canonical join key with no page URL.

17 acceptance cases, 17 pass, run 2026-12-09. The cases in this tree write their own
vocabulary into a temporary directory, so no term from the supplied vocabulary appears
in this repository. The 2026-12-07 run against that supplied vocabulary passed 13 of
13; its case-by-case artefact quotes the vocabulary, so it stays outside this form.
`tests_resolve.py --outdir <path>` reproduces the 17 cases.

## What is proven, and what is not

**Proven, and how:**

- The client's network leg, for one AutoCAD console job: WorkItem id, timing,
  artefact sizes and hashes above, and the service's own report, all in
  `run-record/`. One accepted run out of five attempts.
- The client's verdict rule, its state machine, its payload generation and its
  redaction of stored reports, and that the record says unknown before the POST leaves: 11 of 11 offline cases, artefact at
  `tests/client-tests.json`.
- The resolution layer: 17 of 17 cases, artefact at
  `tests/resolution-summary.md` here, the full artefact in the full form.
  Evidence about the rules, no evidence about any installed product.
- The API shapes the client calls: each one names the page it came from in the code
  and in `bridge/mass-report/mass_report.md` (OAuth token, OSS signed upload/download,
  Activity `commandLine`/`parameters`/`appbundles`, WorkItem POST/GET, the nine
  statuses, `Solid3d.MassProperties`).

**Not proven, and not to be read as proven:**

- That the service and the verdict ever disagree. Exercised offline, never live.
- That the `.scr` + LISP payload does more than one job: it has run once, on one
  sample drawing, with one command.
- That any engine other than AutoCAD works through this client. Revit and Fusion
  are listed by the service and unmeasured here; Inventor and 3ds Max are not in
  this app's engine list at all.
- That `.NET` commands load in the core console through `/al`. The mass-report
  route rests on it and it is unmeasured.
- That the AppBundle manifest in `bridge/mass-report/` is correct. It is the least
  evidenced file here.
- Anything at all about Windows, licensing, or an installed product. Including
  Autodesk's own MCP servers: they are documented above, not tried.

## Traps worth carrying forward

1. **The report-link lifetime has no number.** Autodesk's own pages say one hour on
   one and 24 hours from first receipt on another. Fetch and store; never hold a link.
2. **That link is a credential.** It carries `X-Amz-Security-Token` and
   `X-Amz-Signature`; storing it raw puts a live token in a record. Redact at the
   write, not after. Since 2026-12-09 a stored URL keeps scheme, host and path and
   drops the query whole, marked `?[query stripped]`, because a redacted value still
   left a live-shaped link in the record.
3. **Design Automation does not issue output links.** The caller mints the signed
   PUT URL, with a short life; a job that outlives its link fails at download for a
   reason unrelated to the drawing.
4. **Object keys with `/` must be percent-encoded** as `%2F` in OSS URLs, or the
   call answers 404 "the requested resource does not exist" for every region.
5. **Activity ids are qualified, aliases are not.** Create with the unqualified
   name under your client id, create the alias at `activities/{unqualified}/aliases`,
   reference `{clientId}.{name}+{alias}`. `+$LATEST` is not a usable reference.
6. **Exit codes and stdout are not evidence.** The console can quit silently with
   no authorisation at all. The artefact decides.
7. **`CLOSE` is unsupported in the core console**, and dialog-only commands are
   unavailable there: `-LAYER`, not `LAYER`. The resolver flags that case.
8. **A named-user licence may not permit unattended automation.** The brief's
   question 11.1. Nothing in this package depends on the answer, because nothing
   here runs on a desktop.
9. **The corpus stays internal.** The brief's 11.2: it is not bundled, shipped or
   published with any product, and this form carries none of it. The resolver takes
   the vocabulary path on the command line and refuses with `no_corpus` without it.
10. **A GitHub workflow started by hand must exist on the default branch.** A
   `workflow_dispatch` only finds a workflow file that is on the default branch, so a
   separate one-off workflow on a side branch can only ever be started by a push - and
   on a shared branch every lane's push then runs it. Fold the step into an existing
   dispatchable workflow behind an input instead.
11. **One fact, one home.** A model's name, its size and its hash are known in exactly
   one place - the registry the engine reads, `<data>/voice_models.json` - and anything else
   that needs them reads them there or derives them from the hash. A copy of that fact in a
   launcher, a check or a document goes stale without anything noticing: on 2026-12-15 a
   launcher and an interface each carried their own copy of a model's filename and went on
   looking for a file the build had renamed an hour earlier, so both would have offered to
   download 574 MB that was already on disk.
12. **Parse a PowerShell script before pushing it.** `"--- $f: not written ---"` is not a
   string: inside double quotes PowerShell reads `$f:` as a scope-qualified variable and
   refuses the entire script, so a step can die in one second without running a line. On
   2026-12-15 that cost three twenty-minute builds. Use `${f}`, and parse every `run:` block
   with the PowerShell parser before the push rather than after the run.
13. **A step that never ran is not a step that failed.** Three builds that night were reported
   red at the same step and none of them had executed a line of it. Before calling a step
   failed, say whether its own code ran: a red mark and an unexecuted step look identical on a
   run summary and mean opposite things, and a week of retries against one is not evidence.
14. **A number belongs to the commit that produced it.** Two transcripts of the same clip,
   36.6 s on e40d47e and 38.6 s on the 8a90cd6 build, are both real and are not
   interchangeable. Quote a measurement with the build it came from, and never carry one into
   a report about a different build, even when it is the better number.

15. **`Test-Path` reads `[` and `]` as wildcards.** A payload path such as
   `py\Lib\site-packages\docx\templates\default-docx-template\[Content_Types].xml` tests as
   missing while the file sits in the install, because PowerShell matches the brackets as a
   character class. On 2026-12-15 that reported a shipped file as dropped. Any path that came
   from the payload is tested with `-LiteralPath`, and a check that names files must be able to
   name the ones that are really there.
16. **The payload is exactly what ships, so nothing of the workflow travels in it.** CHECK 7
   runs its harness from inside `package\engine\scripts` because it needs the packaged
   interpreter and the packaged modules, and no `[Files]` line names that folder, so the file
   was in the payload and not in the install. The clean step removes it: a build-only file in
   the payload is a file the install check will rightly demand be installed, and shipping a
   harness is not shipping the product.

17. **A process is not a window.** A shell can be running with nothing a person could see, so
   "the shortcut started something" and "a window opened" are different facts. On 2026-12-15 the
   launch checks counted shell processes and the health endpoint and the report said a window
   appeared; nothing had asserted it. A visible top-level window is `MainWindowHandle`, and that
   is what the check now requires.
18. **A stopwatch around a process measures the person's wait, not the work.** `& exe | Out-String`
   times start, model load, transcription and exit together. That is the right number to quote to
   a person and the wrong number to call a latency or to compare with a narrower measurement. Two
   numbers measured differently are two facts, not a regression.

19. **A column floor that always fits can still be unreadable.** The floor under a table's columns is
   now an equal share of the row, `min(60, available / cols)`, so a table of any width lands inside the
   bubble instead of being clipped. That settles the row and moves the failure rather than removing it:
   twenty columns at 632 of room is 31px each, which wraps a two-letter Arabic word onto two lines and
   turns the table into a ladder of single letters. No floor fixes that, because a floor low enough to
   fit at every count is unreadably narrow at high counts. A table that wide needs a decision above the
   floor: scroll inside the bubble, or show fewer columns and say how many were left out.



## Build order for the next model

1. Induce one failure deliberately (a wrong command in the LISP) and confirm the
   record shows `service_state: success` with `operation_verdict: failed` and a
   defect. That is the case the brief says it will judge, and it is the one path
   still only exercised offline.
2. Take the same client to one more engine, Revit or Fusion, and record what
   breaks. Everything about those families is a listing until then, and everything
   about Inventor and 3ds Max is documentation plus an absence.
3. Build the mass-report DLL against AutoCAD 2026 managed references, upload the
   AppBundle, and run one WorkItem on a drawing with a single 100 mm box. Expect
   `volume: 1000000` in `mass-report.json`. That closes item 3.
4. Then the platform work this package is the base of: one interface across
   products, session management, one shape for data and reports, one error and
   recovery vocabulary. Use the official servers where they reach and adapters
   where they do not.
5. Only then extend the resolution layer: the phrase layer covers one product per
   product, and coverage against a real command list is unmeasured (the brief's D2).

## A condition is a line of code, not a filter in a script

A measurement script's filter is not a condition in the reader, and a word the shell uses is not a
field the reader has. Both were reported as if they were on 25 December: `thickness > 0` was a
filter in a probe and was written as a condition of the model, and `unqualified` is the shell's
word for its own refusal while the reader's fields are `thickness`, `thickness_reason`, `footprint`
and `footprint_reason`. Two fields that measure two different things must not share one name, and
the shared name is how one number gets reported for two questions.

So: every condition is quoted with its file and its line, and every count is quoted with the field
it was read from. A condition that cannot be shown as a line of code has not been shown.

## Applying a bundle

The reader's work travels as git bundles: `reader-full-<sha>.bundle` is a whole clone,
`reader-<from>-to-<to>.bundle` is the commits since a commit you already have. Split parts are
joined first, and the join is checked before anything is applied:

```
cat reader-full-<sha>.part00 reader-full-<sha>.part01 reader-full-<sha>.part02 > reader-full-<sha>.bundle
sha256sum reader-full-<sha>.bundle
```

Then, in a clone that has the commit the incremental starts from:

```
git bundle verify ../reader-<from>-to-<to>.bundle   # names the prerequisite commit it needs
git bundle unbundle ../reader-<from>-to-<to>.bundle # writes the objects, prints the ref it carries
git update-ref refs/heads/reader/twenty-one <sha printed above>
```

`git fetch <bundle>` works only when the prerequisite commit is already in the repository. When it
is not, the fetch fails and says nothing useful about why; `git bundle unbundle` writes the objects
regardless and prints the commit, which is the path that works on a tree that is behind. Check the
prerequisite with `git bundle verify` first: it is the one command that says which commit is
missing.

## The weakest part

The mass report: it is the only one of the three asks that is still a design, and
the one assumption it rests on (that a .NET command loads in the core console
through `/al`) is unmeasured here and not stated in any page I could read today.
Second weakest, and more consequential for the platform: every engine but AutoCAD.
The package has one measured AutoCAD run and nothing else, so any claim about Revit,
Fusion, Inventor or 3ds Max in a document that builds on this one is a listing or a
documentation claim, never a measurement.

## Licence

Continuum is free software under the GNU General Public License, version 3 or
any later version. The full text is in `LICENSE`. Third-party sources, their
licences and what is taken from each are recorded in `CREDITS.md`; the notices
that must travel with the program are in `NOTICE`.
