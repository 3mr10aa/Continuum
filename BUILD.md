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
