# The Slint shell, screen by screen

The port of the interface off iced onto Slint, one screen at a time, each one
wired to the engine over its own HTTP and each one measured before it counts.

Screens that exist here: chat, arena, keys, log, settings.

Every number on every screen comes from the engine: the model line and the
routing reason from the chat stream's `done` frame, the provider states from
`/v1/providers`, the log from `/v1/log`, the automation record from
`/v1/settings/automation`, and the arena's answers from `/v1/runs`.

The permission gate is the person's own sentence, sent to
`/v1/permissions/grant` or `/v1/permissions/revoke` exactly as he typed it. No
control in this tree grants anything on its own.

Build: `cargo build` in this directory (Linux needs the Slint/winIt X11 stack;
on Windows it uses the native backend). Run it with `PROTO_SESSION` pointing at
the engine's session file and `PROTO_PREFS` at the shell's prefs file.

A box with fontconfig's runtime library and no `-dev` package has
`libfontconfig.so.1` but neither the headers nor `fontconfig.pc`, and the build
stops at `Package fontconfig was not found in the pkg-config search path`, and then
at `unable to find library -lfontconfig`. What is missing there is metadata, not a
library, so the metadata is in this tree: `tools/pkgconfig/fontconfig.pc`, and
`tools/pkgconfig/lib/libfontconfig.so` pointing at the versioned object the box
has. `.cargo/config.toml` puts that directory on the link search path, so the build
is the ordinary one plus the path to the metadata:
`PKG_CONFIG_PATH="$PWD/tools/pkgconfig" cargo build --release --features frames`.

## Frames: taking a still and reading it

A still is taken from a real build under Xvfb: start the app on a display, find
its window with `xdotool search --name Continuum`, capture it with
`xwd -id "$w"`, and convert with `ffmpeg`. The frames-only hooks in `main.rs`
(`PROTO_*`, compiled only under `--features frames`) put a screen into a state
that a mouse would otherwise have to reach.

Two facts about reading the picture, both of which have cost a wrong fix:

- **The window is 1600x1000, and an image reader shows it to you smaller.** A
  frame read at 1356x847 is the same picture at 0.85 of its size, so a
  coordinate measured by eye on what you see is 18% off from the app's own
  pixel. Always `identify` the file first and scale any by-eye coordinate by
  `real_width / seen_width` before cropping, clicking or measuring. Two pixel
  scans in one morning looked at the wrong region because of this and reported
  a drawn element as missing.
- **Measure a value, not a picture, wherever a value exists.** A two-pixel bar
  at 45% opacity over a gradient is not something a scan finds reliably: print
  the heights or the offset from the app instead, and use the frame only to
  show what the numbers mean. Where only pixels can answer, diff two frames
  taken a known interval apart and read the bounding box of the difference -
  that is what located the scroll bar, and it is exact.

Every run starts from a fresh prefs folder. A leftover conversation from an
earlier run is drawn in front of a fixture, and the frame then describes the
harness rather than the app: sixteen rows of old history once made a correct
append look like an out-of-order list.

**A harness that can silently ignore its own input will one day report a
confident zero.** On 2026-12-19 a stub read a "force this state" file through a
path helper it had never imported; the read failed, the failure was caught, and
every request was answered from the stub's own default. The delete button then
removed nothing and said so, in a correct sentence, about the wrong machine - and
the frame looked like a defect in the app. Four frames that morning described the
harness rather than the app: a stale build, a crop boundary, a leftover prefs
folder, and this. Two habits cover all four. Make the harness fail loudly rather
than quietly (a missing import or an unreadable file should stop the run, not
fall through to a default), and make it say what it did in a log you read before
you read the picture: the stub's line `delete answered deleted_bytes=0
present_before=False` was the whole diagnosis in seven words.
