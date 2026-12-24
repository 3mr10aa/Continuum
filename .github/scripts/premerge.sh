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
say() { printf '%s\n' "$*"; }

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

# 3. The shell compiles. It cannot run here when the toolchain is not installed, and that is said
#    in full rather than skipped quietly: the CI check job is then the only compile evidence.
if command -v cargo >/dev/null 2>&1; then
  if ( cd shell-slint && cargo check --locked --all-targets >/tmp/premerge-cargo.txt 2>&1 ); then
    say "cargo check: finished ($(grep -c '^warning' /tmp/premerge-cargo.txt) warning lines)"
  else
    say "FAIL: cargo check is red:"
    grep -E '^(error|error\[)' /tmp/premerge-cargo.txt | head -10 | sed 's/^/    /'
    fail=1
  fi
else
  say "cargo check: NOT RUN - no cargo in this environment. The CI check job is the only compile evidence."
fi

if [ "$fail" -ne 0 ]; then
  say "premerge: REFUSED - do not push this tree."
  exit 1
fi
say "premerge: the checks above passed on $(git rev-parse --short HEAD) ($(git rev-parse --abbrev-ref HEAD))"
