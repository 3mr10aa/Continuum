"""Program readers.  One entry point per Autodesk program, one output shape.

The registry is the "every program has an input point in our code" contract:
a program without an entry here has no reader, and asking for it raises
instead of returning an empty scene.
"""

from . import canonical, maya_ma

READERS = {
    "maya": maya_ma,
}

BY_EXTENSION = {
    ".ma": "maya",
    ".mb": "maya",   # registered, and refuses with the reason: binary format
}


class NoReader(Exception):
    """No reader exists for this file yet.  Says which programs do exist."""


def read(path, program=None):
    if program is None:
        import os
        program = BY_EXTENSION.get(os.path.splitext(path)[1].lower())
    if program is None or program not in READERS:
        raise NoReader(
            "no reader for %r; programs with an entry point: %s"
            % (path, ", ".join(sorted(READERS)) or "none"))
    return READERS[program].read(path)


def registered():
    return sorted(READERS)
