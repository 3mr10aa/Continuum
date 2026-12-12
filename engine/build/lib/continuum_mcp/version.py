"""The application's version, in one place.

pyproject.toml owns the number. Everything that reports a version reads it from the installed
metadata, so a wheel built from this tree reports the version it was built as, and a source
checkout says so rather than inventing one. The MCP serverInfo used to report the SDK's version,
which sent anyone debugging a version problem to the wrong package.
"""
from importlib.metadata import PackageNotFoundError, version as _installed

DISTRIBUTION = "continuum-unified-mcp"


def app_version() -> str:
    try:
        return _installed(DISTRIBUTION)
    except PackageNotFoundError:
        return "0.0.0+source"
