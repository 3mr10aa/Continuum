# The engine's failing tests, grouped by cause

Written 2026-12-12 on branch `ci/windows-installer`, at commit `9b0b7bd` plus the catalogue fixes in
this commit. Control: the same suite run against the tree at `dc9fcd5`'s parent (before any of this
branch's engine changes) gives the same count, so none of these were introduced here.

    python3 -m pytest tests -q --ignore=tests/test_shell_contract.py

    39 failed, 272 passed

`tests/test_shell_contract.py` cannot be collected at all: it imports `STATE_ALIAS` from
`continuum_mcp.http_api`, which exports `STATE_ALIASES`. It is counted separately and is not in the
39.

## Fixed in this commit (3)

The provider catalogue tests pinned the rev-ten pack: 446 rows, four link states
(`verified_key_link`, `key_route_one_step_short`, `homepage_only`, `no_link`) and a
`counts` object of its own shape. The tree generates its catalogue from
`shell/providers.compile.json` through `shell/tools/gen_providers.py`, and that source carries 147
rows in three states. The tests now assert what the tree generates: 147 rows,
`key_route_verified` 135, `key_route_gated_login` 5, `homepage_only_listed` 7. The unknown-state
test used the old bucket name to stand for a known one, so it was asserting the opposite of its own
name; it now uses the bucket the loader reads.

    tests/test_provider_catalogue.py  6 passed

## Module API drift (6) - not fixed, names are not obvious renames

    tests/test_hub_reader.py        4   imports hub_decision from continuum_mcp.http_api; no such
                                        function exists anywhere in the package
    tests/test_callable_through_chat.py  2  imports FORMATTING_CONTRACT from
                                        continuum_mcp.instructions; no such name exists

There is no candidate in either module that these names are obviously a rename of, so nothing was
guessed. These tests have not run against these modules since they were written.

## Chat and streaming (16) - recorded, not investigated, and possibly a real defect

    tests/test_callable_through_chat.py  10
    tests/test_callable_is_measured.py    6

The four messages seen, quoted:

    list index out of range
    the stream did not end with a done event
    no delta ever reached the client
    a real completion did not make the provider callable

These drive the model-call path. "list index out of range" and "the stream did not end with a done
event" are the shape of a defect in the call path, not of test rot, and they are the reason this
group is recorded rather than dismissed. Whether they need a live provider or a fake whose shape
changed has not been established.

## Key-state vocabulary (2) - recorded

    tests/test_key_lifecycle.py  2  expects key_authenticated where the code says verified

## Singles (12) - recorded, not investigated

    tests/test_arena.py            4
    tests/test_http_api.py         3
    tests/test_http_contract_v2.py 2
    tests/test_one_tool_surface.py 1
    tests/test_automation_words.py 1
    tests/test_autodesk_program.py 1
    tests/test_phase4_contracts.py 1

One failure each, unexamined. `test_phase4_contracts::test_full_suite_no_regressions` fails because
it runs the suite and the suite is not green; it will clear when the groups above do.
