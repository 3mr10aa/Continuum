# Where the corpus was

The vocabulary this resolver reads is supplied separately. It is not part of this
package, and nothing in this form describes it.

`resolve.py` and `tests_resolve.py` both take the directory on the command line:

```bash
python3 resolve.py --corpus-dir /path/to/vocabulary --product autocad --utterance "قياس المسافة"
python3 tests_resolve.py --outdir /tmp/results --corpus-dir /path/to/vocabulary
```

Without that path, the resolver refuses with `no_corpus` rather than falling back to
anything built in. That is deliberate: the vocabulary is an oracle for tests and a
development reference, never a runtime source shipped with the code.

The results in `05-artifacts/resolution/results.json` were produced against that
separately supplied vocabulary, before this form was cut.

One thing in this form does quote a handful of terms: the thirteen acceptance
cases in `04-resolution/tests_resolve.py`, each an utterance and the command it
must resolve to. Those are the tests, not the vocabulary, and they are the only
vocabulary-shaped text here.
