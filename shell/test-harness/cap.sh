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
for spec in "0:t0" "1:t1" "2:t2" "3:t3" "emit:e"; do
  key="${spec%%:*}"; name="${spec##*:}"
  if [ "$key" = "emit" ]; then
    PROTO_EMIT_TEST=1 ./target/release/proto-iced > /tmp/iced_$name.log 2>&1 &
  else
    PROTO_TAB=$key ./target/release/proto-iced > /tmp/iced_$name.log 2>&1 &
  fi
  APP=$!
  sleep 6
  scrot -o /tmp/shot_$name.png
  kill $APP 2>/dev/null; sleep 1
done
pkill -f xfwm4 2>/dev/null; pkill -f Xvfb 2>/dev/null
ls -l /tmp/shot_*.png
