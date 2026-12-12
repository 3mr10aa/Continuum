"""Generate `surface.py`: one typed wrapper per Autodesk tool.

Why a generated file and not functions built at run time with `exec`: the application's own
security tests read the source of every offered tool (`inspect.getsource`) to prove that no
tool writes the approval record, the automation setting or a provider key. A function built
from a string has no source, so those tests cannot inspect it - which is the right kind of
failure, but the wrong shape of code. Written to a real file, the surface is inspectable, it
is readable in a diff, and a test fails when it and the program's tool table disagree.

Run:  python -m continuum_mcp.programs.autodesk.build_surface          (rewrite surface.py)
      python -m continuum_mcp.programs.autodesk.build_surface --check  (exit 1 if stale)
"""
from __future__ import annotations

import sys
from pathlib import Path

from .gate import AUTODESK_TOOLS, function_name, tool_table

SURFACE = Path(__file__).resolve().parent / "surface.py"
MAX_LINE = 108

HEADER = '''"""The Autodesk program's tool surface: one typed function per tool.

GENERATED - do not edit by hand. `python -m continuum_mcp.programs.autodesk.build_surface`
rewrites this file from the program's own tool table, and `tests/test_autodesk_program.py`
fails when the two disagree, so the surface cannot drift from the tools it offers.

Each function's signature is the tool's own arguments, because the MCP SDK derives the schema
a client reads from it. A single `payload: dict` wrapper would have shown all forty tools as
"one object" and thrown away the schemas the program already carries.

`ticket` and `answers` are the application's gate, not the tool's: a tool that writes returns
{status: needs_answers, ticket, questions} on its first call and acts only when called again
with the ticket and the answers. Nothing is written before that.
"""
from __future__ import annotations

from typing import Any

from .gate import dispatch
'''

_ANNOTATIONS = {"string": "str", "integer": "int", "number": "float",
                "boolean": "bool", "object": "dict", "array": "list"}


def _signature(name: str, parameters: list, writes: bool = False) -> str:
    """One line when it fits, wrapped under the opening bracket when it does not."""
    head = "def " + function_name(name) + "("
    tokens = [field + ": " + annotation + " = None" for field, annotation in parameters]
    if writes:
        # A write carries its plan through the surface. Without this the gate could not be given
        # the plan at all, and the tool would be a write nobody could gate.
        tokens += ["plan: dict | None = None"]
    tokens += ['ticket: str = ""', "answers: dict | None = None"]
    indent = " " * len(head)
    lines, current = [], head
    for index, token in enumerate(tokens):
        piece = token + (", " if index < len(tokens) - 1 else ")")
        if current != head and len(current) + len(piece) > MAX_LINE:
            lines.append(current.rstrip())
            current = indent + piece
        else:
            current += piece
    lines.append(current.rstrip())
    return "\n".join(lines) + " -> dict:"


def render() -> str:
    parts = [HEADER]
    for spec in tool_table():
        name = spec["name"]
        properties = (spec.get("inputSchema") or {}).get("properties") or {}
        parameters = [(field, _ANNOTATIONS.get((meta or {}).get("type"), "Any"))
                      for field, meta in properties.items()]
        pairs = ", ".join(repr(field) + ": " + field for field, _ in parameters)
        description = (spec.get("description") or "").replace('"""', "'''")
        parts.append(
            "\n\n" + _signature(name, parameters, writes=AUTODESK_TOOLS[name] == "mutate") + "\n"
            + '    """' + description + "\n\n"
            + "    " + AUTODESK_TOOLS[name] + " tool.\n"
            + '    """\n'
            + "    return dispatch(" + repr(name) + ", {" + pairs
            + (", 'plan': plan" if (AUTODESK_TOOLS[name] == "mutate" and pairs) else
               ("'plan': plan" if AUTODESK_TOOLS[name] == "mutate" else ""))
            + "}, ticket=ticket, answers=answers)\n"
        )
    return "".join(parts)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    text = render()
    if "--check" in argv:
        current = SURFACE.read_text(encoding="utf-8") if SURFACE.exists() else ""
        if current != text:
            print("surface.py is stale; run python -m continuum_mcp.programs.autodesk.build_surface")
            return 1
        print("surface.py matches the program's tool table")
        return 0
    SURFACE.write_text(text, encoding="utf-8")
    print(f"wrote {SURFACE} ({len(text)} bytes, {len(tool_table())} tools)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
