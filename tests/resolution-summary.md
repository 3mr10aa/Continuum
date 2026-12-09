# The resolution layer, in this form

17 acceptance cases, 17 pass, run 2026-12-09.

The cases write their own vocabulary into a temporary directory and check the
resolver's behaviour against it: an exact English name, an Arabic term with and
without the article, a term inside a sentence, a phrase match, a near miss, the
refusals (`no_match`, `ambiguous`, `no_corpus`, `pattern_unknown`, `unsourced_term`,
`gulf_no_sourced_vocabulary`, `term_misleads`, `empty`), and the console warning on
a dialog-only command. Nothing in the file quotes the separately supplied vocabulary.

What was measured on 2026-12-07, and stays outside this form: 13 acceptance cases
against that supplied vocabulary, 13 pass. The case-by-case artefact of that run
(each utterance, its expected answer, its actual answer, the confidence and the
source URL) quotes the vocabulary, so it is not part of this repository. It was in
the full form's `05-artifacts/resolution/results.json`, on the machine that held
the vocabulary.

What can be checked here without any vocabulary: the rules the resolver applies are
in `resolution/resolve.py`, its refusal codes are named in `resolution/corpus/README.md`,
and `python3 resolution/tests_resolve.py --outdir <path>` runs the 17 cases and writes
`results.json` with every case, its expectation and what the resolver actually returned.
