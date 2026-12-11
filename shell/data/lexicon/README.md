Voice engine: domain correction data
Two data files and the matching spec they assume. Written 2026-12-11.

Why data, not code
The recogniser produces the sentence; this pass fixes the vocabulary. It takes text in and gives text out, so it can be tested against the harness references without touching the recogniser, and it can be edited by hand after every failed sentence. Nothing here is model weights.

Files
1. domain-terms.tsv
   Columns: id, canonical, script, category, variants (semicolon separated), confidence, note.
   script=latin means the canonical output is the Latin term (AutoCAD, Revit, BOQ). script=arabic means the canonical output is Arabic (خرسانة, روبير).
   confidence: high = settled; med = common Egyptian pronunciation, spelling varies; low = a guess, verify with Amr before trusting it.
2. arabised-map.tsv
   Columns: arabised_form, canonical, category, confidence, source.
   This is the direct lookup used first: the Arabic-script spelling as it comes out of a recogniser, mapped to the term. source=lexicon means the form was written from standard Egyptian pronunciation, not observed in output. Append forms actually seen in harness output with source=harness and the date. Never delete a row; add a better one.
3. This file.

Matching order (deterministic, implementable in Rust in a few dozen lines)
 0. Normalise first, exactly as the scoring pipeline does: strip harakat U+064B to U+0652 and U+0670, strip tatweel U+0640, fold alef/hamza forms to ا, ى to ي, ة to ه, strip punctuation. Compare only normalised text.
 1. Phrase pass: sort all variants by token count, longest first, and match multiword terms (cut and fill, restore point, retaining wall) before single tokens.
 2. Exact pass: single token found in arabised-map.tsv, or equal to a Latin canonical, gets replaced when confidence is not low.
 3. Fuzzy pass: compute a phonetic key for the token and for each candidate variant, then allow edit distance 1 for keys of 3 to 5 characters, 2 for 6 to 9, 3 for 10 or more. Require the first consonant of both keys to match, which kills most false positives. Low-confidence rows need distance 0.
 4. Replace with the canonical form, keep the original in the log, and record which rule fired.
 5. Token count must not change except for phrase merges and splits, so that before-and-after WER stays comparable.

Phonetic key (fold before comparing)
  ق ك -> k ; ث س ص -> s ; ذ ز ظ -> z ; ط ت -> t ; ض د -> d ; ح ه -> h ; خ غ -> k ; ع ء -> a ; ش -> sh ; ج -> g ; چ -> g ; ڤ ف -> f ; ب پ -> b ; ي ى -> i ; و -> u ; long vowels dropped, doubled letters collapsed.
  Latin side: lowercase, drop vowels, fold c/k/q to k, ph to f, x to ks, double letters collapsed. This is what lets "اوتوكاد", "اتوكاد" and "AutoCAD" meet.

Evaluation against the harness references (the only number that counts)
 a. Term recall: of the domain terms actually spoken in the references, how many come out in canonical form.
 b. False positives: of the ordinary Arabic words in the references, how many were wrongly replaced. Over-correction is the failure mode of this approach and it must be reported next to recall.
 c. Sentence WER before and after the pass, on the same references that produced turbo at 30.2 and 27.3.
 d. Break it down by the confidence column and by category, so a bad category can be switched off.
Keep the substitution log for every run; without it a WER improvement cannot be attributed to anything.

Executed control, 2026-12-11 (reported by the parallel implementation, not reproduced in this workspace)
The correction pass was run against Amr's actual turbo transcript and made zero substitutions. That is the false-positive control executed rather than described: on ordinary Egyptian speech these files leave the sentence alone. Whoever owns the implementation should re-run this control after every lexicon change, and record the substitution count next to the WER, because a pass that starts firing on ordinary words is worse than no pass.

Known limits
- It cannot fix word order, grammar, or a dropped clause. Wrong words in a complete sentence, yes.
- Moonshine-ar has no Latin tokens in its vocabulary at all (32,768 tokens, zero Latin), so for that model every English term must come through this map or it is lost. That makes the pass mandatory there, not optional.
- Ordinary Arabic words that sound like terms will be over-corrected; the confidence column and the first-consonant rule exist to limit that, not to eliminate it.
- The variants were written from standard Egyptian pronunciation of the Latin terms, not harvested from his audio, except where a row says source=harness. Treat the med and low rows as hypotheses to test.

Status
These files are data only. A working implementation exists in the parallel line and adopts them as its lexicon and map; this workspace has not measured a gain. The cheapest experiment in this line is to apply the pass to the harness transcripts and report a, b and c.
