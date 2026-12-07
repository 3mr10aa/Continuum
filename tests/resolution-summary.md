# The resolution layer, in this form

13 acceptance cases, 13 pass, run 2026-12-07 against the vocabulary supplied
separately (see `../../04-resolution/corpus/README.md`).

The case-by-case artefact - each utterance, its expected answer, its actual answer,
the confidence and the source URL - is not part of this form. Every one of those
rows quotes the vocabulary, and the vocabulary does not travel. It sits in
`05-artifacts/resolution/results.json` in the full form, which stays on the machine
that holds the vocabulary.

What can be checked here without it: the rules the resolver applies are in
`04-resolution/resolve.py`, its refusal codes are named in the README, and running
`tests_resolve.py --corpus-dir <path>` against any vocabulary reproduces the suite
and writes the full artefact.
