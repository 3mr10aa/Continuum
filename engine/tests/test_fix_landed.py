"""Every change the fix claims has landed, and the guard is shown failing when one has not.

The Phase 4 tree shipped a server that could not start. The fix is a diff, and a diff is a claim:
"this line is now here, this one is gone". Nothing checked the claim, so a tree that was handed
over could be missing a hunk and still look fixed.

The first cut of this file checked each claimed line at the absolute line number the diff names.
That works in the tree the diff was made against, and this is not that tree: the platform shipped
with the fix already in it, laid out differently (the prompt handlers sit near line 448 here, not
295). Absolute numbers would either fail on a correct tree or pass on a wrong one. So the check is
sequential instead: each claimed line must be present, in the diff's order, in the file the diff
names, and a line that is not there fails naming the line the diff put it at. Removed lines must
be gone from the file entirely.

Two of the tests below prove the guard can fail: they run it against a copy of the tree with a
line taken out, and with the old block put back.
"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIFF = Path(os.environ.get("CONTINUUM_FIX_DIFF") or ROOT / "tests" / "fixtures" / "phase4-fixes.diff")
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse(path: Path) -> list[dict]:
    """Each hunk: the file it lands in, where, and the lines that must be there."""
    sections, current = [], None
    for raw in path.read_text(encoding="utf-8").splitlines():
        if raw.startswith("+++ "):
            current = {"path": raw[4:].split("\t")[0].strip(), "hunks": []}
            sections.append(current)
        elif raw.startswith("--- "):
            continue
        elif current is not None and raw.startswith("@@"):
            match = HUNK.match(raw)
            if not match:
                raise AssertionError(f"a hunk header this file cannot read: {raw!r}")
            current["hunks"].append({
                "old_start": int(match.group(1)), "new_start": int(match.group(3)),
                "old": [], "new": [], "header": raw,
            })
        elif current is not None and current["hunks"]:
            hunk = current["hunks"][-1]
            if raw.startswith("+"):
                hunk["new"].append(raw[1:])
            elif raw.startswith("-"):
                hunk["old"].append(raw[1:])
            elif raw.startswith(" ") or raw == "":
                hunk["new"].append(raw[1:])
                hunk["old"].append(raw[1:])
    return [s for s in sections if s["hunks"]]


def locate(root: Path, diff_path: str) -> Path | None:
    """The diff names an absolute path on the machine that made it; find the file it means."""
    parts = Path(diff_path).parts
    for start in range(len(parts)):
        candidate = root.joinpath(*parts[start:])
        if candidate.is_file():
            return candidate
    return None


def _find(lines: list[str], block: list[str], start: int) -> int:
    """Where `block` sits in `lines` at or after `start`, or -1."""
    if not block:
        return start
    first = block[0]
    for index in range(start, len(lines) - len(block) + 1):
        if lines[index] == first and lines[index:index + len(block)] == block:
            return index
    return -1


def claimed_line_problems(root: Path, hunks: list[dict]) -> list[str]:
    """Every line the fix claims, present and in the diff's order, in the file the diff names.

    Line by line rather than block by block: the tree this ships with lays the code out
    differently from the tree the diff was made against, and a contiguous-block match would fail
    on a correct tree. Order is still enforced, so a line that landed in the wrong place, or not
    at all, is a failure naming the line the diff put it at.
    """
    problems = []
    for section in hunks:
        target = locate(root, section["path"])
        if target is None:
            problems.append(f"the fix changes {section['path']}, and no such file is in this tree")
            continue
        lines = target.read_text(encoding="utf-8").splitlines()
        relative = target.relative_to(root)
        cursor = 0
        for hunk in section["hunks"]:
            for offset, claimed in enumerate(hunk["new"]):
                number = hunk["new_start"] + offset
                try:
                    cursor = lines.index(claimed, cursor) + 1
                except ValueError:
                    problems.append(
                        f"{relative}:{number}: the fix puts {claimed.strip()!r} here and the file has no "
                        f"such line after line {cursor}")
    return problems


def removed_line_problems(root: Path, hunks: list[dict]) -> list[str]:
    """A hunk that only adds can land while its deletion is quietly kept."""
    problems = []
    for section in hunks:
        target = locate(root, section["path"])
        if target is None:
            continue
        lines = target.read_text(encoding="utf-8").splitlines()
        relative = target.relative_to(root)
        for hunk in section["hunks"]:
            removed = [line for line in hunk["old"] if line not in hunk["new"]]
            if not removed:
                continue
            if _find(lines, removed, 0) >= 0:
                problems.append(f"{relative}:{hunk['old_start']}: the fix removes {removed[0].strip()!r} "
                                f"and that block is still standing")
    return problems


class FixLandedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hunks = parse(DIFF)

    def test_the_diff_is_readable_and_not_empty(self):
        self.assertTrue(self.hunks, f"no file sections with hunks were read from {DIFF}")
        self.assertTrue(sum(len(s["hunks"]) for s in self.hunks) >= 3,
                        "the diff has fewer hunks than the fix is known to contain; the reader has stopped working")

    def test_every_claimed_line_is_in_the_tree(self):
        problems = claimed_line_problems(ROOT, self.hunks)
        self.assertEqual(problems, [], "\n".join(problems))

    def test_every_removed_line_is_gone(self):
        problems = removed_line_problems(ROOT, self.hunks)
        self.assertEqual(problems, [], "\n".join(problems))

    # -- the guard has teeth ----------------------------------------------
    def copy_of_the_tree(self) -> Path:
        """A copy of this tree with only the files the diff touches."""
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        for section in self.hunks:
            target = locate(ROOT, section["path"])
            if target is None:
                continue
            relative = target.relative_to(ROOT)
            (root / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, root / relative)
        return root

    def test_the_guard_fails_and_names_the_line_when_a_claimed_line_is_missing(self):
        root = self.copy_of_the_tree()
        section = next(s for s in self.hunks if len(s["hunks"]) > 1)
        target = locate(root, section["path"])
        lines = target.read_text(encoding="utf-8").splitlines()
        hunk = section["hunks"][-1]
        added = [line for line in hunk["new"] if line not in hunk["old"]]
        self.assertTrue(added, "the fixture's last hunk adds nothing this test can remove")
        index = lines.index(added[-1])
        del lines[index]  # one line the fix claims is now gone
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        problems = claimed_line_problems(root, self.hunks)
        self.assertTrue(problems, "the guard passed a tree with a claimed line taken out")
        self.assertIn(str(target.relative_to(root)), problems[0], "the failure does not name the file")
        self.assertRegex(problems[0], r":\d+:", "the failure does not name the line")

    def test_the_guard_fails_when_a_removed_block_is_still_standing(self):
        root = self.copy_of_the_tree()
        found = None
        for section in self.hunks:
            for hunk in section["hunks"]:
                if [line for line in hunk["old"] if line not in hunk["new"]]:
                    found = (section, hunk)
                    break
            if found:
                break
        self.assertIsNotNone(found, "the fixture removes nothing, so this test proves nothing")
        section, hunk = found
        target = locate(root, section["path"])
        removed = [line for line in hunk["old"] if line not in hunk["new"]]
        lines = target.read_text(encoding="utf-8").splitlines()
        lines[hunk["old_start"] - 1:hunk["old_start"] - 1] = removed
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        problems = removed_line_problems(root, self.hunks)
        self.assertTrue(problems, "the guard passed a tree with the old block put back")
        self.assertIn(str(target.relative_to(root)), problems[0])


if __name__ == "__main__":
    unittest.main()
