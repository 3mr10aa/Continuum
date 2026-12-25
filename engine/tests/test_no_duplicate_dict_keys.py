"""One key, one value. A dict literal that writes the same key twice is a line that lies.

The defect this pins: a branch carried

    "curved_walls": plan["curved_walls"],
    "curved_walls": _curved_walls_with_length(plan["curved_walls"]),

in the same literal. Python takes the last one and says nothing, so the first line was written,
read as working, and had no effect at all - a value that is written and never arrives. It was
found in a merge conflict, not by a check, which is the reason this file exists.

The scan is over the literal keys the parser can see. A key that arrives through `**mapping`
cannot be compared this way and is not claimed to be checked.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: The files this check covers. Widening it is the point of writing it as a list.
SCANNED = (
    ROOT / "continuum_mcp" / "reader" / "model.py",
    ROOT / "continuum_mcp" / "programs" / "unified" / "dxf_reader.py",
)


def duplicate_keys(path: Path) -> list[tuple[int, str]]:
    """Every repeated literal key in one file, as (line of the repeat, key)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        seen: dict[object, int] = {}
        for key in node.keys:
            if not isinstance(key, ast.Constant) or isinstance(key.value, (bool, type(None))):
                continue
            if key.value in seen:
                found.append((key.lineno, repr(key.value)))
            else:
                seen[key.value] = key.lineno
    return found


def test_no_dict_literal_writes_the_same_key_twice():
    problems = []
    for path in SCANNED:
        for line, key in duplicate_keys(path):
            problems.append(f"{path.relative_to(ROOT)}:{line}: {key} is written twice in one dict")
    assert not problems, (
        "a dict literal writes the same key twice, so one of the two values never arrives:\n  "
        + "\n  ".join(problems))


def test_the_check_can_fail():
    """A check that cannot fail is a check nobody has to satisfy."""
    sample = ast.parse('x = {"a": 1, "b": 2, "a": 3}\n')
    keys = [k.value for node in ast.walk(sample) if isinstance(node, ast.Dict) for k in node.keys]
    assert keys.count("a") == 2, "the parser no longer reports both copies of a repeated key"
