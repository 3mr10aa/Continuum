#!/usr/bin/env bash
# Run a gate that decides, keep its exit code, and still show its last lines.
#
# `bash premerge.sh | tail -5 && git push` reads as "if premerge passes" and is not: `tail` exits
# 0 whatever it was handed, so the && fires on a refusal too. On 24 December that pushed a tree
# premerge had just refused, with the refusal printed on the screen above the push.
#
# So the exit code is taken first and the output second:
#     bash .github/scripts/gate.sh bash .github/scripts/premerge.sh
# and the exit code of this script is the gate's.
#
# It prints the tail itself, so it is never piped: `gate.sh ... | tail` puts the pipe's status
# back in charge and the defect returns. If you need the output in a file, redirect - do not pipe.
set -u
if [ "$#" -eq 0 ]; then
  echo "usage: gate.sh <command> [args...]" >&2
  exit 2
fi
log=$(mktemp)
"$@" >"$log" 2>&1
rc=$?
tail -"${GATE_TAIL:-15}" "$log"
if [ "$rc" -ne 0 ]; then
  echo "gate: '$*' exited $rc" >&2
fi
exit "$rc"
