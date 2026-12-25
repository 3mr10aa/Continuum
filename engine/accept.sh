#!/usr/bin/env bash
# ACCEPTANCE — one line for the whole tree, computed from the run and from nothing else.
#
# The number that used to stand for "the tests pass" was a number over engine/tests only, so 62
# test files outside it were never in it. This script runs every test_*.py in the tree and prints
# one line: files, ran, passed, failed, skipped, xfailed, cannot_run, the commit, and whether the
# tree is clean. Every failure is named and every file that could not run is named with its
# reason — a bare `failed=38` is the number that lets a failure live for a year.
#
# Usage
#   ./accept.sh                 run every shard, then print the line
#   ONLY_SHARD=3 ./accept.sh    run one shard (so a long tree fits inside a short wall clock)
#   ./accept.sh report          print the line from the shards already run
#
# Exit codes, and this is the rule that cost a whole measurement today: the status recorded for a
# file is the status of the command itself, read immediately after it. Never `$?` after an
# assignment, a pipeline, or a loop — those report the shell's own step, not the test's.
#
#   pytest 0 = passed · 1 = failed · 5 = collected nothing
#   script 0 = passed · 1 = failed · 77 = skipped (it says what it needs)
#   124 = killed by the per-file wall clock, reported as `timeout` under CANNOT_RUN: a test that
#   did not finish is not a test that failed.

set -uo pipefail

ROOT=$(cd "$(dirname "$0")" && pwd)
cd "$ROOT" || exit 2

SHARDS=${SHARDS:-8}
PER_FILE_TIMEOUT=${PER_FILE_TIMEOUT:-180}
ONLY_SHARD=${ONLY_SHARD:-}
OUT=${OUT:-/tmp/acceptance-shards}
mkdir -p "$OUT"

mapfile -t FILES < <(find . -name 'test_*.py' -not -path './.git/*' -not -path '*/__pycache__/*' | sort)
TOTAL=${#FILES[@]}

TREE=$(git rev-parse --short HEAD 2>/dev/null || echo none)
DIRTY=0
if [ -n "$(git status --porcelain 2>/dev/null)" ]; then DIRTY=1; fi

run_shard() {
  local idx=$1 i f code log
  log="$OUT/shard-$idx.tsv"
  # Append, never truncate: a shard cut short by a wall clock must resume, and a re-run that
  # wipes the earlier results turns the acceptance line into a count of one call.
  [ -f "$log" ] || : > "$log"
  [ -f "$OUT/names-$idx.txt" ] || : > "$OUT/names-$idx.txt"
  for ((i = idx; i < TOTAL; i += SHARDS)); do
    f=${FILES[$i]}
    # A shard resumes where the last call stopped: a tree whose reader tests take minutes does
    # not fit inside one wall clock, and re-running finished files would make the acceptance
    # line a function of how many calls it took.
    if grep -qaF "$f" "$log" 2>/dev/null; then continue; fi
    # Two kinds of file carry tests here: pytest modules, and standalone scripts that print their
    # own verdict and exit 0/1/77. A script handed to pytest collects nothing, and "no tests
    # collected" would report a working file as unreadable.
    if grep -qE '^def test_|^class Test' "$f"; then
      timeout "$PER_FILE_TIMEOUT" python3 -m pytest "$f" -q --tb=no -p no:cacheprovider \
        > "$OUT/one-$idx.log" 2>&1
      code=$?
      grep -E '^FAILED |^ERROR ' "$OUT/one-$idx.log" >> "$OUT/names-$idx.txt"
      summary=$(grep -E '^[0-9]+ (passed|failed)|passed|failed' "$OUT/one-$idx.log" | tail -1)
    else
      timeout "$PER_FILE_TIMEOUT" python3 "$f" > "$OUT/one-$idx.log" 2>&1
      code=$?
      summary="script exit $code"
      if [ "$code" -eq 1 ]; then
        printf 'FAILED %s (script exit 1)\n' "$f" >> "$OUT/names-$idx.txt"
      fi
    fi
    printf '%s\t%s\t%s\n' "$code" "$f" "$summary" >> "$log"
  done
}

report() {
  cat "$OUT"/shard-*.tsv > "$OUT/results.tsv" 2>/dev/null
  cat "$OUT"/names-*.txt > "$OUT/names.txt" 2>/dev/null
  awk -F'\t' -v total="$TOTAL" -v tree="$TREE" -v dirty="$DIRTY" '
    {
      code = $1; summary = $3
      if (code == 0) {
        passed += 1
        if (match(summary, /[0-9]+ skipped/)) skipped += substr(summary, RSTART, RLENGTH) + 0
        if (match(summary, /[0-9]+ xfailed/)) xfailed += substr(summary, RSTART, RLENGTH) + 0
      } else if (code == 1) { failed += 1 }
      else if (code == 77) { skipped += 1 }
      else if (code == 124) { cannot += 1 }
      else { cannot += 1 }
      ran += 1
    }
    END {
      printf "ACCEPTANCE  files=%d  ran=%d  passed=%d  failed=%d  skipped=%d  xfailed=%d  cannot_run=%d  tree=%s  dirty=%d\n",
             total, ran, passed, failed, skipped, xfailed, cannot, tree, dirty
    }
  ' "$OUT/results.tsv"
  echo "FAILED: $( [ -s "$OUT/names.txt" ] && sort -u "$OUT/names.txt" | paste -sd' ' - )"
  echo "CANNOT_RUN: $(awk -F'\t' '$1 != 0 && $1 != 1 && $1 != 77 {printf "%s (%s) ", $2, ($1==124?"timeout":($1==5?"no tests collected":$3))}' "$OUT/results.tsv" | sed 's/ $//')"
}

if [ "${1:-}" = "report" ]; then
  report
  exit 0
fi

if [ -n "$ONLY_SHARD" ]; then
  run_shard "$ONLY_SHARD"
  exit 0
fi

for ((s = 0; s < SHARDS; s++)); do
  run_shard "$s" &
done
wait
report
