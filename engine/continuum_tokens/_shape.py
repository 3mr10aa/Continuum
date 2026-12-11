"""A deliberately small JSON-Schema shape check.

This is *not* an authorization mechanism - the application authorizes.  It only
answers "could these arguments be what the declared schema says?" so a proposal
that cannot be valid is refused inside the module instead of travelling up.

Supported keywords: ``type``, ``properties``, ``required``,
``additionalProperties`` (boolean), ``items``, ``enum``.  Everything else in a
schema is ignored.  Documented in CONTRACT.md.
"""

from __future__ import annotations

_MAX_DEPTH = 32
_MAX_ITEMS = 1000

_PY_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def check(value, schema, path="$"):
    """Return a list of human-readable problems (empty when the value fits)."""
    problems = []
    _check(value, schema, path, problems, 0)
    return problems


def _check(value, schema, path, problems, depth):
    if depth > _MAX_DEPTH or not isinstance(schema, dict):
        return
    declared = schema.get("type")
    if isinstance(declared, str):
        allowed = [declared]
    elif isinstance(declared, list):
        allowed = [t for t in declared if isinstance(t, str)]
    else:
        allowed = []
    if allowed:
        ok = any(_PY_TYPES.get(t, lambda v: True)(value) for t in allowed)
        if not ok:
            problems.append("%s: expected %s, got %s" % (path, "|".join(allowed), _kind(value)))
            return
    if isinstance(schema.get("enum"), list) and value not in schema["enum"]:
        problems.append("%s: value is not one of %r" % (path, schema["enum"]))
    if isinstance(value, dict):
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        for name in schema.get("required") or []:
            if isinstance(name, str) and name not in value:
                problems.append("%s: missing required property %r" % (path, name))
        extra = schema.get("additionalProperties")
        if extra is False:
            for key in value:
                if key not in props:
                    problems.append("%s: unexpected property %r" % (path, key))
        for key, sub in props.items():
            if key in value:
                _check(value[key], sub, "%s.%s" % (path, key), problems, depth + 1)
    elif isinstance(value, list) and isinstance(schema.get("items"), dict):
        for index, item in enumerate(value[:_MAX_ITEMS]):
            _check(item, schema["items"], "%s[%d]" % (path, index), problems, depth + 1)


def _kind(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__
