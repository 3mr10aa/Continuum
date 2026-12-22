# Continuum — full source, 2026-12-22

Version: 0.8.0
Collected: 2026-12-22 19:50 EET

## What is in this archive

| branch | tip | what it carries |
|---|---|---|
| integrate/one-build | 0cbe1eb49 | the shell that ships (`shell-slint/`), the engine (`engine/`), the MCP server, the installer scripts, the CI workflows |

The tree is `integrate/one-build` at `0cbe1eb49` exactly as pushed to
`github.com/3mr10aa/Continuum`. It is an export: no `.git`, no build output, no caches.

## What is NOT in this archive, and why

| branch | tip | why it is missing |
|---|---|---|
| feat/reader-2d-rebuild | bc2e697 | the bundle `reader-2d-rebuild-fb363f66.bundle` is not on this machine. Every reader bundle that is here tops out at `3cc6c1204`, which is already merged into this tree. |
| core-labels (the sidebar line) | 5da0ffc4 | the bundle `core-labels.bundle` is not on this machine, and none of `aea56fe1`, `e83192b8`, `ec2c9081`, `5da0ffc4` exists in this repository (`git cat-file -t` refuses each one). |

So the sidebar work (palette with 14 sections, the command line in both forms with the saved
setting, the status strip, the two themes, the panels after the canvas, the slider, the sheet
strip) is **not** in this archive, and neither is the reader work after `3cc6c1204`.

## What this archive is not

It is not a build and it is not a release. Nothing here is compiled, signed or installed.
