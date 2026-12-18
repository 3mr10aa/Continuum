# Tests and coverage - baseline versus after section 3

## Commands

    cd engine
    python3 -m pytest -q tests

Platform: Linux x86_64, Python 3.10.12, pytest 9.2.0 (the project pins `pytest>=8,<9`; 9.2.0 is
outside that range and this is a deviation to record, not a result to trust blindly).

## Baseline, unmodified `8560b0c`

    18 failed, 503 passed, 4 skipped        (525 tests, 103.5s)

The failures are the floor, not a regression: `engine/tests/BASELINE.md` records 29 failures at
`f2a7344` on 17 December, and the tree has moved since. One of the 18
(`test_code_mode.py::test_a_tool_that_registers_itself_is_in_the_catalogue_with_no_edit`) fails
only in full-suite order and passes when its file runs alone - the order dependence `conftest.py`
warns about.

## After the section-3 fixes

    17 failed, 523 passed, 4 skipped        (544 tests, 107.8s)

## After the approval, tool-loop, section-2 and section-4 work

    568 passed, 6 skipped, 0 failed         (574 tests, 107.2s)

The six skips are named: 4 pre-existing, and 2 in `test_web_search_backend.py` because `ddgs`
(the `web` extra) is not installed in this environment.

- the 19 new tests pass;
- the order-dependent catalogue test now passes, because the registry is shared and keyed rather
  than rebuilt per caller;
- the other 17 failures are the same tests, name for name, as the baseline.

## The new tests, and that they fail without the fix

Restoring the six changed files to `8560b0c` and rerunning the five new files:

    14 failed, 5 passed

| file | tests | fails without the fix |
|---|---|---|
| `test_question_templates.py` | 3 | 2 (the sweep finds `{n}`; the real call renders it) |
| `test_registry_single_build.py` | 2 | 2 |
| `test_permission_scope.py` | 5 | 3 |
| `test_model_health_lock.py` | 2 | 2 |
| `test_read_paths_do_not_write.py` | 7 | 5 |

Later work added `test_run_approval.py` (6), `test_shared_recognition.py` (2),
`test_data_files.py` (6), `test_http_bounds.py` (2), `test_repeated_span_cut.py` (8),
`test_concurrency_edges.py` (3) and `test_drawing_attachments.py` (3). Of those, the ones that
would fail on 8560b0c: all of `test_run_approval` (the function does not exist there), the
identity test in `test_shared_recognition` (the patterns were copies), `test_http_bounds`
(chunked bodies and the unbounded chain), and `test_drawing_attachments` (a dxf was set aside).
`test_data_files` and `test_repeated_span_cut` pass on 8560b0c: they are the verification the
review asked for, not a fix.

The five that pass both ways are the guards: "the sweep has questions to check", "a project
sentence still grants", "an enable sentence is refused on revoke", "a legacy key still answers
and is not rewritten", "a writable workspace still audits". A test that cannot fail is not a
test, and these are here to catch the fix being over-applied.

## Where coverage is still missing

`security/keystore.py` now has read-path tests but no test for a locked OS store;
`knowledge/hybrid.py` (308 lines), `voice.py` (463), `core_geometry.py`, `solid.py`,
`agent/orchestrator.py` and `web/fetch.py` have no direct tests in this tree beyond the suites
listed above. No coverage tool was run, so no percentage is quoted: a number nobody measured is
worse than no number.
