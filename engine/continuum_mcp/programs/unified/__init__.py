# SPDX-License-Identifier: GPL-3.0-or-later
"""Unified BIM program: many 2D drawings -> one 3D model -> fixed coordination report."""
from .server import PROGRAM_TOOLS, register_unified_tools

__version__ = "0.1.0"
PROGRAM_NAME = "unified"
PROGRAM_TITLE = "Unified model (DXF/DWG/PDF to 3D, checks, IFC, BCF, app gateway)"
__all__ = ["PROGRAM_TOOLS", "PROGRAM_NAME", "PROGRAM_TITLE", "register_unified_tools"]
