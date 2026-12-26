# What may go into this repository, in the owner's words

This repository is public. The rule about what is uploaded here is the owner's,
and it is recorded here in his own words, with the date, the channel and the
message, so nobody has to work from a summary of it.

## His words

**2026-12-05, 06:11 EET**, WhatsApp voice note to Instinct, recorded in memory as
`knowledge/preferences/instinct/work-quality.md`:

> "اوعى ثم اوعى" (never, ever) until it has been reviewed 10 to 15 times and
> everything works.

**2026-12-09, 08:14:38 EET**, WhatsApp, the owner's WhatsApp number:

> "سيبه عادي و حدثه اول ب اول"
> (leave it as it is, and update it first by first)

**2026-12-09, 08:15:11 EET**, WhatsApp, the owner's WhatsApp number:

> "الكلام د للريبو د بس"
> (that applies to this repo only)

**2026-12-09, 18:28:55 EET**, WhatsApp voice note, the owner's WhatsApp number:

> "لو ثلاث مستندات بيسربوا أسرار أو بيسربوا تجارب أو بيسربوا شغل شيلهم طبعا"
> (if the three documents leak secrets, or experiments, or work, remove them of
> course)

## How this repository reads those words

The sentences above are his. What follows is the reading of them that this
repository now works to, and it is a reading, not a quotation:

- Nothing is pushed that he has not ordered. A general permission to keep this
  repository up to date does not authorise new documents, new status pages or new
  write-ups. Each push needs its own order.
- Status documents, experiment notes, failure counts and internal working papers
  do not go into this public tree at all, unless he asks for a specific one.
- Code, tests and the evidence a reader needs to be checked are what this
  repository is for.
- When in doubt, the file stays local and is delivered to him as an attachment
  instead.

## What happened here on 2026-12-09, for the record

Work was pushed to this repository through the day under a reading of the 08:14
message as a standing order to update it as work landed. Among that work were
three status documents that nobody had asked for, recording internal experimental
status and failure counts. He was told the repository is public, read all three,
and asked for their removal. They were removed from the tree in commit `20dd3f4`
and they remain in the history that added them, which was not rewritten. Local
copies are kept outside the tracked tree, ignored by git.

The correction is recorded here so the next agent starts from the rule rather
than from the mistake.

## A test that goes red is evidence, not decoration

A commit that removes a test has to say why in its message. If the reason is that the condition
the test measured no longer holds - the design moved under it, the rule it encoded was replaced
on purpose - then the condition is updated in the same commit and the file stays. Deleting the
file because it is red is not a fix: it takes away the only thing that was reporting the
problem, and the next person reads a green tree.

This is not hypothetical. On 2026-12-26 six reader test files (304 lines) were dropped inside a
merge, and one of them was the only place that named the ledger's bucket arithmetic. The
manifest was the last record that still listed three of them, and regenerating it would have
absorbed the loss silently. Restored in the commit that follows, with the one stale condition
updated against `44afa30a`.
