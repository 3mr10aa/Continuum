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
