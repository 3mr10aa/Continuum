# The geometry kernel this build ships

Sculta is the polyhedral kernel behind «اعمل سوليد». It is a separate program, driven by
`engine/continuum_mcp/solid.py` as a script in and a file out, so no kernel code is linked
into this tree.

## What is shipped

| | |
|---|---|
| Upstream | https://github.com/wrong-nebula/sculta |
| Version | v0.4.7 |
| Commit | 72f85d57e766fcaab7cf7d23e638c77cd653566a |
| Asset | `sculta-windows-x86_64.zip` from the v0.4.7 release |
| Asset URL | https://github.com/wrong-nebula/sculta/releases/download/v0.4.7/sculta-windows-x86_64.zip |
| Asset sha256 | `e3219806d314595138a8cba5ab9cbee6c8dc3f2d212ceaa5bbff75808eb30eea` |
| Binary in the payload | `{app}\sculta\sculta.exe` |
| Licence | GPL-3.0-or-later (upstream's own `LICENSE`, shipped beside the binary) |
| Modified? | No. The binary is upstream's release artifact, unmodified, so no diff is owed. |

The build downloads the release zip and refuses to package it unless its sha256 equals the
digest above. A different file is a different kernel, and the digest is the only thing that
proves the file is the one that was tested.

## Where the source is offered

The corresponding source is the upstream repository at the tag above. The About page carries
the kernel's name, version and licence, with a control that opens that repository; `CREDITS.md`
in the installed folder names the version, the commit, the asset and its digest. Upstream's
`LICENSE` travels in `{app}\sculta\LICENSE`.

If this build ever ships a binary that is not upstream's own artifact, the diff must be
published and this file must say where.

## How it is wired

`package/launcher.ps1` sets `CONTINUUM_SCULTA` to `{app}\sculta\sculta.exe` before the engine
starts, so the kernel resolves on an install where nothing was added to `PATH`. With no file
there the engine refuses by name (`sculta_missing`) rather than answering with an empty solid.

## The proof in the build

The build installs itself, opens the way the Start Menu shortcut opens it, and then posts a
real plan ring to the running engine's `/v1/solid`. The step fails unless a solid comes back
with a volume, watertight true, genus 0, and the kernel's own wall measurements. That call is
the press-equivalent of «اعمل سوليد» on the installed build, not the module called directly.
