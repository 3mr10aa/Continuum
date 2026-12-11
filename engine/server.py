"""Legacy compatibility entry point for the pre-SDK protocol regression suite.

Production MCP clients should use `continuum-mcp` or `python -m continuum_mcp`.
"""
from continuum_mcp.legacy_protocol import main

if __name__ == "__main__":
    raise SystemExit(main())
