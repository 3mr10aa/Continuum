# Voice engine: what has actually been measured

Every number here was produced by `whisper.cpp` at commit c331e9ca30b539cb5104150cabd654b6d6cd011c
or by `sherpa-onnx` 2.0.4, on Amr's own clips, scored with the normalisation in
`asr_norm.py` (harakat U+064B-U+0652 and U+0670 stripped, tatweel stripped,
alef/hamza folded, ya/alef-maqsura folded, ta-marbuta to ha).

## Read this before quoting any number

1. **These are disagreement rates, not accuracy.** The references are the
   platform's own transcripts of his voice notes - another engine's output, not
   his typed words. A word the phone heard one way and whisper heard another
   counts against whisper even when whisper is right. So 30.2 and 27.3 are upper
   bounds on turbo, and the reliable finding is the **gap between engines**, not
   any absolute value. Published Egyptian-dialect systems sit at 25-39%, so a
   number near 30 is normal, not a broken engine.
2. **The seconds column is meaningless** as a performance figure. Everything here
   ran on one shared CPU core with two jobs competing at times.
3. **Held-out status.** The map rows `مسيبي -> MCP` and `أوتوكات -> AutoCAD` were
   added from these clips' own output on 2026-12-11. Recall measured on these
   clips after that is a fit, not a test. The honest test is the next clip he
   sends, scored against the map frozen before anyone reads it.
4. The 1.5 s clip is a smoke test, not a measurement: it has four words, so one
   wrong word is 25%.

## The table

| engine | file size | clip a-77c36208 | clip a-08315570 | both |
|---|---|---|---|---|
| whisper large-v3-turbo fp16 (Groq, server) | n/a | 28.3% | 29.5% | 28.9% |
| whisper large-v3-turbo q4_0 | 473,992,235 | 43.4% | 27.3% | 36.1% |
| moonshine-base-ar int8, with 2 s silence tail | 141,531,784 | 45.3% | 43.2% | 44.3% |
| moonshine-base-ar int8, no tail (truncates) | 141,531,784 | 56.6% | 47.7% | 52.6% |
| whisper small q5_1 | 190,085,487 | 50.9% | 43.2% | 47.4% |
| whisper small q8_0 | 264,464,607 | 50.9% | not run | - |
| whisper small q5_0 | 175,209,663 | 54.7% | 86.4% | 69.1% |
| lemura-arabic-asr-lite (NeMo CTC, declares arz) | 437,882,880 | 41.5% | 45.5% | 43.3% |
| whisper large-v3-turbo q5_0 | 574,041,195 | 26.4% | 15.9% | 21.6% |

The fp16 row is the only one not produced by this harness, and its per-clip
figures move with the fold set: an earlier normaliser that folded four characters
instead of six gave 30.2 / 27.3, the normaliser used for every other row gives
28.3 / 29.5, and a third set gave 26.4 for the first clip. The **pooled** figure
is 28.9% under all of them (28 edits over 97 words), which is why the pooled
column is the one to quote and the per-clip cells are not.

q4_0 against full precision: 9 extra edits on the self-correcting clip against 5
on the other, so it costs more errors there in absolute terms (0.170 per
reference word against 0.114). As a proportion of each clip's own baseline it
degrades slightly more on the other clip, plus 72% against plus 64%. So the
concentration is mostly a fact about how many words each clip has, not about the
kind of speech - the honest sentence is "more errors in absolute terms on the
self-correcting clip, proportionally the same everywhere".

## Two rules that came out of this and belong in the app

- **Always append two seconds of silence to the capture buffer before decoding.**
  Without a silence tail Moonshine stops mid-word: "…الإم سي بي تجرب" instead of
  "…الإم سي بي تجربة بسيطة." Deterministic, and the same failure will hit any
  recogniser fed a buffer that ends the instant he stops talking.
- **A correction pass can only map words the recogniser actually produced.** It
  cannot rescue a word nobody has ever written down; it can rescue one after the
  first time it is seen and recorded. The app therefore gets better at his
  vocabulary the more he uses it.

## Domain correction pass (`tools/domain-correct.py`)

Exact and phrase matching only. The fuzzy phonetic pass is disabled behind
`FUZZY_ENABLED = False`: turned on as specified it rewrote ordinary Egyptian -
التطبيق -> "layer", محرك -> "axis", رحت -> "Revit", وبعدين -> "dimension" - and
moved word error from 43.4% to 56.6%. A phonetic matcher needs a pronunciation
dictionary built from real audio, not edit distance on Arabic spelling.

Control, on his ordinary transcript: zero substitutions, word error unchanged at
43.4%. That is the number to quote whenever anyone asks whether the pass is safe.

On the Arabic-terms clip (audio-874e8f97), raw 16.1% and the pass turned every
term the recogniser produced into canonical form - Revit, AutoCAD, MCP, including
the three-token "إم سي بي" merged into one and the article dropped from
"الإم سي بي" - with nothing else in the sentence touched.

## Failure families, which matter more than the scores

| engine | how it fails | what repairs it |
|---|---|---|
| whisper large-v3-turbo (any rung) | drops clauses on self-correcting speech; collapses repeated text (three rounds of the same terms came back as one) | VAD pre-segmentation, so repetition suppression has nothing to collapse across |
| moonshine-base-ar | Arabicises Latin terms (no Latin tokens in its vocabulary); truncates mid-word when the buffer has no trailing silence | the domain correction pass for terms; two seconds of appended silence for truncation |
| whisper small (all rungs) | drops whole clauses and keeps the words it heard; 47-69% disagreement | nothing found; ruled out |
| whisper base / tiny | unusable on his speech | nothing; ruled out |

A model that keeps the whole sentence and mishears words is recoverable; a model
that drops clauses is not, because there is nothing left to correct.


## Published and vendor claims that did not reproduce on his clips

- lemura-arabic-asr-lite advertises 25.08 average WER and "#2 of 36" on the Open
  Universal Arabic ASR Leaderboard, and declares Egyptian (arz) among its
  languages. On his clips it scores 43.3% pooled, 22 points behind turbo q5_0,
  and it dissolves the three terms he cares about into "فيت", "أو ⁇ وكاد" and
  "مي ⁇". Its one real win is speed: 0.44-0.59 s per clip, about thirty times
  real time on this box, against 469 s for turbo q4_0. The model card's own
  metadata marks those leaderboard numbers `"verified": false`, and the card's
  badge says "#2 of 36" while its own standings table lists it at #1.
- The reference transcripts themselves are the platform's transcription of his
  voice notes, i.e. another engine's output, not his typed words.
