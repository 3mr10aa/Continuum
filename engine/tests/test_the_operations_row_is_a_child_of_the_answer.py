"""The operations row is a child of the answer column, not of the row beside it.

The arrow was moved into the reply branch twice and appeared in no frame either time, because
the branch was right and the level was wrong: it sat inside the answer's HorizontalLayout, a
sibling of the 720px column, in a row that already holds 720 of the space it is given. A row
that overflows does not draw its extra child where anyone can see it, so the picture said
"missing" and the source said "present" - and only the source could be asked which level.

So these tests read the element tree out of the Slint markup itself: who is whose child, and
how much width the children of the reply row claim between them. The frame still decides
whether the pill is visible; this decides whether it was ever in the place a person would look.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "shell-slint" / "src" / "lib.rs"
COLUMN = 720   # the width every answer sits in, so a conversation scrolls as one column


def markup():
    """The source, one line per entry, with comments and string contents blanked for counting."""
    return SOURCE.read_text(encoding="utf-8").split("\n")


def depth_map(lines):
    """The brace depth each line opens at, and the depth it leaves behind."""
    depths = []
    depth = 0
    for line in lines:
        bare = re.sub(r"//.*$", "", line)
        bare = re.sub(r'"[^"]*"', '""', bare)
        depths.append(depth)
        depth += bare.count("{") - bare.count("}")
    return depths


def tree(lines, start, end=None):
    """Every node under `start` (1-based line numbers) as (line, header, depth)."""
    depths = depth_map(lines)
    base = depths[start - 1]
    nodes = []
    last = end or len(lines)
    for number in range(start, last + 1):
        header = lines[number - 1].strip()
        if depths[number - 1] == base + 1 and "{" in header and not header.startswith("//"):
            nodes.append((number, header, base + 1))
    return nodes


def node_end(lines, start):
    """The line that closes the node opened on `start`.

    A node that opens on depth d is closed by the next line that sits at d+1 and is a brace on
    its own: the body of the node is d+1, so its closing brace is the first one at that depth.
    """
    depths = depth_map(lines)
    bare = re.sub(r"//.*$", "", lines[start - 1])
    if bare.count("{") == bare.count("}"):
        return start
    base = depths[start - 1] + 1
    for number in range(start + 1, len(lines) + 1):
        if depths[number - 1] == base and lines[number - 1].strip() == "}":
            return number
    raise AssertionError(f"the element opened on line {start} never closes")


def find(lines, needle, start=1):
    for number in range(start, len(lines) + 1):
        if needle in lines[number - 1] and not lines[number - 1].strip().startswith("//"):
            return number
    raise AssertionError(f"no line contains {needle!r} - the markup this test reads has moved")


def reply_row(lines):
    return find(lines, "if !m.mine : HorizontalLayout")


def answer_column(lines):
    row = reply_row(lines)
    for number, header, _depth in tree(lines, row, node_end(lines, row)):
        if header.startswith("VerticalLayout"):
            return number
    raise AssertionError("the reply row has no column in it")


def test_the_operations_row_is_not_a_child_of_the_reply_row():
    lines = markup()
    row = reply_row(lines)
    children = [header for _n, header, _d in tree(lines, row, node_end(lines, row))]
    assert not any("m.ops" in header for header in children), (
        "the operations row is a child of the HorizontalLayout again: it is a sibling of the "
        "answer column, in a row that already holds the whole width, and it draws outside it")


def test_the_operations_row_is_a_child_of_the_answer_column():
    lines = markup()
    column = answer_column(lines)
    children = [header for _n, header, _d in tree(lines, column, node_end(lines, column))]
    assert any("m.ops.length > 0" in header for header in children), (
        "the answer column holds no operations row: nothing under the reply can open the working")


def test_the_operations_row_sits_after_the_answer_blocks():
    lines = markup()
    column = answer_column(lines)
    end = node_end(lines, column)
    blocks = find(lines, "for b in m.blocks", column)
    ops = find(lines, "if m.ops.length > 0", column)
    assert column < blocks < ops < end, (
        f"column {column}, blocks {blocks}, ops {ops}, end {end}: the row is not after the "
        "answer it belongs to")


def declared_width(lines, node):
    """The widest fixed width anything in this node's subtree declares.

    The pill's 118px is on the Rectangle inside the operations row, not on the row itself, so a
    number read from the row's own line alone would miss the width that pushed it off the edge.
    """
    end = node_end(lines, node)
    widest = 0
    for number in range(node, end + 1):
        bare = re.sub(r"//.*$", "", lines[number - 1])
        for found in re.findall(r"width:\s*(\d+)px", bare):
            widest = max(widest, int(found))
    return widest


def test_the_reply_row_does_not_claim_more_width_than_the_column():
    # The number that made the arrow invisible: 720 for the column plus 118 for the pill is 838
    # in a row that is given 720, so the pill is laid out past the edge and drawn nowhere.
    lines = markup()
    row = reply_row(lines)
    widths = [declared_width(lines, number) for number, _h, _d in tree(lines, row, node_end(lines, row))]
    claimed = sum(widths)
    print(f"reply row: children claim {widths} = {claimed}px in a row of {COLUMN}px")
    assert claimed <= COLUMN, (
        f"the reply row's children claim {widths} = {claimed}px in a row of {COLUMN}px: "
        f"{claimed - COLUMN}px of it is laid out past the edge")
