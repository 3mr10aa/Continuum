#!/usr/bin/env bash
# cargo check, and the errors printed in full when it fails.
#
# The step this replaces ended each run in `| tail -60`, so a failed build printed the last sixty
# lines of cargo's output - every one of them a warning - and the `error[E0063]` naming the file,
# the line and the missing field was cut off the end. A log that says "there is an error" and not
# where costs a whole run each time it happens, which is what run 51542678182 cost: the build
# stopped at a compile error whose location was in the part that was thrown away.
#
# Both feature sets are checked: the plain one, and the one the frames are built with. A frame
# hook behind the feature has broken a build before, and a check that only covered the plain
# build would have missed it.
set -o pipefail

# Before the compile: the two geometry modules must not drift field by field. It takes a second
# and it names the struct and the field, where the compiler names only the initializer that broke.
parity() {
  if ! python3 "$(dirname "$0")/struct_parity.py" "$(dirname "$0")/../.."; then
    echo "the two geom.rs files disagree; a struct gained a field the other one does not have."
    return 1
  fi
}

check() {
  local log
  log=$(mktemp)
  if cargo check --locked "$@" --all-targets >"$log" 2>&1; then
    # On success the tail is enough: warnings are not what this step is for.
    tail -5 "$log"
    return 0
  fi
  echo "cargo check${*:+ $*} failed; every error, in full:"
  grep -A8 -E '^error' "$log" || cat "$log"
  return 1
}

parity || exit 1
check || exit 1
check --features frames
