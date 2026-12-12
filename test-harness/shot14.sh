#!/bin/bash
set -u
export DISPLAY=:97
export PATH="$HOME/.cargo/bin:$PATH"
pkill -f proto-egui 2>/dev/null; pkill -f proto-iced 2>/dev/null; pkill -f xfwm4 2>/dev/null; pkill -f Xvfb 2>/dev/null; sleep 1
rm -f /tmp/.X97-lock; rm -rf /tmp/.X11-unix/X97
Xvfb :97 -screen 0 1100x860x24 > /tmp/xvfb.log 2>&1 &
sleep 2
xfwm4 --compositor=off > /tmp/xfwm4.log 2>&1 &
sleep 2
cd /tmp/proto_iced
./target/release/proto-iced > /tmp/iced_run.log 2>&1 &
APP=$!
sleep 8
WID=$(xdotool search --name 'Continuum' | head -1)
echo "wid=$WID"
if [ -n "${WID:-}" ]; then xdotool windowactivate --sync "$WID" 2>/dev/null || xdotool windowfocus "$WID"; fi
sleep 1
scrot -o /tmp/i14_1.png
kill $APP 2>/dev/null
sleep 0.5
echo "--- log ---"; tail -5 /tmp/iced_run.log
python3 -c "
from PIL import Image
im=Image.open('/tmp/i14_1.png'); print('screen', im.size)
im.save('/downloads/iced14-shot1.png')"
