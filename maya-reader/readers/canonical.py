"""One shape for every program's read: the canonical scene document.

Every program reader in this project returns this document, whatever language
it is written in (C# managed, Python, MAXScript, MEL).  The model layer above
only ever sees this shape, so adding a program means adding a reader, not a
new contract.

Nothing here caps anything: a reader returns every node, attribute and
connection the file holds, and records what it could not parse instead of
dropping it.
"""

SCHEMA = "instinct.scene/1"


def document(*, program, program_version, language, scene_format, file_info,
             data, counts, unparsed, warnings):
    """Build a canonical scene document.  Pure assembly, no interpretation."""
    doc = {
        "schema": SCHEMA,
        "program": program,
        "program_version": program_version,
        "language": language,
        "scene_format": scene_format,
        "file": file_info,
        "data": data,
        "counts": counts,
        "unparsed": unparsed,
        "warnings": warnings,
    }
    check(doc)
    return doc


REQUIRED = ("schema", "program", "language", "scene_format", "file", "data",
            "counts", "unparsed", "warnings")


def check(doc):
    """Refuse a document that breaks the contract.  A silent gap is worse."""
    missing = [k for k in REQUIRED if k not in doc]
    if missing:
        raise ValueError("scene document missing: %s" % ", ".join(missing))
    if doc["schema"] != SCHEMA:
        raise ValueError("scene document schema %r, expected %r"
                         % (doc["schema"], SCHEMA))
    if doc["unparsed"] and "unparsed" not in doc["counts"]:
        raise ValueError("unparsed statements present but not counted")
    return True
