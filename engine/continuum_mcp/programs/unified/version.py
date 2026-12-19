# SPDX-License-Identifier: GPL-3.0-or-later
"""The program's version, and the string it stamps into what it exports.

The number is the product's, read from version.txt through the package, so an
IFC, BCF or DXF file a person opens in Revit names the release that made it
instead of a number this program made up. Nothing here types a version.
"""
from __future__ import annotations

# The product's one source: version.txt at the application root. Relative, so
# the program travels with the package it lives in.
from ... import __version__ as PRODUCT_VERSION

#: Written into every export's generator field, and reported by the MCP server.
GENERATOR = f"continuum-unified {PRODUCT_VERSION}"

__all__ = ["PRODUCT_VERSION", "GENERATOR"]
