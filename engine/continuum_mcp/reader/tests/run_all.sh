#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# The reader's whole suite, one file at a time, with a summary you can read.
#
# A single pytest run over this directory does not finish inside a five-minute window on this
# machine: one file reads 26-3 three times and the collection alone takes a minute. A suite that
# cannot be run to the end is a suite whose colour nobody knows, so each file is run on its own
# with a timeout, in parallel, and the summary says which files passed, which failed, and which
# ran out of time. An unfinished file is reported as unfinished - never as green.
#
#   ./run_all.sh              # every test file
#   JOBS=1 ./run_all.sh       # one at a time, when a failure needs a clean log
#   PER_FILE_TIMEOUT=180 ./run_all.sh
#
# The DWG tests need LibreDWG: set DWG2DXF and LD_LIBRARY_PATH, or those files report a refusal
# instead of a reading and the summary shows it.
set -u
cd "$(dirname "$0")" || exit 1
JOBS=${JOBS:-4}
PER_FILE_TIMEOUT=${PER_FILE_TIMEOUT:-120}
LOG=${LOG:-/tmp/reader-suite}
mkdir -p "$LOG"
# A result from before the code changed is not a result. The commit the logs were taken at is
# written beside them, and a different commit throws them away: reusing a green log for code that
# has since changed is the same lie as a green tick over a test that never ran.
head=$(git -C "$PWD/../../../.." rev-parse HEAD 2>/dev/null || echo unknown)
if [ "$(cat "$LOG/.head" 2>/dev/null)" != "$head" ]; then
    rm -f "$LOG"/*.log "$LOG/summary.tsv"
    printf "%s" "$head" > "$LOG/.head"
fi

run_one() {
    file="$1"
    name=$(basename "$file" .py)
    if [ -s "$LOG/$name.log" ] && grep -qE "[0-9]+ (passed|failed)" "$LOG/$name.log"; then
        # Already run to its end in an earlier call: reuse it rather than read 26-3 again.
        code=0; grep -qE "[0-9]+ failed" "$LOG/$name.log" && code=1
        passed=$(grep -oE "[0-9]+ passed" "$LOG/$name.log" | tail -1 | cut -d' ' -f1)
        failed=$(grep -oE "[0-9]+ failed" "$LOG/$name.log" | tail -1 | cut -d' ' -f1)
        skipped=$(grep -oE "[0-9]+ skipped" "$LOG/$name.log" | tail -1 | cut -d' ' -f1)
        printf "%s\t%s\t%s\t%s\t%s\n" "$code" "${passed:-0}" "${failed:-0}" "${skipped:-0}" "$name"
        return
    fi
    timeout "$PER_FILE_TIMEOUT" python3 -m pytest "$file" -q -p no:randomly > "$LOG/$name.log" 2>&1
    code=$?
    passed=$(grep -oE "[0-9]+ passed" "$LOG/$name.log" | tail -1 | cut -d' ' -f1)
    failed=$(grep -oE "[0-9]+ failed" "$LOG/$name.log" | tail -1 | cut -d' ' -f1)
    skipped=$(grep -oE "[0-9]+ skipped" "$LOG/$name.log" | tail -1 | cut -d' ' -f1)
    printf "%s\t%s\t%s\t%s\t%s\n" "$code" "${passed:-0}" "${failed:-0}" "${skipped:-0}" "$name"
}
export -f run_one
export LOG PER_FILE_TIMEOUT

files=$(ls test_*.py | sed 's|^|'"$PWD"'/|')
printf "%s\n" $files | xargs -P "$JOBS" -I{} bash -c 'run_one "$@"' _ {} > "$LOG/summary.tsv"

echo "file                                   exit  passed failed skipped"
while IFS=$'\t' read -r code passed failed skipped name; do
    printf "%-38s %4s %7s %6s %7s\n" "$name" "$code" "$passed" "$failed" "$skipped"
done < <(sort "$LOG/summary.tsv")

total_pass=$(awk -F'\t' '{s+=$2} END {print s+0}' "$LOG/summary.tsv")
total_fail=$(awk -F'\t' '{s+=$3} END {print s+0}' "$LOG/summary.tsv")
timed_out=$(awk -F'\t' '$1==124 {c++} END {print c+0}' "$LOG/summary.tsv")
other=$(awk -F'\t' '$1!=0 && $1!=124 && $1!=1 {c++} END {print c+0}' "$LOG/summary.tsv")
files_run=$(wc -l < "$LOG/summary.tsv")
echo
echo "files: $files_run   passed: $total_pass   failed: $total_fail   timed out: $timed_out   other: $other"
if [ "$total_fail" -ne 0 ] || [ "$timed_out" -ne 0 ] || [ "$other" -ne 0 ]; then
    echo "NOT GREEN - see $LOG/<file>.log"
    exit 1
fi
echo "GREEN - every file ran to its end"
