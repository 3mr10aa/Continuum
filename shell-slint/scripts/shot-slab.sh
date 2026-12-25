#!/bin/bash
# Every frame names the build that made it, and refuses to exist when the build is stale.
set -u
OUT=${1:-/downloads/shot-3d.png}
BIN=${BIN:-/downloads/target/debug/continuum-ui}
# The tree the binary was built from, said out loud. On 25 December this script printed the
# source of /downloads/integ/shell-slint while the binary came from a worktree in /tmp, so a
# frame carried a build stamp for a tree that did not make it. The tree is named here, the
# binary is named here, and the two have to agree or there is no frame.
SRC=${SRC_TREE:-/downloads/integ/shell-slint}
# The build stamp cargo writes beside the binary: the source tree it was compiled from.
STAMP=/downloads/target/debug/.fingerprint/continuum-ui-build-stamp

[ -x "$BIN" ] || { echo "REFUSE: no binary at $BIN"; exit 3; }
NEWEST=$( { find "$SRC/src" -type f \( -name '*.rs' -o -name '*.slint' \); echo "$SRC/Cargo.toml"; } | xargs stat -c '%Y %n' 2>/dev/null | sort -n | tail -1 )
SRC_T=${NEWEST%% *}; SRC_F=${NEWEST#* }
BIN_T=$(stat -c '%Y' "$BIN")
say_build() {
  echo "build: $BIN"
  echo "  binary mtime  $(date -d @$BIN_T '+%F %H:%M:%S')"
  echo "  binary sha256 $(sha256sum "$BIN" | cut -d' ' -f1)"
  echo "  newest source $(date -d @$SRC_T '+%F %H:%M:%S')  ($SRC_F)"
  echo "  source files  $( { find "$SRC/src" -type f \( -name '*.rs' -o -name '*.slint' \); echo "$SRC/Cargo.toml"; } | wc -l )"
}
say_build
echo "  source tree  $SRC"
if [ "$BIN_T" -lt "$SRC_T" ]; then
  echo "REFUSE: the binary is older than the source it claims to render ($SRC_F). No frame."
  exit 4
fi
# Which tree did the binary actually come from? Cargo leaves the fingerprint under the target
# directory; the worktree path is in it. If it names a tree other than the one being stamped,
# the frame is refused rather than labelled with a build it did not come from.
if [ -f "$STAMP" ]; then
  BUILT_FROM=$(cat "$STAMP")
  echo "  built from   $BUILT_FROM"
  if [ "$BUILT_FROM" != "$SRC" ]; then
    echo "REFUSE: the binary was built from $BUILT_FROM, not from $SRC. No frame."
    exit 5
  fi
else
  echo "REFUSE: no build stamp at $STAMP - the binary cannot say which tree made it. No frame."
  exit 6
fi

cd /downloads/integ/engine
rm -f data/session.json
CONTINUUM_API_ONLY=1 CONTINUUM_ALLOW_PLAINTEXT_KEYS=1 python3 -m continuum_mcp.server --api-only > /downloads/engine.log 2>&1 &
EPID=$!
for i in $(seq 1 40); do [ -f data/session.json ] && break; sleep 1; done
ls -l data/session.json
Xvfb :72 -screen 0 1600x1000x24 > /downloads/xvfb.log 2>&1 &
XPID=$!
sleep 2
cd /downloads/integ/shell-slint
rm -f /downloads/app1.log
DISPLAY=:72 LD_LIBRARY_PATH=/tmp/fake-pc/lib PROTO_SESSION=/downloads/integ/engine/data/session.json PROTO_SCREEN=${SCREEN:-2} PROTO_CORE_VIEW=${VIEW:-2d} PROTO_CORE_PATH=${PROTO_CORE_PATH:-/downloads/SLAB-64edadf6.dxf} PROTO_CORE_COUNT=1 PROTO_GATE_COUNTERS=${PROTO_GATE_COUNTERS:-} PROTO_SOLID_ALPHA=${PROTO_SOLID_ALPHA:-} PROTO_SMOOTH=${PROTO_SMOOTH:-} PROTO_CAM=${PROTO_CAM:-} "$BIN" > /downloads/app1.log 2>&1 &
APID=$!
# Wait for the frame that was computed, not for the clock: a fixed sleep photographed the
# sample scene, and two runs with different cameras came out with the same picture.
# The file lands on a timer, and the demo is on the page before it: on 25 December a 3D
# frame was taken while the demo was still the page, and the picture was 372 faces of a
# project nobody opened. The page says `page: sheet` when it takes the file; the frame is
# taken after that, not after the first thing that looks like a frame.
for i in $(seq 1 90); do
  grep -q "^page: sheet" /downloads/app1.log && break
  sleep 1
done
# Guards on every Core frame, whatever the view.
#
# On 25 December these guards sat inside `if [ -n "$PROTO_CORE_TAB" ]`, and that variable was
# only ever set for one view, so three frames were photographed with no check at all. The guard
# existed and never ran, and a guard that is skipped is worse than no guard because it reads as
# one. A Core page is recognised by CONTINUUM_CORE_PAGE, which is what makes the page the page.
if [ -n "${CONTINUUM_CORE_PAGE:-}" ]; then
  for i in $(seq 1 30); do
    grep -q "^page-tab:" /downloads/app1.log && break
    sleep 1
  done
  # A page that never says which tab it has open cannot be vouched for: the picture could be the
  # plan with a panel drawn over it, or a panel with no rows under its heading.
  if ! grep -q "^page-tab:" /downloads/app1.log; then
    echo "REFUSE: the Core page never said which tab it has open. No frame."
    kill $APID $XPID $EPID 2>/dev/null
    exit 7
  fi
  # A parse that misses must not pass. `sed` without -n hands back the whole line, and
  # `[ "page-tab: ..." -le 0 ]` is an integer-expression error whose false result let a bad frame
  # through: the check failed open. Every number below is read with -n and an empty read is a
  # refusal, not a zero.
  read_number() { printf '%s' "$1" | sed -nE "s/.*[ ]$2=([0-9]+).*/\1/p"; }
  TABS=$(grep -m1 "^page-tab:" /downloads/app1.log)
  TAB_NAME=$(printf '%s' "$TABS" | sed -nE 's/^page-tab: *([^ ]+).*/\1/p')
  case "${TAB_NAME:-}" in
    '') echo "REFUSE: the tab name could not be read from '$TABS'. No frame."; kill $APID $XPID $EPID 2>/dev/null; exit 11 ;;
    none) echo "note: no panel is open on this frame - the plan is the page, and there is no panel to count. Said here rather than skipped silently." ;;
  esac
  if [ "$TAB_NAME" != "none" ]; then
  ROWS=$(read_number "$TABS" rows)
  case "${ROWS:-}" in
    ''|*[!0-9]*) echo "REFUSE: rows= could not be read from '$TABS'. No frame."; kill $APID $XPID $EPID 2>/dev/null; exit 11 ;;
  esac
  if [ "$ROWS" -le 0 ]; then
    echo "REFUSE: the tab opened with $ROWS rows - an empty panel is not a frame. No frame."
    kill $APID $XPID $EPID 2>/dev/null
    exit 8
  fi
  fi
  if [ "$TAB_NAME" = "profile" ]; then
    # A missing line is a missing check: the profile opened and said nothing about its fields.
    if ! grep -q "^page-profile:" /downloads/app1.log; then
      echo "REFUSE: the profile tab opened and never printed page-profile: - no line is no check. No frame."
      kill $APID $XPID $EPID 2>/dev/null
      exit 9
    fi
    RECORD=$(grep -m1 "^page-profile:" /downloads/app1.log)
    SHOWN=$(read_number "$RECORD" fields_shown)
    TOTAL=$(read_number "$RECORD" fields_total)
    HIDDEN=$(read_number "$RECORD" not_shown)
    DROPPED=$(read_number "$RECORD" repeats_dropped)
    UNGROUPED=$(read_number "$RECORD" ungrouped)
    for name in SHOWN TOTAL HIDDEN DROPPED UNGROUPED; do
      v=${!name:-}
      case "$v" in
        ''|*[!0-9]*) echo "REFUSE: $name could not be read from '$RECORD'. No frame."; kill $APID $XPID $EPID 2>/dev/null; exit 11 ;;
      esac
    done
    # A panel of headings with no field under them is an empty panel with a title. The minimum
    # is not a number chosen here: it is every field of the record that is not hidden, not a
    # dropped repeat and not left ungrouped, which is what the panel is supposed to show.
    if [ "$SHOWN" -le 0 ]; then
      echo "REFUSE: the record opened with $SHOWN fields shown - a title over nothing is not a frame. No frame."
      kill $APID $XPID $EPID 2>/dev/null
      exit 9
    fi
    # The counters have to close against the record. A field that is in none of them is a field
    # nobody can account for, and a counter nobody can close is a counter that lies.
    SUM=$((SHOWN + HIDDEN + DROPPED + UNGROUPED))
    if [ "$SUM" -ne "$TOTAL" ]; then
      echo "REFUSE: the record's counters do not close: shown $SHOWN + hidden $HIDDEN + dropped $DROPPED + ungrouped $UNGROUPED = $SUM, and the record holds $TOTAL fields. No frame."
      kill $APID $XPID $EPID 2>/dev/null
      exit 12
    fi
  fi
fi
for i in $(seq 1 60); do
  grep -qE "^solid_frame:|^space_scales:|^plan args:" /downloads/app1.log && break
  sleep 1
done
sleep 3
DISPLAY=:72 scrot "$OUT"
kill $APID $XPID $EPID 2>/dev/null
sleep 1
echo "--- frame ---"
ls -l --time-style=+%H:%M:%S "$OUT"
md5sum "$OUT"
echo "--- the build that made it ---"
say_build
echo "--- rects / ink from the app log ---"
grep -E "rects:|frame ink|plan args|canvas asked" /downloads/app1.log | tail -8
echo "--- app tail ---"
tail -4 /downloads/app1.log
