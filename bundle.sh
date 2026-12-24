#!/bin/sh
# One bundle of the current tip, proved before it is handed over.
#
#   sh bundle.sh                    # bundle HEAD
#   BUNDLE_REQUIRE_ANCESTOR=<sha> sh bundle.sh   # ... and refuse if that commit is not in it
#
# Four guards, and each one is here because it failed once on this line:
#
# 1. `gc.auto 0` and `gc.autoDetach false` first. `gc --auto` starts in the background after
#    a fetch or a merge and repacks while something else reads the object store; that showed
#    up as "pack-....pack is not a GIT packfile" twice and a segfault from `git fsck --full`
#    on a healthy tree. The answer is the setting, not a repair.
# 2. `git fsck --full` before the bundle is written, not after.
# 3. No other git process running: a bundle written while something else holds the object
#    store can be complete and still not be the tree anyone reviewed.
# 4. `BUNDLE_REQUIRE_ANCESTOR`: the commit the previous bundle was made from must be an
#    ancestor of this one, so a bundle cannot silently arrive without the work it replaces.
#    A bundle that supersedes another says so by containing it.
set -e
REPO=$(cd "$(dirname "$0")" && pwd)
cd "$REPO"
git config gc.auto 0
git config gc.autoDetach false

TIP=$(git rev-parse HEAD)
SHORT=$(git rev-parse --short=8 HEAD)
OUT=${BUNDLE_OUT:-/downloads/rvt/rvt-main-$SHORT.bundle}

if [ -n "$BUNDLE_REQUIRE_ANCESTOR" ]; then
    if ! git merge-base --is-ancestor "$BUNDLE_REQUIRE_ANCESTOR" "$TIP"; then
        echo "refused: $BUNDLE_REQUIRE_ANCESTOR is not an ancestor of $TIP" >&2
        echo "this bundle would arrive without the work it is meant to replace" >&2
        exit 2
    fi
    echo "ancestor $BUNDLE_REQUIRE_ANCESTOR is in this history"
fi

# A zombie is not a git process: it is dead and waiting to be reaped, and it cannot write to
# the object store. It is excluded by state, because a dead process blocked this archive once
# and the guard is meant to stop live writers, not names in a process table.
live_git() {
    for pid in $(pgrep -x git 2>/dev/null); do
        state=$(ps -o stat= -p "$pid" 2>/dev/null | cut -c1)
        if [ -n "$state" ] && [ "$state" != "Z" ]; then
            return 0
        fi
    done
    return 1
}

if live_git; then
    echo "refused: another git process is running; a bundle written beside it is not reviewable" >&2
    exit 3
fi

git fsck --full --no-progress
git bundle create "$OUT" main HEAD
echo "tip      $TIP"
echo "commits  $(git rev-list --count HEAD)"
echo "size     $(stat -c %s "$OUT") bytes"
sha256sum "$OUT"
git bundle verify "$OUT"
CLONE=$(mktemp -d)/repo
git clone "$OUT" "$CLONE" >/dev/null 2>&1
( cd "$CLONE" && git fsck --full --no-progress \
  && echo "clone fsck rc=0" && echo "clone HEAD $(git rev-parse HEAD)" \
  && echo "clone commits $(git rev-list --count HEAD)" )
