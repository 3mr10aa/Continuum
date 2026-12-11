"""`python -m autodesk_mcp`: the program's own stdio server, kept for compatibility.

It serves the same forty tools the application serves, from the same module - this is an
entry point, not a second implementation. A client that still points at `autodesk_mcp` gets
the program alone; a client that points at the application gets these tools plus the
platform's thirty and the drawing server's twenty.
"""
from continuum_mcp.programs.autodesk.tools.server import main

raise SystemExit(main())
