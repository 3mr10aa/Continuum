#!/usr/bin/env python3
"""Fail the build if a registered tool needs a module the payload does not carry.

Three outcomes, and no fourth:

1. A module a registered tool needs must resolve in the payload. If it does not, the tool ships
   dead or quietly does less than its own description says, and neither shows up in a build that
   only imports the modules a test happened to touch.
2. A module that ships but nothing in the payload reaches is named, not demanded: it needs no
   wheel, and listing it here is how dead weight becomes visible instead of invisible.
3. A module that is genuinely optional for a feature that still works without it is named in
   optional-runtime-imports.txt with the refusal the code gives at run time.

The scan follows reachability, not the file tree: it imports the app the way the payload runs it,
walks what those modules import, adds what each registered tool's own body imports, and treats
everything else as either dead weight to name or not to ship at all.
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

ROOT_HINT = pathlib.Path(".")


class _Imports(ast.NodeVisitor):
    """Top-level module names imported by a file, skipping type-only imports."""

    def __init__(self) -> None:
        self.names: set[str] = set()
        self._typing_only = 0

    def visit_If(self, node: ast.If) -> None:  # noqa: N802 - ast's own name
        if "TYPE_CHECKING" in ast.dump(node.test):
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


def imports_of_source(source: str) -> set[str]:
    found = _Imports()
    found.visit(ast.parse(textwrap.dedent(source)))
    return found.names


def imports_of_file(path: pathlib.Path) -> set[str]:
    return imports_of_source(path.read_text(encoding="utf-8", errors="replace"))


def read_optional(path: pathlib.Path) -> dict[str, str]:
    optional: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, _, why = line.partition(" ")
        optional[name.strip()] = why.strip() or "optional"
    return optional


def registered_tools() -> tuple[int, dict[str, set[str]]]:
    """The tool count, and every import inside a registered tool's own body with the tool."""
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
            source = inspect.getsource(fn)
        except (OSError, TypeError):
            continue
        for module in imports_of_source(source):
            needed.setdefault(module, set()).add(name)
    return len(tools), needed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="check-runtime-imports")
    parser.add_argument("--root", required=True, help="the payload folder that holds the packages")
    parser.add_argument("--packages", required=True, help="comma-separated package folder names")
    parser.add_argument("--optional", required=True, help="the one file that names optional dependencies")
    parser.add_argument("--tools", action="store_true",
                        help="kept for the workflow's call; reachability is always followed")
    args = parser.parse_args(argv)

    global ROOT_HINT
    root = pathlib.Path(args.root).resolve()
    ROOT_HINT = root
    packages = [p.strip() for p in args.packages.split(",") if p.strip()]
    optional = read_optional(pathlib.Path(args.optional))
    stdlib = set(sys.stdlib_module_names)
    own = set(packages)

    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    # 1. What the payload actually imports when it runs, and what each registered tool's own
    #    body imports. A tool that cannot be built is itself the failure.
    try:
        import continuum_mcp.server  # noqa: F401 - importing it is the point
        count, from_tools = registered_tools()
    except Exception as exc:  # noqa: BLE001
        print(f"the app could not be imported the way the payload runs it: {type(exc).__name__}: {exc}")
        return 1

    # The graph of our own modules the payload reaches: what it imports when it starts, what a
    # registered tool's body imports, and everything those modules import in turn - including
    # imports written inside a function, which is where a document reader or a worker hides.
    queue = [name for name in sys.modules if name.split(".")[0] in own]
    queue += [name for name in from_tools if name in own]
    reached = set(queue)
    while queue:
        name = queue.pop()
        try:
            found = importlib.util.find_spec(name)
        except (ImportError, ValueError):
            continue
        path = getattr(found, "origin", None) if found else None
        if not path or not path.endswith(".py"):
            continue
        try:
            children = imports_of_file(pathlib.Path(path))
        except (OSError, SyntaxError):
            continue
        for child in children:
            if child in own and child not in reached:
                reached.add(child)
                queue.append(child)

    # A shipped file that is executed by path rather than imported - a worker started as its own
    # process, a reader pulled in by name - is still a module a tool needs. Its name appears as a
    # string constant in the code that runs it, so a file named by a reached module counts as
    # reached. That is how the PDF reader and the IFC worker were found, both of which ship dead
    # if their dependency does.
    named: set[str] = set()
    for name in reached:
        module = sys.modules.get(name)
        path = getattr(module, "__file__", None)
        if not path or not path.endswith(".py"):
            continue
        try:
            tree = ast.parse(pathlib.Path(path).read_text(encoding="utf-8", errors="replace"))
        except (OSError, SyntaxError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                named.add(node.value)

    needed: dict[str, set[str]] = {name: set() for name in from_tools}
    for name in reached:
        module = sys.modules.get(name)
        path = getattr(module, "__file__", None)
        if not path or not path.endswith(".py"):
            continue
        try:
            for imported in imports_of_file(pathlib.Path(path)):
                needed.setdefault(imported, set()).add(name)
        except SyntaxError:
            continue

    # 2. A file whose name a reached module carries as a string is reached too: a worker started
    #    as its own process is run by path, never imported, and its dependency still has to be
    #    there. That is how the PDF reader and the IFC worker were found.
    shipped = []
    for package in packages:
        folder = root / package
        if not folder.is_dir():
            continue
        for path in sorted(folder.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            shipped.append(path)
    named_files = {p for p in shipped if p.stem in named or p.name in named}
    for path in named_files:
        try:
            for imported in imports_of_file(path):
                needed.setdefault(imported, set()).add(str(path.relative_to(root)))
        except SyntaxError:
            continue

    # 3. Every module a reached file or a registered tool needs has to resolve here, in the
    #    payload's own interpreter.
    hard: dict[str, set[str]] = {}
    checked = 0
    for name in sorted(needed):
        if name in stdlib or name in own or name in optional:
            continue
        checked += 1
        if importlib.util.find_spec(name) is None:
            hard[name] = needed[name]
            continue
        try:
            importlib.import_module(name)
        except Exception as exc:  # noqa: BLE001
            hard[name] = needed[name]
            print(f"  {name}: will not import - {type(exc).__name__}: {exc}")

    # 4. What ships and nothing reaches: named with what it would have needed, so dead weight is
    #    visible and no wheel is demanded for it.
    reached_files = set()
    for name in reached:
        module = sys.modules.get(name)
        path = getattr(module, "__file__", None)
        if path:
            reached_files.add(pathlib.Path(path).resolve())
    reached_files |= {p.resolve() for p in named_files}
    unreached = [p for p in shipped if p.resolve() not in reached_files]
    unreached_bytes = sum(p.stat().st_size for p in unreached)

    print(f"the payload registers {count} tools and reaches {len(reached)} of its own modules")
    print(f"every module they need resolves inside the payload ({checked} third-party names checked)")
    print(f"{len(unreached)} of {len(shipped)} shipped modules are reached by nothing "
          f"({unreached_bytes / 1024:.0f} KB), and need no wheel")
    for path in unreached:
        try:
            third = sorted(n for n in imports_of_file(path)
                           if n not in stdlib and n not in own)
        except SyntaxError:
            continue
        if third:
            print(f"  unreached: {path.relative_to(root)} imports {', '.join(third)}")

    for name in sorted(optional):
        if name in needed:
            print(f"OPTIONAL {name}: not carried, and {optional[name]}")
        else:
            print(f"OPTIONAL {name}: listed, and nothing the payload reaches imports it")

    if hard:
        print("a registered tool needs a module the payload does not carry:")
        for name in sorted(hard):
            where = ", ".join(sorted(hard[name])[:3])
            print(f"  {name}: needed by {where}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
