#!/bin/bash
export PATH="$HOME/.cargo/bin:$PATH"
BIN=/tmp/proto_iced/target/release/proto-iced
rm -f /tmp/.X97-lock; rm -rf /tmp/.X11-unix/X97; rm -f /tmp/pf1.json /tmp/pf2.json
Xvfb :97 -screen 0 1400x900x24 >/tmp/xvfb97.log 2>&1 &
sleep 1.2
export DISPLAY=:97
xfwm4 --compositor=off >/tmp/xfwm97.log 2>&1 &
sleep 1.2
# 1: first run, no platform at all
PROTO_OPAQUE=1 PROTO_SESSION=/tmp/none/session.json PROTO_PREFS=/tmp/pf1.json $BIN >/tmp/a1.log 2>&1 &
P=$!; sleep 5
kill -0 $P 2>/dev/null && echo "1 ALIVE" || echo "1 DIED"
scrot -o /tmp/s1.png; kill $P 2>/dev/null; sleep 0.6
# 2: with stub, keys tab
export STUB_PORT=$((8800 + RANDOM % 150))
python3 /tmp/stub/stub.py >/tmp/stub/log.txt 2>&1 &
sleep 1.5
PROTO_OPAQUE=1 PROTO_SESSION=/tmp/stub/session.json PROTO_PREFS=/tmp/pf2.json PROTO_TAB=1 $BIN >/tmp/a2.log 2>&1 &
P=$!; sleep 5
kill -0 $P 2>/dev/null && echo "2 ALIVE" || echo "2 DIED"
xdotool mousemove 900 313 click 1; sleep 0.4
xdotool type --delay 30 "groq"; sleep 1.0
scrot -o /tmp/s2.png
kill $P 2>/dev/null; sleep 0.6
# 3: workspace, double enter
PROTO_OPAQUE=1 PROTO_SESSION=/tmp/stub/session.json PROTO_PREFS=/tmp/pf2.json PROTO_TAB=0 $BIN >/tmp/a3.log 2>&1 &
P=$!; sleep 5
xdotool mousemove 680 639 click 1; sleep 0.4
xdotool type --delay 30 "morning"; sleep 0.3
xdotool key Return; sleep 0.06; xdotool key Return; sleep 2.5
scrot -o /tmp/s3.png
kill $P 2>/dev/null
echo "--- logs ---"; grep -v XDG /tmp/a1.log /tmp/a2.log /tmp/a3.log | grep -iv "^$" | head -6
