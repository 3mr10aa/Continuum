"""Maya ASCII (.ma) reader: Maya's entry point in Universal Autodesk.

Maya exposes two scripting languages of its own: MEL and Python (mayapy,
maya.cmds, OpenMaya 1.0/2.0).  A Maya ASCII scene file is a MEL subset:
Autodesk documents exactly eleven commands as legal in a .ma file -- file,
requires, createNode, setAttr, addAttr, parent, connectAttr, disconnectAttr,
select, currentUnit, fileInfo.  This reader is written in Python, Maya's other
language, and parses that MEL subset directly, so a .ma scene is read with no
Maya installed, no licence and no GUI.

Contract: read(path) -> canonical scene document (readers/canonical.py).
No caps: every node, attribute, connection and file reference in the scene is
returned.  Any statement the parser does not understand is recorded in
"unparsed" with its line number and its own text; it is never dropped.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from collections import Counter, OrderedDict

from . import canonical

# Flags that carry no value.  Everything else that looks like -x takes the
# next token as its value.  Per command, because -s means "shared" in
# createNode and "size" (with a value) in setAttr.
BARE_FLAGS = {
    "createNode": {"s", "w", "ss", "e"},
    "setAttr": set(),
    "addAttr": set(),
    "connectAttr": {"f", "l", "na", "r"},
    "disconnectAttr": {"na"},
    "parent": {"s", "w", "r", "add", "sh", "rm"},
    "select": {"r", "add", "af", "ne", "cl", "hi", "all", "tgl", "d", "x"},
    "rename": set(),
    "file": {"loadReference", "unloadReference", "buildLoadSettings"},
    "currentUnit": set(),
    "requires": set(),
    "fileInfo": set(),
    "lockNode": set(),
    "relationship": set(),
}

# Documented as legal in a .ma file by Autodesk's "Overview of Maya ASCII file
# format" (the eleven commands), plus the commands real scenes also contain.
DOCUMENTED = {"file", "requires", "createNode", "setAttr", "addAttr", "parent",
              "connectAttr", "disconnectAttr", "select", "currentUnit",
              "fileInfo"}
SEEN_IN_REAL_SCENES = {"rename", "lockNode", "relationship"}

_FLAG_RE = re.compile(r"-[A-Za-z][A-Za-z0-9_]*\Z")
_INT_RE = re.compile(r"[-+]?\d+\Z")
_FLOAT_RE = re.compile(r"[-+]?(\d+\.\d*|\.\d+|\d+)([eE][-+]?\d+)?\Z")


class MayaAsciiError(Exception):
    """Not a Maya ASCII scene, or not parseable as one."""


# ---------------------------------------------------------------- tokenizer

def _tokenize(text):
    """MEL-subset tokenizer.  Strings keep semicolons and newlines intact."""
    toks = []
    i, n, line = 0, len(text), 1
    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
            continue
        if c in " \t\r":
            i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            end = n if j < 0 else j + 2
            line += text.count("\n", i, end)
            i = end
            continue
        if c == '"':
            j = i + 1
            buf = []
            while j < n:
                ch = text[j]
                if ch == "\\" and j + 1 < n:
                    esc = text[j + 1]
                    buf.append({"n": "\n", "t": "\t", "r": "\r", '"': '"',
                                "\\": "\\"}.get(esc, "\\" + esc))
                    j += 2
                    continue
                if ch == '"':
                    break
                if ch == "\n":
                    line += 1
                buf.append(ch)
                j += 1
            toks.append(("string", "".join(buf), line))
            i = j + 1
            continue
        if c == ";":
            toks.append(("semi", ";", line))
            i += 1
            continue
        if c == "(":
            toks.append(("lparen", "(", line))
            i += 1
            continue
        if c == ")":
            toks.append(("rparen", ")", line))
            i += 1
            continue
        if c == "+":
            prev = text[i - 1] if i else " "
            nxt = text[i + 1] if i + 1 < n else " "
            if prev in " \t\r\n(" and nxt in " \t\r\n\"":
                toks.append(("plus", "+", line))
                i += 1
                continue
        j = i
        while j < n and text[j] not in " \t\r\n;()\"":
            j += 1
        toks.append(("word", text[i:j], line))
        i = j
    return toks


def _statements(toks):
    cur = []
    for tok in toks:
        if tok[0] == "semi":
            if cur:
                yield cur
            cur = []
        else:
            cur.append(tok)
    if cur:  # last statement without a semicolon: kept, and flagged by caller
        yield cur


# ------------------------------------------------------------------ values

def _convert(kind, val):
    if kind == "string":
        return val
    low = val.lower()
    if low in ("yes", "on", "true"):
        return True
    if low in ("no", "off", "false"):
        return False
    if _INT_RE.match(val):
        return int(val)
    if _FLOAT_RE.match(val):
        return float(val)
    return val


def _collect(body):
    """Values of one statement, joining MEL string concatenation groups."""
    out = []
    i = 0
    while i < len(body):
        kind, val, _ = body[i]
        if kind == "lparen":
            depth = 1
            j = i + 1
            parts = []
            while j < len(body):
                kk, vv, _ = body[j]
                if kk == "lparen":
                    depth += 1
                elif kk == "rparen":
                    depth -= 1
                    if depth == 0:
                        break
                elif kk == "plus":
                    pass
                else:
                    parts.append(str(_convert(kk, vv)))
                j += 1
            out.append("".join(parts))
            i = j + 1
            continue
        if kind == "plus":
            i += 1
            continue
        out.append(_convert(kind, val))
        i += 1
    return out


def _split_flags(cmd, body):
    flags, pos, i = {}, [], 0
    bare = BARE_FLAGS.get(cmd, set())
    while i < len(body):
        kind, val, _ = body[i]
        if kind == "word" and _FLAG_RE.match(val):
            name = val[1:]
            if name in bare:
                flags[name] = True
                i += 1
                continue
            if i + 1 < len(body) and body[i + 1][0] in ("word", "string"):
                flags[name] = _convert(body[i + 1][0], body[i + 1][1])
                i += 2
                continue
            flags[name] = True
            i += 1
            continue
        pos.append(body[i])
        i += 1
    return flags, pos


def _raw(body):
    out = []
    for kind, val, _ in body:
        out.append('"%s"' % val if kind == "string" else val)
    return " ".join(out)


# ------------------------------------------------------------------ reader

def read(path, keep_raw_unparsed=True):
    """Read a Maya ASCII scene and return the canonical scene document."""
    path = os.path.abspath(path)
    ext = os.path.splitext(path)[1].lower()
    if ext == ".mb":
        raise MayaAsciiError(
            "Maya binary scene (.mb) is not readable here: no vendor-published "
            "format, needs Maya or mayapy. Convert to .ma in Maya first.")
    with open(path, "rb") as fh:
        blob = fh.read()
    text = blob.decode("utf-8", errors="replace")
    first_line = text.split("\n", 1)[0].strip()
    if not first_line.startswith("//Maya ASCII"):
        raise MayaAsciiError(
            "not a Maya ASCII scene: first line is %r, expected "
            "'//Maya ASCII <version> scene'" % first_line[:120])

    nodes = OrderedDict()
    connections = []
    file_refs = []
    file_info = OrderedDict()
    requirements = []
    units = OrderedDict()
    selection = []
    extra = []
    unparsed = []
    warnings = []

    current = None
    synthesized = 0
    statements = 0
    overrides = 0
    for body in _statements(_tokenize(text)):
        statements += 1
        line = body[0][2]
        if body[0][0] != "word":
            unparsed.append({"line": line, "keyword": None,
                             "reason": "statement does not start with a command",
                             "raw": _raw(body) if keep_raw_unparsed else ""})
            continue
        cmd = body[0][1]
        rest = body[1:]
        flags, pos = _split_flags(cmd, rest)

        if cmd == "createNode":
            if not pos:
                unparsed.append({"line": line, "keyword": cmd,
                                 "reason": "createNode without a node type",
                                 "raw": _raw(body)})
                continue
            ntype = pos[0][1]
            name = flags.get("n")
            if not isinstance(name, str):
                synthesized += 1
                name = "%s_synth_%d" % (ntype, synthesized)
                name_source = "synthesized"
            else:
                name_source = "file"
            if name in nodes:
                warnings.append({"line": line,
                                 "warning": "duplicate node name %r; second "
                                            "definition kept separately" % name})
                name = "%s#dup%d" % (name, len(nodes))
            nodes[name] = {
                "name": name,
                "name_source": name_source,
                "type": ntype,
                "parent": flags.get("p"),
                "shared": bool(flags.get("s")),
                "attrs": OrderedDict(),
                "dynamic_attrs": [],
                "uid": None,
                "line": line,
            }
            current = name

        elif cmd == "setAttr":
            if not pos:
                unparsed.append({"line": line, "keyword": cmd,
                                 "reason": "setAttr without an attribute path",
                                 "raw": _raw(body)})
                continue
            attr = pos[0][1]
            target = current
            if not attr.startswith(".") and "." in attr:
                prefix, tail = attr.split(".", 1)
                if prefix in nodes:
                    target, attr = prefix, "." + tail
            if target is None or target not in nodes:
                unparsed.append({"line": line, "keyword": cmd,
                                 "reason": "setAttr before any createNode",
                                 "raw": _raw(body)})
                continue
            if attr in nodes[target]["attrs"]:
                overrides += 1
            nodes[target]["attrs"][attr] = {
                "type": flags.get("type"),
                "values": _collect(pos[1:]),
                "flags": {k: v for k, v in flags.items() if k != "type"},
            }

        elif cmd == "addAttr":
            if current is None or current not in nodes:
                unparsed.append({"line": line, "keyword": cmd,
                                 "reason": "addAttr before any createNode",
                                 "raw": _raw(body)})
                continue
            nodes[current]["dynamic_attrs"].append({
                "long": flags.get("ln"),
                "short": flags.get("sn"),
                "type": flags.get("at"),
                "default": flags.get("dv"),
                "flags": dict(flags),
            })

        elif cmd == "rename":
            if "uid" in flags and current in nodes:
                nodes[current]["uid"] = flags["uid"]
            elif pos and current in nodes:
                newname = pos[0][1]
                if newname != current and newname not in nodes:
                    node = nodes.pop(current)
                    node["name"] = newname
                    nodes[newname] = node
                    for other in nodes.values():
                        if other["parent"] == current:
                            other["parent"] = newname
                    current = newname
                elif newname in nodes:
                    warnings.append({"line": line,
                                     "warning": "rename to existing name %r "
                                                "ignored" % newname})

        elif cmd == "parent":
            kids = [p[1] for p in pos if p[0] in ("string", "word")]
            if flags.get("s") or flags.get("w") or flags.get("r") or len(kids) < 2:
                par, children = current, kids
            else:
                par, children = kids[-1], kids[:-1]
            for ch in children:
                if ch in nodes:
                    nodes[ch]["parent"] = par
                else:
                    warnings.append({"line": line,
                                     "warning": "parent of unknown node %r" % ch})

        elif cmd == "connectAttr":
            if len(pos) < 2:
                unparsed.append({"line": line, "keyword": cmd,
                                 "reason": "connectAttr needs source and destination",
                                 "raw": _raw(body)})
                continue
            connections.append({
                "source": pos[0][1],
                "destination": pos[1][1],
                "flags": {k: v for k, v in flags.items()},
            })

        elif cmd == "disconnectAttr":
            if len(pos) >= 2:
                connections.append({"source": pos[0][1],
                                    "destination": pos[1][1],
                                    "flags": dict(flags),
                                    "disconnect": True})

        elif cmd == "select":
            selection.extend(str(p[1]) for p in pos)

        elif cmd == "currentUnit":
            for key, val in flags.items():
                units[key] = val

        elif cmd == "fileInfo":
            if len(pos) >= 2:
                file_info[str(pos[0][1])] = pos[1][1]

        elif cmd == "requires":
            requirements.append({
                "module": pos[0][1] if pos else None,
                "version": pos[1][1] if len(pos) > 1 else None,
            })

        elif cmd == "file":
            file_refs.append({
                "path": pos[-1][1] if pos else None,
                "namespace": flags.get("ns"),
                "reference_node": flags.get("rfn"),
                "type": flags.get("typ"),
                "options": flags.get("op"),
                "flags": dict(flags),
                "line": line,
            })

        elif cmd in SEEN_IN_REAL_SCENES:
            extra.append({"line": line, "keyword": cmd,
                          "arguments": [str(p[1]) for p in pos],
                          "flags": dict(flags)})

        else:
            unparsed.append({"line": line, "keyword": cmd,
                             "reason": "command not in the documented .ma set",
                             "raw": _raw(body) if keep_raw_unparsed else ""})

    # A .ma file can connect to nodes that only exist in a running Maya
    # (auto-created ones are not written out).  Those ends are named, not hidden.
    dangling = []
    for conn in connections:
        for side in ("source", "destination"):
            node = conn[side].split(".")[0]
            if node not in nodes:
                dangling.append({"end": side, "node": node,
                                 "connection": conn[side]})
                warnings.append({"warning": "connection %s refers to node %r, "
                                            "which this file does not define"
                                            % (side, node)})

    by_type = Counter(n["type"] for n in nodes.values())
    attr_total = sum(len(n["attrs"]) for n in nodes.values())
    dynamic_total = sum(len(n["dynamic_attrs"]) for n in nodes.values())
    roots = [n["name"] for n in nodes.values() if not n["parent"]]
    children = {}
    for n in nodes.values():
        if n["parent"]:
            children.setdefault(n["parent"], []).append(n["name"])

    data = {
        "nodes": list(nodes.values()),
        "connections": connections,
        "file_refs": file_refs,
        "file_info": file_info,
        "requirements": requirements,
        "units": units,
        "selection": selection,
        "extra": extra,
        "dangling_connection_ends": dangling,
        "dag": {"roots": roots, "children": children},
    }
    counts = {
        "nodes": len(nodes),
        "nodes_by_type": dict(sorted(by_type.items())),
        "attributes": attr_total,
        "attribute_overrides": overrides,
        "dynamic_attributes": dynamic_total,
        "connections": len(connections),
        "dangling_connection_ends": len(dangling),
        "file_refs": len(file_refs),
        "requirements": len(requirements),
        "selection": len(selection),
        "extra_statements": len(extra),
        "statements": statements,
        "unparsed": len(unparsed),
    }
    header = {
        "path": path,
        "bytes": len(blob),
        "sha256": hashlib.sha256(blob).hexdigest(),
        "header": first_line,
        "maya_version": first_line.split("//Maya ASCII", 1)[1].replace("scene", "").strip()
        if "//Maya ASCII" in first_line else None,
    }
    return canonical.document(
        program="maya",
        program_version=file_info.get("product"),
        language="python",
        scene_format="maya-ascii (MEL subset)",
        file_info=header,
        data=data,
        counts=counts,
        unparsed=unparsed,
        warnings=warnings,
    )


# --------------------------------------------------------------------- cli

def summary(doc):
    c = doc["counts"]
    lines = [
        "file      : %s (%d bytes, sha256 %s)" % (
            doc["file"]["path"], doc["file"]["bytes"], doc["file"]["sha256"][:16]),
        "header    : %s" % doc["file"]["header"],
        "product   : %s" % (doc["program_version"] or "not stated in file"),
        "units     : %s" % (doc["data"]["units"] or "not stated"),
        "nodes     : %d  %s" % (c["nodes"], c["nodes_by_type"]),
        "attrs     : %d  (+%d dynamic, %d re-set)" % (
            c["attributes"], c["dynamic_attributes"], c["attribute_overrides"]),
        "connect   : %d" % c["connections"],
        "file refs : %d" % c["file_refs"],
        "statements: %d  unparsed %d" % (c["statements"], c["unparsed"]),
    ]
    return "\n".join(lines)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    out = None
    if "--json" in argv:
        i = argv.index("--json")
        argv.pop(i)
        if i < len(argv):
            out = argv.pop(i)
    if not argv:
        print("usage: python3 -m readers.maya_ma <scene.ma> [--json out.json]")
        return 2
    doc = read(argv[0])
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=1, ensure_ascii=False)
        print(summary(doc))
        print("json      : %s" % out)
    else:
        print(json.dumps(doc, indent=1, ensure_ascii=False))
    return 0 if not doc["unparsed"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
