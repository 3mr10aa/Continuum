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
PROTO_TAB=0 ./target/release/proto-iced > /tmp/iced_type.log 2>&1 &
APP=$!
sleep 6
WID=$(xdotool search --name 'Proto Iced' | head -1)
echo "wid=$WID"
xdotool windowactivate --sync "$WID" 2>/dev/null || xdotool windowfocus "$WID"
sleep 1
# path field: click and type a Windows path
xdotool mousemove 700 155 click 1
sleep 0.6
xdotool type --delay 40 'C:\Projects\plan.dwg'
sleep 0.8
scrot -o /tmp/type_path.png
# command field: click and type Arabic by Unicode keysym
xdotool mousemove 700 213 click 1
sleep 0.6
xdotool key --delay 60 $(cat /tmp/proto_iced/keysyms.txt)
sleep 1.2
scrot -o /tmp/type_cmd.png
kill $APP 2>/dev/null; sleep 0.5
pkill -f xfwm4 2>/dev/null; pkill -f Xvfb 2>/dev/null
echo done
