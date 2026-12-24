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
# The product package reads its version from a version.txt one level above it: in the payload
# that is <app>\version.txt, and in a checkout it is engine\version.txt. Either place is a
# source of the product's number, so either place has to carry the build's number. A stale
# one there is the trap this closes - the app would report it and the updater would offer the
# same update forever. Component packages keep their own version.txt beside themselves
# (continuum_tokens is 1.0.0, the Autodesk tools are 0.3.0); those are not this number.
PRODUCT_PACKAGE = "continuum_mcp"

SPEC_VERSION_LITERALS = {
    # glTF: the spec requires asset.version "2.0" in every file the exporter writes.
    ("continuum_mcp/programs/unified/export_glb.py", "GLTF_ASSET_VERSION"),
    # UTCP: the protocol manual and wire versions this engine speaks, not the product's.
    ("continuum_mcp/utcp.py", "MANUAL_VERSION"),
    ("continuum_mcp/utcp.py", "UTCP_VERSION"),
    # The retired seed server's own wire version, which its serverInfo reports.
    ("continuum_mcp/drawing/legacy/server.py", "WIRE_VERSION"),
    # LibreDWG's own release, which the DWG converter is pinned to. It is the component's
    # number, not the product's: it names the archive that gets downloaded and hashed, and it
    # is read by the round-trip script from this one place. Left out of this list the guard
    # fails the build four minutes in, before anything is built.
    ("continuum_mcp/local_runtime/libredwg.py", "LIBREDWG_VERSION"),
    # The Design Automation record's own format version: bumped when a field in a saved
    # WorkItem changes meaning. It is the shape of a record on disk, not the product's
    # number, and the product's number lives in version.txt alone.
    ("continuum_mcp/da_core.py", "RECORD_VERSION"),
}

SKIP_DIRS = {".git", "__pycache__", "build", "dist", ".venv", "node_modules", "data", "models"}
# A skip is a claim that the scan must not read this file, and a skip with no reason is how a
# list becomes a storeroom. Every entry carries its reason and the evidence that keeps it alive:
# `trips` means the file still carries a version literal, so the entry is load-bearing and
# removing it turns the build red; `unreachable` means the scan cannot read the file at all,
# because its suffix is not one the guard reads, so the entry is structural and is checked
# against that fact instead. A reasonless entry, an entry naming no file in the tree, or an
# entry whose evidence has gone all fail the build - the last one is a skip nobody needs.
SKIP_FILES = {
    "version.txt": (
        "the source of the number, not a copy of it: the guard compares this file with the "
        "build's number, and .txt is not a suffix the scan reads",
        "unreachable",
    ),
    "check-no-hardcoded-version.py": (
        "the guard's own patterns are written out as regular expressions in it, and its "
        "comment on the json forms reads as a version assignment to its own scan",
        "trips",
    ),
    "WHEELS.json": (
        "the vendored Revit wheel's own record: a third-party component's number, its filename "
        "and its sha256. Held together with the wheel by tests/test_vendored_rvt.py, which "
        "fails when the two disagree",
        "trips",
    ),
}
# A lock file pins versions by design; it is not a source of the product's own.
LOCK_FILES = {"cargo.lock", "package-lock.json", "poetry.lock", "pipfile.lock", "uv.lock", "pnpm-lock.yaml"}
TEXT_SUFFIXES = {".py", ".ps1", ".psm1", ".iss", ".toml", ".json", ".yaml", ".yml", ".cfg"}


def _trips(text: str) -> bool:
    """Whether any pattern in this guard would read this text as a version literal."""
    return any(p.search(text) for p in PATTERNS) or bool(NAME_PATTERN.search(text))


def audit_skips(root: pathlib.Path, skips: dict | None = None) -> list[str]:
    """Every skip has to earn itself, or the list is where exemptions go to be forgotten."""
    problems: list[str] = []
    for name, entry in sorted((skips or SKIP_FILES).items()):
        reason, evidence = entry
        if not str(reason or "").strip():
            problems.append(f"{name}: skipped with no reason")
        found = [p for p in root.rglob(name) if not any(part in SKIP_DIRS for part in p.parts)]
        if not found:
            problems.append(f"{name}: skipped, and no file of that name is in the tree - delete the entry")
            continue
        if evidence == "unreachable":
            reachable = [
                p for p in found
                if p.suffix.lower() in TEXT_SUFFIXES and p.name.lower() not in LOCK_FILES
            ]
            if reachable:
                problems.append(
                    f"{name}: skipped as unreachable, and the scan would read "
                    f"{reachable[0].relative_to(root).as_posix()}"
                )
            continue
        if evidence != "trips":
            problems.append(f"{name}: skipped with an evidence kind this guard does not know: {evidence!r}")
            continue
        tripped = False
        for p in found:
            try:
                if _trips(p.read_text(encoding="utf-8")):
                    tripped = True
                    break
            except (OSError, UnicodeDecodeError):
                continue
        if not tripped:
            problems.append(
                f"{name}: skipped so a version literal would not be read, and it carries none "
                f"- delete the entry"
            )
    return problems


def build_version() -> str:
    """The number this build is, from the one place that decides it."""
    repo = ROOT.parent
    cargo = repo / "shell-slint" / "Cargo.toml"
    if cargo.exists():
        found = re.search(r'(?ms)^\[package\].*?^version\s*=\s*"([^"]+)"', cargo.read_text(encoding="utf-8"))
        if found:
            return found.group(1)
    stamped = repo / "package" / "version.txt"
    if stamped.exists():
        return stamped.read_text(encoding="utf-8").strip()
    raise SystemExit("cannot tell what version this build is: no shell-slint/Cargo.toml and no package/version.txt")


def main() -> int:
    problems = audit_skips(ROOT)
    if problems:
        print("the version guard's skip list no longer earns its entries:")
        for problem in problems:
            print("  " + problem)
        return 1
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
    # Every file the product would read as its own version has to carry this build's number.
    # Not every version.txt in the tree: the components' own are theirs, and this rule must not
    # reach them. What it does reach is the stale one: engine/version.txt said 0.2.5 while the
    # build was 0.4.6, so importing the engine from a checkout reported a release that is not
    # running, and a packaging change that put the engine under <app>\engine\ would have made
    # the app report it and offer the same update for ever.
    wanted = build_version()
    for source in (ROOT / "version.txt", ROOT / PRODUCT_PACKAGE / "version.txt"):
        if not source.exists():
            continue
        said = source.read_text(encoding="utf-8").strip()
        if said != wanted:
            try:
                named = source.relative_to(ROOT.parent).as_posix()
            except ValueError:
                named = str(source)
            hits.append(
                f"{named}: the product reads this file as its version, and it says "
                f"{said!r} while this build is {wanted!r}"
            )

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
    # What the package itself reports, from this tree. The file above is the source; this is
    # the answer the app would give, and the two disagreeing is the defect.
    import subprocess
    import sys

    said = subprocess.run(
        [sys.executable, "-c", "import continuum_mcp; print(continuum_mcp.__version__)"],
        cwd=str(ROOT), capture_output=True, text=True,
    )
    if said.returncode != 0:
        print("the engine could not be imported to say its version:")
        print(said.stderr.strip())
        return 1
    reported = said.stdout.strip()
    if reported != wanted:
        print("the engine reports a version that is not this build's:")
        print(f"  engine reports {reported!r}, and this build is {wanted!r}")
        return 1
    print(f"no hardcoded version in any source file, and the engine reports {reported}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
