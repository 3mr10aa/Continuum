#!/bin/bash
set -u
export DISPLAY=:97
pkill -f Xvfb 2>/dev/null
pkill -f proto-egui 2>/dev/null
pkill -f proto-iced 2>/dev/null
sleep 1
rm -f /tmp/.X97-lock
rm -f /tmp/.X11-unix/X97
Xvfb :97 -screen 0 1000x760x24 > /tmp/xvfb.log 2>&1 &
sleep 2
cd /tmp/proto_iced
./target/release/proto-iced > /tmp/iced_app.log 2>&1 &
sleep 6
scrot -o /tmp/iced_shot.png
echo "shot: $?"
ls -l /tmp/iced_shot.png 2>/dev/null
tail -5 /tmp/iced_app.log
