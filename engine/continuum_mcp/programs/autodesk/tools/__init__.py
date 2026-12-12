"""Unified Autodesk MCP server (Agentic BIM backbone)."""
def _read_version(_here: str) -> str:
    """This component's version comes from the version.txt beside it, never from
    a literal: a typed number drifts from what the package actually is."""
    from pathlib import Path

    candidate = Path(_here).with_name("version.txt")
    try:
        text = candidate.read_text(encoding="utf-8").strip()
        if text:
            return text
    except OSError:
        pass
    return "0.0.0+unknown"


__version__ = _read_version(__file__)

