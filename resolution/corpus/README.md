# Where the corpus was

The vocabulary this resolver reads is supplied separately. It is not part of this
package, and nothing in this form describes it.

`resolve.py` and `tests_resolve.py` both take the directory on the command line:

```bash
python3 resolve.py --corpus-dir /path/to/vocabulary --product autocad --utterance "<a phrase>"
python3 tests_resolve.py --outdir /tmp/results --corpus-dir /path/to/vocabulary
```

Without that path, the resolver refuses with `no_corpus` rather than falling back to
anything built in. That is deliberate: the vocabulary is an oracle for tests and a
development reference, never a runtime source shipped with the code.

The results summarised in `tests/resolution-summary.md` were produced against that
separately supplied vocabulary, before this form was cut.

Nothing in this form quotes the vocabulary. The acceptance cases in
`resolution/tests_resolve.py` write their own vocabulary into a temporary directory
at run time and check the resolver's behaviour against it: the terms are invented,
and the resolver still refuses without a supplied vocabulary directory.
