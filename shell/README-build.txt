Continuum shell (iced 0.14) - source as tested

Build (Linux, software renderer used in tests):
  cargo build --release

Build for Windows (cross, what was used for the earlier exe):
  rustup target add x86_64-pc-windows-gnu
  CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER=<path>/x86_64-w64-mingw32-gcc \
  CARGO_TARGET_X86_64_PC_WINDOWS_GNU_AR=<path>/x86_64-w64-mingw32-ar \
  cargo build --release --target x86_64-pc-windows-gnu

Run against a local stub of the platform contract:
  python3 stub/stub.py            # writes /tmp/stub/session.json
  PROTO_SESSION=/tmp/stub/session.json PROTO_PREFS=/tmp/prefs.json ./target/release/proto-iced

Env vars:
  PROTO_SESSION  path to the platform session.json (endpoint + token)
  PROTO_PREFS    path to the shell's own prefs file (language, window geometry)
  PROTO_TAB      initial tab 0..3
  PROTO_OPAQUE=1 force an opaque surface (no compositor on the build machine)

Files:
  src/main.rs              the whole shell
  NotoSansArabic-Regular.ttf, DejaVuSans.ttf   bundled fonts
  icon256.rgba             window icon, raw RGBA 256x256
  stub/stub.py             local stub of the /v1 contract used for the key-screen and chat tests
  provider_data.json       the delivered provider pack (446 rows, rev 10), compiled into the shell

See BUILD-NOTE.md for the toolchain, the exact commands, the environment variable names
and the current list of what is missing or broken.
