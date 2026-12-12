# The model format is `continuum/model-1`: see `docs/continuum-model-1.md`.

# Continuum shell: build note

Snapshot of the working tree, taken 2026-12-11. This is a handover snapshot for reading and building. The tree it came from stays the reference and the final merge stays with us.

## Toolchain

- rustc 1.100.1 (20ddd0171 2026-11-25)
- cargo 1.100.1 (3acc79c0c 2026-11-05)
- installed targets: x86_64-unknown-linux-gnu, x86_64-pc-windows-gnu
- cross toolchain for the Windows target: x86_64-w64-mingw32-gcc (GCC) 11.2.1 20211120

## Targets and commands

Linux, debug of the release profile as tested:

    cargo build --release

Windows, cross-compiled from Linux:

    rustup target add x86_64-pc-windows-gnu
    cargo build --release --target x86_64-pc-windows-gnu

The Windows cross build needs the cross toolchain directory on PATH and these three variables set to the mingw tools (names only, values depend on where the toolchain sits):

    CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER
    CARGO_TARGET_X86_64_PC_WINDOWS_GNU_AR
    CARGO_TARGET_X86_64_PC_WINDOWS_GNU_DLLTOOL

Without CARGO_TARGET_X86_64_PC_WINDOWS_GNU_DLLTOOL the build stops in dlltool with a permission error, which reads like a filesystem problem and is not one.

## Where the build was actually tried

- Linux builds: Ubuntu 22.04.5 LTS, kernel 7.3.4, on a virtual display (Xvfb) with no GPU and no compositor. Every click-through described anywhere about this shell was made on that build.
- Windows builds: cross-compiled on the same machine. The resulting exe has never been executed by us on Windows. It is a PE32+ x86-64 GUI binary linking only stock system DLLs, but that is a fact about the file, not evidence that it runs.

## Runtime environment variables

Names only, no values:

- PROTO_SESSION: path to the platform's session file (endpoint and token)
- PROTO_PREFS: path to the shell's own prefs file (language, window geometry, last tab)
- PROTO_TAB: initial tab, 0 to 3
- PROTO_OPAQUE: set to 1 to force an opaque surface when there is no compositor
- STUB_PORT: port for the bundled stub only

With no PROTO_SESSION the shell falls back to the platform's own session location (LOCALAPPDATA on Windows, XDG on Linux) and starts in a state that says the platform is not reachable.

## What is in the snapshot

    Cargo.toml, Cargo.lock        dependency pinning
    src/main.rs                   the whole shell, one file
    provider_data.json            the provider pack, rev 10, 446 rows, compiled in with include_str!
    NotoSansArabic-Regular.ttf    bundled UI font
    DejaVuSans.ttf                bundled fallback font
    NotoNaskhArabic-Regular.ttf   present in the tree, not compiled in
    icon256.rgba                  window icon, raw RGBA 256x256, compiled in with include_bytes!
    icon64.rgba                   present in the tree, not compiled in
    stub/stub.py                  local stub of the /v1 contract, used for the key-screen and chat tests
    test-harness/                 the scripts used to drive the app on a virtual display
    README-build.txt              the earlier short note, kept as it was

Not in the snapshot, on purpose: the platform backend, the launcher and its setup script, the key store, any credential, and any build output.

The shell talks to the platform over its HTTP contract and nothing else. There is no Python in the product; the only Python here is the stub and the test scripts, and the stub generates its own token at startup and writes it to a temp file outside this snapshot.

## Known missing or broken, by name

1. Key-store migration from the older CTKN1 file is not implemented. Nothing detects an old store, imports it, or reports on it at first run.
2. Key links in the catalogue render as text. They are not clickable and do not open a browser.
3. The settings tab holds language and direction, projects folder, key file location and window geometry. Provider defaults, MCP and token sections are not there.
4. Pack evidence sentences are English only, so they stay English inside the Arabic interface.
5. Every row in the pack carries live_tested false. No adapter call has been proven end to end, and verified rows say so in an amber line rather than implying a working call.
6. Only 4 providers are callable through the platform's own adapter list. The rest of the 446 rows are catalogue information with their own link states.
7. Search can show a route-probe line on a row whose state is homepage only. Seen on a "regolo" search. The state is right, the extra line should not appear.
8. The acrylic and mica calls are Windows-only: dwmapi attributes plus the composition attribute call. They are written and linked but were never observed working. Without them the window falls back to a painted tint, which is what every Linux capture shows.
9. The Windows exe is unsigned, cross-compiled, and has no installer.
10. Chat history lives in memory for the session and is not persisted between runs.
11. Attachments are file paths typed into the composer and sent as paths in the chat request. Bytes are not uploaded, and there is no file picker.
12. The window is a fixed dark glass design at one density. There is no light theme and no scaling control.
