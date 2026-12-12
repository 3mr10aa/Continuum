#!/bin/bash
set -u
export DISPLAY=:97
export PATH="$HOME/.cargo/bin:$PATH"
pkill -f proto-iced 2>/dev/null; pkill -f proto-egui 2>/dev/null; pkill -f xfwm4 2>/dev/null; pkill -f Xvfb 2>/dev/null; sleep 1
rm -f /tmp/.X97-lock; rm -rf /tmp/.X11-unix/X97; rm -rf /tmp/frames_iced; mkdir -p /tmp/frames_iced
Xvfb :97 -screen 0 1100x860x24 > /tmp/xvfb.log 2>&1 &
sleep 2
xfwm4 --compositor=off > /tmp/xfwm4.log 2>&1 &
sleep 2
PROTO_TAB=0 ./target/release/proto-iced > /tmp/iced_rec.log 2>&1 &
APP=$!
sleep 7
WID=$(xdotool search --name 'Proto Iced' | head -1)
xdotool windowactivate --sync "$WID" 2>/dev/null || xdotool windowfocus "$WID"
sleep 1
( i=0; while kill -0 $APP 2>/dev/null; do scrot -o /tmp/frames_iced/f_$(printf '%04d' $i).png 2>/dev/null; i=$((i+1)); done ) &
LOOP=$!
sleep 1
# 1 path field
xdotool mousemove 700 155 click 1; sleep 0.6
xdotool type --delay 45 'C:\Projects\plan.dwg'; sleep 1.2
# 2 command field, Arabic by keysym
xdotool mousemove 700 213 click 1; sleep 0.6
xdotool key --delay 70 $(cat /tmp/proto_iced/keysyms.txt); sleep 1.5
# 3 chat tab
xdotool mousemove 765 50 click 1; sleep 2
# 4 keys tab
xdotool mousemove 688 50 click 1; sleep 2.5
# 5 settings tab
xdotool mousemove 620 50 click 1; sleep 2.5
# 6 back to drawing
xdotool mousemove 845 50 click 1; sleep 2
kill $LOOP 2>/dev/null; kill $APP 2>/dev/null; sleep 1
pkill -f xfwm4 2>/dev/null; pkill -f Xvfb 2>/dev/null
N=$(ls /tmp/frames_iced/*.png | wc -l)
echo "frames=$N"
ffmpeg -y -framerate 22 -pattern_type glob -i '/tmp/frames_iced/*.png' -c:v libx264 -pix_fmt yuv420p -vf "crop=1010:730:0:20" /tmp/iced_rec.mp4 > /tmp/ff.log 2>&1
ls -l /tmp/iced_rec.mp4
