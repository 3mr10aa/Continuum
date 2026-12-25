# SPDX-License-Identifier: GPL-3.0-or-later
"""No network for this process: every way out of it raises instead of connecting.

`tools/prove-vendored-rvt.sh` has to read a Revit file with the network closed. On Linux it
closes the network with `unshare -rn`, which is a namespace and the real thing. Windows has no
such tool, so on Windows the network is closed here: this module is put on `PYTHONPATH`, the
`site` module imports it before anything else runs, and every socket that would leave the
process raises `OSError` naming what it tried to reach.

It is not a firewall: a program that opens a raw device or calls a native library directly
would get past it. What it does prove is that the read itself - Python, the wheel, the reader's
own extension - asked for no connection, because if it had, it would have got this error.
"""
import socket

_REAL_CONNECT = socket.socket.connect
_REAL_CONNECT_EX = socket.socket.connect_ex


def _refuse(what):
    raise OSError(f"blocked by the proof's sitecustomize: this process may not {what}")


def connect(self, address):
    _refuse(f"connect to {address!r}")


def connect_ex(self, address):
    _refuse(f"connect to {address!r}")


socket.socket.connect = connect
socket.socket.connect_ex = connect_ex
socket.create_connection = lambda address, *args, **kwargs: _refuse(f"connect to {address!r}")
socket.getaddrinfo = lambda *args, **kwargs: _refuse(f"resolve {args[0] if args else '?'!r}")
