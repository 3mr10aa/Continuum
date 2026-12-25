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
# A panel with no rows and a panel that is not there look the same in a picture, so a frame
# asked for a tab is only taken when the tab says how many rows it has - and not at all when
# that number is zero.
if [ -n "${PROTO_CORE_TAB:-}" ]; then
  for i in $(seq 1 30); do
    grep -q "^page-tab:" /downloads/app1.log && break
    sleep 1
  done
  if ! grep -q "^page-tab:" /downloads/app1.log; then
    echo "REFUSE: a tab was asked for and the page never said it opened one. No frame."
    kill $APID $XPID $EPID 2>/dev/null
    exit 7
  fi
  ROWS=$(grep -m1 "^page-tab:" /downloads/app1.log | sed -E 's/.*rows=([0-9]+).*/\1/')
  # A panel of headings with no field under them is an empty panel with a title.
  if grep -q "^page-profile:" /downloads/app1.log; then
    SHOWN=$(grep -m1 "^page-profile:" /downloads/app1.log | sed -E 's/.*fields_shown=([0-9]+).*/\1/')
    if [ "${SHOWN:-0}" -le 0 ]; then
      echo "REFUSE: the record opened with ${SHOWN:-0} fields shown - a title over nothing is not a frame. No frame."
      kill $APID $XPID $EPID 2>/dev/null
      exit 9
    fi
  fi
  if [ "${ROWS:-0}" -le 0 ]; then
    echo "REFUSE: the tab opened with ${ROWS:-0} rows - an empty panel is not a frame. No frame."
    kill $APID $XPID $EPID 2>/dev/null
    exit 8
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
