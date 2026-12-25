#!/bin/bash
# A geometric number written by hand in the page's drawing path is a number the drawing does
# not state. On 25 December `height: 420.0` drew 580 dimension numbers eight times wider than
# the screen. This refuses that shape of line: a height, a size or a width comes from the file,
# from a named constant, or it is zero.
set -u
BAD=0
for f in "$@"; do
  while IFS= read -r line; do
    v=$(printf '%s' "$line" | sed -E 's/^[0-9]+:[[:space:]]*(height|size|width):[[:space:]]*//' | tr -d ' ,')
    case "$v" in
      ''|0|0.0) continue ;;
    esac
    case "$v" in
      *[!0-9.]*) continue ;;
    esac
    echo "REFUSE: $f: $(printf '%s' "$line" | sed -E 's/^[0-9]+:[[:space:]]*//')"
    BAD=1
  done < <(grep -nE '^[[:space:]]*(height|size|width):[[:space:]]*-?[0-9]' "$f")
done
if [ "$BAD" -ne 0 ]; then
  echo "a geometric number written by hand - it comes from the file or from a named constant"
  exit 1
fi
echo "ok: no geometric number written by hand"
