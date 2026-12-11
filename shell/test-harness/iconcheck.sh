#!/bin/bash
set -u
export DISPLAY=:97
export PATH="$HOME/.cargo/bin:$PATH"
pkill -f proto-iced 2>/dev/null; pkill -f xfwm4 2>/dev/null; pkill -f Xvfb 2>/dev/null; sleep 1
rm -f /tmp/.X97-lock; rm -rf /tmp/.X11-unix/X97
Xvfb :97 -screen 0 1100x860x24 > /tmp/xvfb.log 2>&1 &
sleep 2
xfwm4 --compositor=off > /tmp/xfwm4.log 2>&1 &
sleep 2
PROTO_TAB=2 ./target/release/proto-iced > /tmp/iced_icon.log 2>&1 &
APP=$!
sleep 6
WID=$(xdotool search --name 'Proto Iced' | head -1)
xprop -id "$WID" _NET_WM_ICON 2>&1 | head -c 120
echo
kill $APP 2>/dev/null; sleep 0.5
pkill -f xfwm4 2>/dev/null; pkill -f Xvfb 2>/dev/null
