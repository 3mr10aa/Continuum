"""Civil 3D entry point: one reader, one output shape.

This directory is self-contained: the reader, its canonical document contract,
its tests and its fixtures.  The Maya entry point lives in maya-reader/ with its
own copy of canonical.py, so either directory can be taken on its own.
"""

from . import canonical, civil3d_landxml

READERS = {
    "civil3d": civil3d_landxml,
}

BY_EXTENSION = {
    ".xml": "civil3d",   # LandXML, the format Civil 3D exports
}


class NoReader(Exception):
    """No reader exists for this file yet.  Says which programs do exist."""


def read(path, program=None):
    if program is None:
        import os
        program = BY_EXTENSION.get(os.path.splitext(path)[1].lower())
    if program is None or program not in READERS:
        raise NoReader("no reader for %r; programs with an entry point: %s"
                       % (path, ", ".join(sorted(READERS)) or "none"))
    return READERS[program].read(path)


def registered():
    return sorted(READERS)
