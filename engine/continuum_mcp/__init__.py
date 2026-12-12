"""CONTINUUM Unified Autodesk MCP Server - base protocol package."""

# One source for the product version: version.txt at the application root, which
# is the same file pyproject.toml builds from. A number typed into code drifts
# from the number the package actually is, and then the health endpoint names a
# release that is not running.
from pathlib import Path as _Path

VERSION_FILE = "version.txt"


def _read_version() -> str:
    root = _Path(__file__).resolve().parent.parent / VERSION_FILE
    beside = _Path(__file__).with_name(VERSION_FILE)
    for candidate in (root, beside):
        if not candidate.exists():
            continue
        # A file that exists and cannot be read is an error, not a reason to
        # fall through to a different answer.
        text = candidate.read_text(encoding="utf-8").strip()
        if not text:
            raise RuntimeError(f"{candidate} is empty: the version has no source")
        return text
    try:
        from importlib.metadata import version as _v

        return _v("continuum-mcp")
    except Exception:
        return "0.0.0+unknown"


__version__ = _read_version()
