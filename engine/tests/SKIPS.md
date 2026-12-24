# What a green suite does not run

Measured on run 51633835157, commit 821db4804, job `engine-tests` / `pinned`:

    1039 passed, 73 skipped, 1 xfailed, 973 warnings in 214.30s

A green tick over a skipped test is a green tick over a test that never ran. The 73 are
listed here by file and by the thing that is missing, so nobody reads 1039 as "everything
was checked".

| Count | Where | Why it did not run |
|---|---|---|
| 45 | `continuum_mcp/reader/tests/conftest.py` | the corpus is not declared: `CONTINUUM_DRAWINGS_DIR` is not set on the runner, so every test that names a drawing skips by name |
| 2 | `continuum_mcp/reader/tests/conftest.py` | the holdout folder is not declared: `HOLDOUT_DIR` |
| 4 | `tests/test_hatch_fills.py` | 26-3 is not in the repository |
| 4 | `tests/test_facade_numbers_on_the_real_drawing.py` | 26-3 is not in the repository |
| 2 | `tests/test_raw_reference.py` | 26-3 is not in the repository |
| 5 | `tests/test_vendored_rvt.py` | this host has no wheel: the integrity checks run where the wheel ships (Windows) |
| 2 | `tests/test_rvt_reader.py` | no `.rvt` sample: `CONTINUUM_RVT_SAMPLE` |
| 1 | `tests/test_rvt_contract.py` | `/workspace/rvt-samples/rac2014.rvt` is not on this machine |
| 2 | `tests/test_web_search_backend.py` | the `web` extra (ddgs) is not installed |
| 2 | `tests/test_solid_tool.py` | the geometry kernel is not installed here |
| 1 | `tests/test_solid.py` | the geometry kernel is not installed here |
| 1 | `tests/test_http_api.py` | covered by `ApiTests`; this class only adds the body-cap cases |
| 1 | `tests/test_geometry_route.py` | needs a drawing that is not on the runner |
| 1 | `tests/test_chat_attachment_lifetime.py` | needs a drawing that is not on the runner |

**The number that matters: 57 of the 73 need one of his drawings and the runner has none.**
So the suite that reads green on CI proves the code that does not touch a drawing, and the
reader's own reading of a real file is exercised only on a machine that has the corpus. The
gate in `build-windows.yml` is what covers that on the Windows runner, with its own drawings
and its own frames - and its 8 of 10 cases are files whose declared expectation is "no walls".
