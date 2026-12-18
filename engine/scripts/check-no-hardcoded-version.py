#!/usr/bin/env python3
"""Fail the build if a version number is written into a source file.

A number typed into code drifts from the number the package actually is, and
then a release reports a version that is not running. The single source is
version.txt; this guard is what keeps it single.
"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

# A version assigned as a literal in code.
PATTERNS = [
    # python
    re.compile(r"""__version__\s*=\s*["']\d+\.\d+"""),
    re.compile(r"""^\s*version\s*=\s*["']\d+\.\d+""", re.MULTILINE),
    re.compile(r"""VERSION\s*=\s*\(\s*\d+\s*,"""),
    # json / yaml / toml / iss: "version": "1.2.3", version: 1.2.3, AppVersion=1.2.3
    re.compile(r"""["']version["']\s*:\s*["']\d+\.\d+""", re.IGNORECASE),
    re.compile(r"""^\s*version\s*:\s*\d+\.\d+""", re.MULTILINE | re.IGNORECASE),
    re.compile(r"""^\s*(?:App)?Version\s*=\s*\d+\.\d+""", re.MULTILINE | re.IGNORECASE),
    # powershell
    re.compile(r"""\$\w*[Vv]ersion\s*=\s*["']\d+\.\d+"""),
]

# Any identifier that ends in "version", assigned a literal at the start of a
# line, so a product number cannot hide behind a prefix (PROGRAM_VERSION = "0.1",
# BUILD_VERSION = "2.0"). The patterns above would miss those.
NAME_PATTERN = re.compile(
    r"""^\s*([A-Za-z_][A-Za-z0-9_]*[Vv][Ee][Rr][Ss][Ii][Oo][Nn])\s*=\s*["']\d+\.\d+""", re.MULTILINE
)

# A format's own version is not the product's, and one of them has to be typed:
# the glTF spec requires "2.0" in every file it writes. Named here by file and
# by identifier, so it cannot be widened by renaming something else, and so a
# second such literal anywhere else still fails the build.
SPEC_VERSION_LITERALS = {
    # glTF: the spec requires asset.version "2.0" in every file the exporter writes.
    ("continuum_mcp/programs/unified/export_glb.py", "GLTF_ASSET_VERSION"),
    # UTCP: the protocol manual and wire versions this engine speaks, not the product's.
    ("continuum_mcp/utcp.py", "MANUAL_VERSION"),
    ("continuum_mcp/utcp.py", "UTCP_VERSION"),
    # The retired seed server's own wire version, which its serverInfo reports.
    ("continuum_mcp/drawing/legacy/server.py", "WIRE_VERSION"),
}

SKIP_DIRS = {".git", "__pycache__", "build", "dist", ".venv", "node_modules", "data", "models"}
SKIP_FILES = {"version.txt", "check-no-hardcoded-version.py"}
# A lock file pins versions by design; it is not a source of the product's own.
LOCK_FILES = {"cargo.lock", "package-lock.json", "poetry.lock", "pipfile.lock", "uv.lock", "pnpm-lock.yaml"}
TEXT_SUFFIXES = {".py", ".ps1", ".psm1", ".iss", ".toml", ".json", ".yaml", ".yml", ".cfg"}


def main() -> int:
    hits = []
    for path in ROOT.rglob("*"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.name in SKIP_FILES or path.name.lower() in LOCK_FILES:
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for pattern in PATTERNS:
            for match in pattern.finditer(text):
                line = text[: match.start()].count("\n") + 1
                line_text = text.splitlines()[line - 1] if text else ""
                # A protocol or fixture version is not the product's version. The
                # marker is explicit and local, so it cannot silence a whole file.
                if "version-literal: ok" in line_text:
                    # The marker exists for components, docs and fixtures. It must
                    # never silence the product's own modules.
                    product = path.relative_to(ROOT).parts[:1]
                    if product and product[0] in {"continuum_mcp", "shell"}:
                        hits.append(
                            f"{path.relative_to(ROOT)}:{line + 1}: the marker is not allowed in a product module"
                        )
                        continue
                    continue
                hits.append(f"{path.relative_to(ROOT)}:{line}: {match.group(0).strip()}")
        # The same check, for a number hidden behind a name that ends in "version".
        # Python only: in a tool config, python_version = "3.11" is the toolchain's,
        # and the product's own "version" key in JSON/TOML is already covered above.
        if path.suffix.lower() != ".py":
            continue
        rel = path.relative_to(ROOT).as_posix()
        reported = {h.split(":")[0] + ":" + h.split(":")[1] for h in hits}
        for match in NAME_PATTERN.finditer(text):
            line = text[: match.start()].count("\n") + 1
            line_text = text.splitlines()[line - 1] if text else ""
            if f"{rel}:{line}" in reported:
                continue
            if "version-literal: ok" in line_text:
                product = path.relative_to(ROOT).parts[:1]
                if product and product[0] in {"continuum_mcp", "shell"}:
                    hits.append(f"{rel}:{line + 1}: the marker is not allowed in a product module")
                continue
            if (rel, match.group(1)) in SPEC_VERSION_LITERALS:
                continue
            hits.append(f"{rel}:{line}: {match.group(0).strip()}")
    # One file only: a copy inside the package would be a second source for the
    # same number, and the two disagree at the first release.
    duplicates = [
        p for p in ROOT.rglob("version.txt")
        if p.parent.name == "continuum_mcp" and p.parent != ROOT
    ]
    # The shell executable installs one level below the canonical file.
    # Check source and staged installer trees, including ignored build outputs.
    for shell in (ROOT / "shell", ROOT.parent / "shell", ROOT.parent / "package" / "shell"):
        duplicates.extend(shell.rglob("version.txt"))
    for dup in duplicates:
        hits.append(f"{dup}: a second copy of the product version")

    if hits:
        print("hardcoded version found - the only source is version.txt:")
        for hit in hits:
            print("  " + hit)
        return 1
    print("no hardcoded version in any source file")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
