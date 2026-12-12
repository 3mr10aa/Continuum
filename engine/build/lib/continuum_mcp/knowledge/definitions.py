"""Definition map: which file declares a symbol.

Measured reason: for "which component blocks localhost" the right answer came from
SECURITY.md while the file that decides it is web/fetch.py, and for "what happens
when discover gets limit < 1" the answer came from a prompt document instead of
legacy_protocol.py. Text retrieval scores prose about a symbol higher than the
code that defines it, so the citation is corrected from the code itself.
"""
from __future__ import annotations
import ast
import re
from pathlib import Path

def symbol_map(files: list) -> dict:
    """symbol -> path of the file that defines it (classes, functions, module constants)."""
    out = {}
    for path in files:
        try:
            tree = ast.parse(Path(path).read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                out.setdefault(node.name, str(path))
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        out.setdefault(target.id, str(path))
    return out

def symbols_in(query: str, symbols: dict) -> dict:
    """Symbols the question names, matched on whole words."""
    found = {}
    low = query.lower()
    for name, path in symbols.items():
        if len(name) < 4:
            continue
        if re.search(rf"(?<![A-Za-z0-9_]){re.escape(name.lower())}(?![A-Za-z0-9_])", low):
            found[name] = path
    return found
