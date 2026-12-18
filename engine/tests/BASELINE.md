# Test baseline: 29 failures, and they are the floor, not a regression

Measured on 2026-12-17 at commit f2a7344 (branch `next/0.4.2-fixes`):

    python3 -m pytest engine/tests -q
    29 failed, 415 passed, 2 skipped

They pre-date today's work. Verified by stashing the working tree and rerunning the three
files that hold them:

    python3 -m pytest engine/tests/test_http_api.py engine/tests/test_provider_catalogue.py \
        engine/tests/test_provider_models.py -q
    8 failed, 19 passed, 1 skipped     # with the changes
    8 failed, 19 passed, 1 skipped     # with the changes stashed

Same eight, same names, both ways. A run that shows 29 red is at the floor. A run that shows
30 is a regression and should be treated as one.

The ones examined so far: `ArenaSettings() takes no arguments`
(orchestration/arena.py:258) in the arena tests, and the provider catalogue and model-cache
tests. Not fixed, not claimed to be.
