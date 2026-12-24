#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A bundle with its guards, because a bundle made by hand is a bundle with no guards.
#
# Every guard here was written after a failure on 24 December 2026, not before:
#   * `gc --auto` started in the background after a fetch and repacked while a bundle was being
#     read: `error: pack-....pack is not a GIT packfile` twice, and a segfault out of `git fsck`.
#     The repository was never broken; a background process was writing while another read.
#   * a bundle was sent whose tree had already moved, so the receiving side had to re-fetch.
#     The tip and the required ancestor are printed, and the ancestor is checked in the bundle.
#
# Usage:
#   ci/bundle.sh <branch-or-rev> <output-prefix> [--part-bytes N] [--require-ancestor <sha>]
#
# Output: the parts, their sha256 and md5, the combined sha256, and the tip the bundle carries -
# after re-cloning the bundle and reading the tip out of the clone.
set -euo pipefail

branch="${1:?the branch or revision to bundle}"
prefix="${2:?an output prefix, e.g. /downloads/reader/wip/universal-reader}"
part_bytes=11000000
require_ancestor=""
shift 2
while [ $# -gt 0 ]; do
  case "$1" in
    --part-bytes) part_bytes="$2"; shift 2 ;;
    --require-ancestor) require_ancestor="$2"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

# Guard 1: no automatic repack, and no detached gc, in this tree.
git config gc.auto 0
git config gc.autoDetach false

# Guard 2: the object store is sound before anything is written from it.
if ! git fsck --full >/tmp/bundle-fsck.log 2>&1; then
  echo "refusing to bundle: git fsck --full is not clean" >&2
  sed -n 1,20p /tmp/bundle-fsck.log >&2
  exit 3
fi

# Guard 3: no other git process is writing in this tree while the bundle is read.
# Only a process actually named git counts: matching the whole command line found this script's
# own text the first time it was run, and a guard that fires on itself is a guard that gets
# commented out.
running=""
for pid in $(pgrep -x git 2>/dev/null || true); do
  # A zombie is not a git process: it is dead and waiting to be reaped, and it cannot write to
  # the object store. It is excluded by state, because a dead process blocked this archive once
  # and the guard is meant to stop live writers, not names in a process table.
  state="$(ps -o stat= -p "$pid" 2>/dev/null | cut -c1)"
  if [ -n "$state" ] && [ "$state" = "Z" ]; then
    continue
  fi
  cmd="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)"
  case "$cmd" in
    *" gc"*|*" repack"*|*" fetch"*|*" merge"*) running="$running $pid:$cmd" ;;
  esac
done
if [ -n "$running" ]; then
  echo "refusing to bundle: a git process is running (gc/repack/fetch/merge):$running" >&2
  exit 4
fi

tip="$(git rev-parse "$branch")"
echo "tip      $tip $(git log -1 --format=%s "$branch")"
echo "branch   $(git rev-parse --abbrev-ref HEAD) at $(git rev-parse --short HEAD)"
dirty="$(git status --porcelain | wc -l)"
echo "dirty    $dirty files"
if [ "$dirty" != "0" ]; then
  # A bundle carries commits, not a working tree: a tree with changes in it ships something
  # other than what was tested, and the receiving side cannot tell. Commit, then bundle.
  echo "refusing to bundle: $dirty uncommitted files in the tree" >&2
  git status --porcelain >&2
  exit 8
fi

# Guard 5: the manifest is a number that describes the tree, so it is read out of the tree here
# and not remembered from the last time somebody ran it. On 24 December a branch arrived with 26
# files the manifest did not list, and the job that checks it went red on every push after that -
# red not because the code was wrong but because regenerating the manifest was a step a person
# had to remember. A bundle cannot be made from a tree whose manifest disagrees with it, and a
# python that is missing refuses here instead of passing: a check that did not run is not a check.
if ! python3 native/tools/make-manifest.py --check-manifest >/tmp/bundle-manifest.log 2>&1; then
  echo "refusing to bundle: the manifest and the tree disagree" >&2
  sed -n 1,20p /tmp/bundle-manifest.log >&2
  echo "run: python3 native/tools/make-manifest.py --manifest && python3 native/tools/make-manifest.py --sums, then commit, then bundle" >&2
  exit 9
fi
echo "manifest $(tail -1 /tmp/bundle-manifest.log)"

# Guard 6: the drawing suite ran somewhere that has the drawings, and the proof travels with the
# bundle. The CI has none of Amr's drawings - 44 of the reader's tests skip there on every push
# and the job reads green - so a green CI is not evidence that a drawing was ever opened. This
# guard does not run the suite: it refuses a bundle that does not carry the table of what the
# suite did, measured on the commit being sent. A table from another commit is a memory.
if ! python3 ci/drawing-results.py --check --expect-sha "$tip" >/tmp/bundle-drawings.log 2>&1; then
  echo "refusing to bundle: the drawing suite results do not hold up" >&2
  sed -n 1,20p /tmp/bundle-drawings.log >&2
  echo "run: python3 ci/drawing-results.py (on the machine that has the drawings), then commit ci/drawings/suite-results.json" >&2
  exit 10
fi
echo "$(tail -1 /tmp/bundle-drawings.log)"

rm -f "${prefix}.bundle" "${prefix}".bundle.part-*
git bundle create "${prefix}.bundle" "$branch" >/tmp/bundle-create.log 2>&1 || {
  echo "git bundle create failed" >&2; sed -n 1,20p /tmp/bundle-create.log >&2; exit 5; }

# Guard 4: the bundle carries the tip it was asked for, and the ancestor the receiving side
# already has - a bundle whose history starts after that ancestor cannot be applied on top of it.
clone="$(mktemp -d)"
trap 'rm -rf "$clone"' EXIT
git clone -q -b "$(git rev-parse --abbrev-ref "$branch" 2>/dev/null || echo "$branch")" \
    "${prefix}.bundle" "$clone" 2>/dev/null || git clone -q "${prefix}.bundle" "$clone"
if ! git -C "$clone" fsck --full --no-progress >/tmp/bundle-clone-fsck.log 2>&1; then
  echo "refusing to send: the bundle does not fsck clean when it is cloned back" >&2
  sed -n 1,20p /tmp/bundle-clone-fsck.log >&2
  exit 11
fi
echo "clone fsck rc=0"
got="$(git -C "$clone" rev-parse HEAD)"
if [ "$got" != "$tip" ]; then
  echo "refusing to send: the bundle carries $got, not $tip" >&2
  exit 6
fi
if [ -n "$require_ancestor" ]; then
  if ! git -C "$clone" merge-base --is-ancestor "$require_ancestor" "$got"; then
    echo "refusing to send: $require_ancestor is not an ancestor of $got inside the bundle" >&2
    exit 7
  fi
  echo "ancestor $require_ancestor is in the bundle"
fi

split -b "$part_bytes" -d "${prefix}.bundle" "${prefix}.bundle.part-"
sha256sum "${prefix}.bundle" "${prefix}".bundle.part-* 
md5sum "${prefix}".bundle.part-*
echo "combined $(cat "${prefix}".bundle.part-* | sha256sum | cut -d' ' -f1)"
echo "bytes    $(stat -c %s "${prefix}".bundle)"
echo "parts    $(ls -1 "${prefix}".bundle.part-* | wc -l)"
echo "clone    $got (read back out of the bundle)"
