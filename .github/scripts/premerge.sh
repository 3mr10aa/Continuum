#!/usr/bin/env bash
# The gate before a merge, not after it.
#
# Two runs were lost on two mechanical things in one day: a version number that disagreed in one
# of three files, and two test files a merge brought in that the manifest did not list. Both were
# caught by CI twenty minutes into a Windows build, and both take ten seconds here. Run this on
# the tree that will be pushed - after the merge, before the push - and it refuses by name.
#
# It runs what it can and says what it could not: a check that did not run is never reported as
# one that passed.
set -u
cd "$(dirname "$0")/../.." || exit 2

fail=0
skipped=0
say() { printf '%s\n' "$*"; }

# This script now runs in CI as well as on a laptop, and the word that skips the compile is a
# laptop word: the check job has a toolchain, so nothing there may be skipped. A gate that
# skips itself in the one place it runs is the gate that never ran.
if [ "${CI:-}" = "true" ] && [ "${CARGO_CHECK:-}" = "skip" ]; then
  say "FAIL: CARGO_CHECK=skip in CI - this job has cargo, so there is nothing to skip."
  fail=1
fi

# 1. One product carries one version: the three files the build compares.
slint=$(grep -m1 '^version' shell-slint/Cargo.toml 2>/dev/null | sed 's/.*"\(.*\)".*/\1/')
shell=$(grep -m1 '^version' shell/Cargo.toml 2>/dev/null | sed 's/.*"\(.*\)".*/\1/')
engine=$(tr -d '[:space:]' < engine/version.txt 2>/dev/null)
say "versions: shell-slint/Cargo.toml=$slint shell/Cargo.toml=$shell engine/version.txt=$engine"
if [ -z "$slint" ] || [ -z "$shell" ] || [ -z "$engine" ]; then
  say "FAIL: one of the three version files has no version at all"
  fail=1
elif [ "$slint" != "$shell" ] || [ "$slint" != "$engine" ]; then
  say "FAIL: one product carries one version, and these disagree"
  fail=1
fi

# 2. The manifest lists the tree: a merge that adds a file and not its line is red in CI.
if python3 native/tools/make-manifest.py --check-manifest >/tmp/premerge-manifest.txt 2>&1; then
  say "manifest: $(tail -1 /tmp/premerge-manifest.txt)"
else
  say "FAIL: the manifest and the tree disagree:"
  sed 's/^/    /' /tmp/premerge-manifest.txt | tail -20
  say "    fix: python3 native/tools/make-manifest.py --manifest && python3 native/tools/make-manifest.py --sums"
  fail=1
fi

# 3. The shell compiles. A tree that touches .rs and cannot be compiled here is NOT ready: on 24
#    December a branch reached this check with six `Opening` initializers missing two fields, said
#    "cargo check: NOT RUN", and was pushed - the CI check job failed ten minutes later and the
#    whole windows job was skipped. So "could not check" is a refusal by default, and skipping it
#    takes a word: CARGO_CHECK=skip. A check that did not run is not a check that passed.
if command -v cargo >/dev/null 2>&1; then
  if ( cd shell-slint && cargo check --locked --all-targets >/tmp/premerge-cargo.txt 2>&1 ); then
    say "cargo check: finished ($(grep -c '^warning' /tmp/premerge-cargo.txt) warning lines)"
  else
    say "FAIL: cargo check is red:"
    grep -E '^(error|error\[)' /tmp/premerge-cargo.txt | head -10 | sed 's/^/    /'
    fail=1
  fi
elif [ "${CARGO_CHECK:-}" = "skip" ]; then
  say "cargo check: SKIPPED on purpose (CARGO_CHECK=skip). The CI check job is the only compile evidence, and this tree is not proved to compile."
  skipped=1
else
  say "FAIL: cargo check: NOT RUN - no cargo in this environment, so nothing here proves this tree compiles."
  say "    A tree that touches .rs is not ready until it has been compiled. Run this where cargo is,"
  say "    or say CARGO_CHECK=skip out loud and accept that the CI check job is the only evidence."
  fail=1
fi

# 4. The engine's own suite. What missed the tool that landed on 25 December: a branch added
#    draw.rectangle, the declarations that count it and classify it did not move, and the tree
#    went to main red at 04:44 while versions, manifest and a compile were all green. Those
#    three say nothing about behaviour. Skipping this takes a word, and a skip is not a pass.
if command -v python3 >/dev/null 2>&1 && ( cd engine && python3 -c "import pytest" >/dev/null 2>&1 ); then
  if ( cd engine && python3 -m pytest -q -rsf tests continuum_mcp/reader/tests >/tmp/premerge-pytest.txt 2>&1 ); then
    say "pytest: $(grep -Eo '[0-9]+ passed[^=]*' /tmp/premerge-pytest.txt | tail -1 || echo 'finished')"
  else
    say "FAIL: the engine suite is red:"
    reasons=$(grep -E '^(FAILED|ERROR) |^(FAILED|ERROR):|^tests/.*: (AssertionError|Error)' /tmp/premerge-pytest.txt | head -12)
    if [ -n "$reasons" ]; then
      printf '%s\n' "$reasons" | sed 's/^/    /'
    else
      # Run 52972125549: the gate went red in five seconds and printed no reason at all - pytest
      # had exited non-zero without a line this grep knows (a conftest that would not import, an
      # internal error, a usage error). A refusal with no reason is the silent failure this whole
      # script exists to stop, so when nothing matches, the tail of the log IS the reason.
      say "    (no FAILED or ERROR line - the last 30 lines of the log are the reason)"
      tail -30 /tmp/premerge-pytest.txt | sed 's/^/    /'
    fi
    say "    the whole log: /tmp/premerge-pytest.txt"
    fail=1
  fi
elif [ "${PYTEST:-}" = "skip" ]; then
  say "pytest: SKIPPED on purpose (PYTEST=skip). The CI engine-tests job is the only evidence that this tree behaves."
  skipped=1
else
  say "FAIL: pytest: NOT RUN - no pytest in this environment, so nothing here proves this tree behaves."
  say "    Run this where the engine's requirements are installed, or say PYTEST=skip out loud."
  fail=1
fi

if [ "$fail" -ne 0 ]; then
  say "premerge: REFUSED - do not push this tree."
  exit 1
fi
# Exit 0 means "ran and passed". A skipped compile is neither: the other checks passed and this
# tree is not proved to build, and a green line over that is the number that reads as a verdict
# when it is only the absence of one. Exit 3 is that state, and it is not 0.
if [ "${skipped:-0}" -ne 0 ]; then
  say "NOT VERIFIED: a check was skipped on purpose - the checks that ran passed, and this tree is not proved."
  say "premerge: NOT VERIFIED on $(git rev-parse --short HEAD) ($(git rev-parse --abbrev-ref HEAD)) - exit 3, not a pass."
  exit 3
fi
say "premerge: the checks above passed on $(git rev-parse --short HEAD) ($(git rev-parse --abbrev-ref HEAD))"
