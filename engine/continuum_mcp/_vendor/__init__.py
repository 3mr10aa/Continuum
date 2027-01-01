# SPDX-License-Identifier: GPL-3.0-or-later
"""Payload that ships inside the engine because a clean machine has no network.

`wheels/` holds the compiled readers the engine needs and cannot build, with `WHEELS.json`
recording the bytes that were put there. `revit_wheel` is the loader for the one that matters
to the .rvt path: it checks the wheel's hash, unpacks it into the user's cache once, and
imports it from there. Nothing in this package is installed with pip at run time.
"""
