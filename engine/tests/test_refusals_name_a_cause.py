"""Every refusal names a real cause.

Amr's rule, in his words, is that a control which cannot work must say why rather than look
alive. The same rule applies to a refusal: "Denied." tells a person nothing they can act on,
and it tells the log nothing either. So this walks the tree's own raise statements and
fails on any refusal whose message is a bare verdict.

What counts as a cause: at least three words, and not only the verdict words below. A
message with a placeholder still counts, because the sentence around the placeholder is
where the cause lives.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parent.parent / "continuum_mcp"

# The refusals a person or a client actually reads: the gate, the workspace, the key
# store, voice and the policy engine. Internal drawing and parser errors are not in this
# set on purpose - they reach a log or a tool result, and judging them here would make the
# test about every sentence in the tree rather than about the ones Amr sees.
REFUSAL_CLASSES = {
    "PolicyDenied", "ApprovalRequired", "PermissionDenied", "KeyStoreError",
    "VoiceError", "PolicyError", "ToolError", "RequestTooLarge",
}

# A message made only of these says nothing. Kept short on purpose: a longer list would
# start excusing real sentences.
BARE_VERDICTS = {
    "denied", "denied.", "error", "error.", "failed", "failed.", "not allowed",
    "not allowed.", "invalid", "invalid.", "refused", "refused.", "unknown error",
    "bad request", "bad request.", "forbidden", "forbidden.",
}


def _message_of(node: ast.Raise):
    """The first string argument of the exception this raise builds, if it has one."""
    exc = node.exc
    if not isinstance(exc, ast.Call):
        return None
    name = ""
    if isinstance(exc.func, ast.Name):
        name = exc.func.id
    elif isinstance(exc.func, ast.Attribute):
        name = exc.func.attr
    if name not in REFUSAL_CLASSES:
        return None
    if not exc.args:
        return None
    # More than one argument means the exception is structured - HubError(step, reason,
    # detail) builds its sentence in __init__ - so the cause lives in the other fields and
    # the first one is a label, not a message. Judging those here would be reading half a
    # sentence and calling it a bad one.
    if len(exc.args) > 1:
        return None
    first = exc.args[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        return first.value
    if isinstance(first, ast.JoinedStr):
        # An f-string: each interpolation stands for a value the caller supplies, so it
        # counts as one token of the sentence rather than as nothing.
        parts = []
        for part in first.values:
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                parts.append(part.value)
            else:
                parts.append(" {} ")
        return "".join(parts)
    return None


def _refusals():
    for path in sorted(PACKAGE.rglob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError as exc:  # a file that will not parse is its own problem
            pytest.fail(f"{path}: {exc}")
        for node in ast.walk(tree):
            if not isinstance(node, ast.Raise):
                continue
            message = _message_of(node)
            if message is None:
                continue
            yield path.relative_to(PACKAGE.parent), node.lineno, message


def test_every_refusal_names_a_cause():
    offenders = []
    for where, line, message in _refusals():
        stripped = message.strip()
        words = [w for w in stripped.replace(":", " ").split() if w]
        bare = stripped.lower().rstrip(".!") in {b.rstrip(".!") for b in BARE_VERDICTS}
        if len(words) < 3 or bare:
            offenders.append(f"{where}:{line} -> {message!r}")
    assert not offenders, "refusals that name no cause:\n  " + "\n  ".join(offenders)


def test_the_walk_sees_the_refusals_at_all():
    """A test that finds nothing passes for the wrong reason."""
    found = list(_refusals())
    assert len(found) > 20, f"only {len(found)} refusals found; the walk is not seeing the tree"
    classes = {c for c in REFUSAL_CLASSES if any(c in p.read_text(encoding="utf-8")
                                                 for p in PACKAGE.rglob("*.py"))}
    assert len(classes) >= 4, f"only {sorted(classes)} appear in the tree; the set has drifted"
