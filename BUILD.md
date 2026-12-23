# Build

The official build and the official test. Not a trick for a slow machine: this is the project's
setting from here on, and every build and every test run uses it.

    cd shell-slint
    env PATH=$HOME/.cargo/bin:$PATH \
        PKG_CONFIG_PATH=/tmp/fake-pc LD_LIBRARY_PATH=/tmp/fake-pc/lib \
        CARGO_TARGET_DIR=/tmp/shell-097/target \
        CARGO_PROFILE_DEV_DEBUG=0 \
        CARGO_PROFILE_DEV_CODEGEN_UNITS=256 \
        CARGO_PROFILE_DEV_INCREMENTAL=false \
        RUSTFLAGS="-C debuginfo=0 -C codegen-units=256" \
        cargo build -j 2 --features frames

Tests are the same environment and the same flags, on the binary target:

    cd shell-slint
    env PATH=$HOME/.cargo/bin:$PATH \
        PKG_CONFIG_PATH=/tmp/fake-pc LD_LIBRARY_PATH=/tmp/fake-pc/lib \
        CARGO_TARGET_DIR=/tmp/shell-097/target \
        CARGO_PROFILE_DEV_DEBUG=0 \
        CARGO_PROFILE_DEV_CODEGEN_UNITS=256 \
        CARGO_PROFILE_DEV_INCREMENTAL=false \
        RUSTFLAGS="-C debuginfo=0 -C codegen-units=256" \
        cargo test -j 2 --features frames --bin continuum-ui

## Why

`debug=0` and `debuginfo=0` take the debug binary from 530 MB to 125 MB, and `codegen-units=256`
with `incremental=false` keeps a full rebuild at about one minute instead of hitting the 110 s
wall and dying on memory. The linker is what was dying, and these four settings are what fixed it.

`-j 1` if the machine is loaded and two units run it out of memory.

## Prove code mode still reaches the real tool

`tools.run` dispatches into the registry the chat uses, and a defect in that path once hid
because every test covering it patched `chat_tools.execute_call` first. The check below runs the
real tool on two drawings with different numbers of walls, in a clean process, and fails when the
answers are equal or do not describe the drawing:

    python3 tools/check-code-mode-live.py

Exit 0 means `tools.run` read each file and the two answers differ. It covers the tool path, not
which tool a sentence chooses - that is `engine/tests/test_intent_layer_is_wired.py`.

## Merging a branch: the names are the cheap half

A merge can keep every function name and still replace the bodies with the older copy. That is
exactly what happened to `engine/continuum_mcp/http_api.py` on 23 December: the mechanical check -
every `def` in the branch present in the merged file, none duplicated - came out clean, and the
suite was red in twenty-two places because `_record_model`, the permissions routes, `_body` and
`SET_ASIDE_SAID` had all gone back to their older selves. Names are a necessary check, not a
sufficient one.

So: **run the whole suite before pushing a merge, and run the other branch's suite too** - a
merge is not proven by the tests of the side that merged. The tests are what catch a body that
went backwards; the name check only catches a body that vanished.
