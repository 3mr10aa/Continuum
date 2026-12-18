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
import importlib
import importlib.util
import inspect
import pathlib
import sys
import textwrap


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


ROOT_HINT = pathlib.Path(".")


def tool_imports() -> tuple[int, dict[str, set[str]]]:
    """Every import inside a registered tool's own body, with the tool that needs it.

    This is where the dead ones hide: the import is lazy, inside the call, so the module
    imports fine and the tool only fails when a person uses it. A build can be green, CHECK 2
    can be green, and the tool can be unable to work at all.
    """
    # The payload's own root, so this works the same in a checkout as in the payload.
    if str(ROOT_HINT) not in sys.path:
        sys.path.insert(0, str(ROOT_HINT))
    from continuum_mcp import server as engine_server

    registry = engine_server.tool_registry()
    tools = registry._tool_manager.list_tools()
    needed: dict[str, set[str]] = {}
    for tool in tools:
        fn = getattr(tool, "fn", None) or getattr(tool, "func", None)
        if fn is None:
            continue
        name = getattr(tool, "name", None) or getattr(fn, "__name__", "?")
        try:
            source = textwrap.dedent(inspect.getsource(fn))
        except (OSError, TypeError):
            continue
        found = _Imports()
        found.visit(ast.parse(source))
        for module in found.names:
            needed.setdefault(module, set()).add(name)
    return len(tools), needed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="check-runtime-imports")
    parser.add_argument("--root", required=True, help="the payload folder that holds the packages")
    parser.add_argument("--packages", required=True, help="comma-separated package folder names")
    parser.add_argument("--optional", required=True, help="the one file that names optional dependencies")
    parser.add_argument("--tools", action="store_true",
                        help="also import every module a registered tool's own body needs")
    args = parser.parse_args(argv)

    root = pathlib.Path(args.root)
    global ROOT_HINT
    ROOT_HINT = root.resolve()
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

    # The registered tools, by what their own bodies import. A lazy import is invisible to the
    # module-level walk above only in the sense that nothing exercises it; here it is imported
    # for real, in this interpreter, which is the payload's.
    if args.tools:
        try:
            count, needed = tool_imports()
        except Exception as exc:  # noqa: BLE001 - the registry not loading is itself the failure
            print(f"the tool registry could not be built: {type(exc).__name__}: {exc}")
            return 1
        print(f"the payload registers {count} tools; checking what each one's own body imports")
        for name in sorted(needed):
            if name in stdlib or name in own or name in optional:
                continue
            if importlib.util.find_spec(name) is None:
                hard.setdefault(name, set()).update(needed[name])
                continue
            try:
                importlib.import_module(name)
            except Exception as exc:  # noqa: BLE001 - a module that will not import is the finding
                hard.setdefault(name, set()).update(needed[name])
                print(f"  {name}: will not import - {type(exc).__name__}: {exc}")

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
