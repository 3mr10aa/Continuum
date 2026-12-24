#!/bin/sh
# One bundle of the current tip, proved before it is handed over.
#
#   sh bundle.sh                                  # bundle HEAD
#   BUNDLE_REQUIRE_ANCESTOR=<sha> sh bundle.sh    # ... and refuse if that commit is not in it
#   BUNDLE_OUT=<path> sh bundle.sh                # ... and write it somewhere else
#
# This file used to carry four guards of its own while ci/bundle.sh carried six, and two scripts
# that both make a bundle are two roads: whoever takes the shorter one gets a bundle with fewer
# guards and no way to know it. So the guards live in one place now - ci/bundle.sh, which has all
# ten - and this file is the name people already type. Nothing was deleted: every guard that was
# here is in there, including the two this one had and the other did not (a zombie process is not
# a live git writer, and a bundle is fscked again after it is cloned back).
#
# What ci/bundle.sh refuses, in order: an automatic gc in this tree, a store that does not fsck,
# another live git process writing beside it, uncommitted files, a manifest that disagrees with
# the tree, drawing suite results that do not hold up, a bundle that does not carry the tip it was
# asked for, an ancestor that is not inside it, and a bundle that does not fsck when cloned back.
set -e
REPO=$(cd "$(dirname "$0")" && pwd)
SHORT=$(git -C "$REPO" rev-parse --short=8 HEAD)
OUT=${BUNDLE_OUT:-/downloads/rvt/rvt-main-$SHORT.bundle}

if [ -n "$BUNDLE_REQUIRE_ANCESTOR" ]; then
    exec "$REPO/ci/bundle.sh" HEAD "$OUT" --require-ancestor "$BUNDLE_REQUIRE_ANCESTOR"
fi
exec "$REPO/ci/bundle.sh" HEAD "$OUT"
