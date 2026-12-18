#!/usr/bin/env python3
"""Fail the build if the payload's own code imports something the payload does not carry.

A feature whose dependency is missing does not fail the build, does not fail a test that
skips, and does not fail until the person's machine refuses - which is how IFC reading
shipped inert while the suite stayed green. This walks the code that ships, collects every
top-level import, and asks this interpreter - the payload's own - whether it resolves.

A dependency that is genuinely optional is named, with the reason the code that needs it
gives at run time, in optional-runtime-imports.txt: one place, read here, and printed as an
OPTIONAL line so it appears in the log of every build rather than in a try/except that fails
quietly on a machine nobody is watching.
"""
from __future__ import annotations

import argparse
import ast
import importlib.util
import pathlib
import sys


class _Imports(ast.NodeVisitor):
    """Top-level module names imported by a file, skipping type-only imports."""

    def __init__(self) -> None:
        self.names: set[str] = set()
        self._typing_only = 0

    def visit_If(self, node: ast.If) -> None:  # noqa: N802 - ast's own name
        test = ast.dump(node.test)
        if "TYPE_CHECKING" in test:
            # An import under `if TYPE_CHECKING:` never runs, so it needs no wheel.
            self._typing_only += 1
            for child in node.orelse:
                self.visit(child)
            self._typing_only -= 1
            return
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:  # noqa: N802
        if not self._typing_only:
            for alias in node.names:
                self.names.add(alias.name.split(".")[0])

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:  # noqa: N802
        if not self._typing_only and node.level == 0 and node.module:
            self.names.add(node.module.split(".")[0])


def imports_of(path: pathlib.Path) -> set[str]:
    found = _Imports()
    found.visit(ast.parse(path.read_text(encoding="utf-8", errors="replace"), filename=str(path)))
    return found.names


def read_optional(path: pathlib.Path) -> dict[str, str]:
    optional: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, _, why = line.partition(" ")
        optional[name.strip()] = why.strip() or "optional"
    return optional


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="check-runtime-imports")
    parser.add_argument("--root", required=True, help="the payload folder that holds the packages")
    parser.add_argument("--packages", required=True, help="comma-separated package folder names")
    parser.add_argument("--optional", required=True, help="the one file that names optional dependencies")
    args = parser.parse_args(argv)

    root = pathlib.Path(args.root)
    packages = [p.strip() for p in args.packages.split(",") if p.strip()]
    optional = read_optional(pathlib.Path(args.optional))
    stdlib = set(sys.stdlib_module_names)
    own = set(packages)

    missing: dict[str, set[str]] = {}
    seen: set[str] = set()
    files = 0
    for package in packages:
        folder = root / package
        if not folder.is_dir():
            print(f"no package at {folder}")
            return 1
        for path in sorted(folder.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            # The payload strips tests, and the examples are scripts a developer runs from a
            # checkout rather than part of what the app imports. Neither is what ships running.
            if path.name == "conftest.py" or path.name.startswith("test_"):
                continue
            if {"tests", "test", "examples"} & set(path.parts):
                continue
            files += 1
            try:
                names = imports_of(path)
            except SyntaxError as exc:
                print(f"cannot parse {path}: {exc}")
                return 1
            # A folder with no __init__.py is a script bundle: its files import each other by
            # plain name because the folder is put on sys.path when one of them runs. A
            # neighbour there is not a dependency the payload has to carry.
            bundle = set()
            if not (path.parent / "__init__.py").exists():
                bundle = {other.stem for other in path.parent.glob("*.py")}
            for name in names:
                if name in stdlib or name in own or name in seen or name in bundle:
                    continue
                seen.add(name)
                if importlib.util.find_spec(name) is not None:
                    continue
                missing.setdefault(name, set()).add(str(path.relative_to(root)))

    for name in sorted(optional):
        if name in missing:
            where = ", ".join(sorted(missing[name])[:3])
            print(f"OPTIONAL {name}: not carried, and {optional[name]} (needed by {where})")
        else:
            print(f"OPTIONAL {name}: listed as optional, but the payload carries it - drop the line")

    hard = {name: where for name, where in missing.items() if name not in optional}
    if hard:
        print("the payload imports something it does not carry:")
        for name in sorted(hard):
            print(f"  {name}: needed by {', '.join(sorted(hard[name])[:3])}")
        return 1
    print(
        f"every import the payload's code needs resolves inside the payload "
        f"({len(seen)} names across {files} files, {len(optional)} declared optional)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
