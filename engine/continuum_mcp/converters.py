"""Where a converter is found, in one place, for every reader that needs one.

A DWG is read by handing it to dwg2dxf (LibreDWG) and reading the DXF that comes back. Two
readers need that converter - the page route in drawing/dwg_route.py and the program's own
geometry reader in core_geometry.py - and they used to look it up separately. One lookup means a
machine where the converter is configured one way cannot have one reader find it and the other
refuse: the person would meet two different sentences about one missing file.

The order is fixed and nothing is guessed:

1. the environment variable, because a launcher that knows where it put the converter can say so;
2. beside the engine, in the app's own `dwg` folder, because the converter ships inside the
   package and an engine started by hand - not by the launcher - still has to find it without
   anyone adding a folder to PATH;
3. PATH, because an install that puts it beside the others needs no configuration at all;
4. the setting, because the app's own launcher starts the engine with an environment of its own
   and the setting survives where an inherited variable may not.

Nothing is installed from here and nothing is downloaded.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from .config import settings

# The environment variable each converter answers to, and the setting that carries the same path
# for a process that was started without the variable.
SETTING_FOR = {
    "DWG2DXF": "dwg2dxf_path",
    "DWGREAD": "dwgread_path",
}


# LibreDWG's dwg2dxf writes a SORTENTSTABLE object whose sort handles carry group code 331
# where DXF wants 5. ezdxf refuses the file outright - "Invalid sort handle code 331, expected
# 5" - and so does anything else that validates the structure, which means a drawing converted
# here could not be opened by the Python routes or by the person's own CAD program. Swapping
# 331 for 5 does not help: ezdxf then answers "Invalid handle code 5, expected 331", so the
# object itself is malformed, not one code in the wrong place. SORTENTSTABLE is a display-sort
# table and no reader needs it, so the repair is to drop it.
#
# This is a repair of the conversion, not tolerance in a reader. The reader in the shell stays
# forgiving because it may be handed files we did not write; a file we hand on must be valid.
SORT_TABLE_OBJECT = "SORTENTSTABLE"


def repair_dwg2dxf_output(path: str | os.PathLike) -> int:
    """Drop the SORTENTSTABLE objects LibreDWG writes with 331 handles. Returns how many went.

    Reads and writes the file as pairs of lines (group code, value), which is what an ASCII DXF
    is, so nothing else in the file moves: every other object is copied through untouched.
    """
    p = Path(path)
    raw = p.read_bytes().decode("latin-1").split("\n")
    pairs = [(raw[i].strip(), raw[i + 1].rstrip("\r")) for i in range(0, len(raw) - 1, 2)]
    kept: list[tuple[str, str]] = []
    dropped = 0
    i = 0
    while i < len(pairs):
        code, value = pairs[i]
        if code == "0" and value.strip() == SORT_TABLE_OBJECT:
            dropped += 1
            i += 1
            while i < len(pairs) and pairs[i][0] != "0":
                i += 1
            continue
        kept.append(pairs[i])
        i += 1
    if not dropped:
        return 0
    with open(p, "w", encoding="latin-1", newline="\n") as f:
        for code, value in kept:
            f.write(code + "\n" + value + "\n")
    return dropped


def _beside_the_engine(name: str) -> str:
    """The copy that ships inside the package: `<folder>/dwg/<name>[.exe]` at or above the engine.

    The app puts the converter in its own `dwg` folder and the launcher names it, but an engine
    started without the launcher (a hand run, a test, a repair) would otherwise have to be told
    where it is. Walking up from this file to the app's own folder is what makes the shipped
    copy found by the code that needs it, without a PATH edit and without a setting.
    """
    here = Path(__file__).resolve()
    for folder in [here.parent, *here.parents]:
        for candidate in (folder / "dwg" / (name + ".exe"), folder / "dwg" / name):
            if candidate.is_file():
                return str(candidate)
    return ""


def converter_path(name: str, env_var: str | None = None) -> str:
    """The converter's path, or "" when this machine has none. Never raises."""
    env_var = env_var or name.upper()
    for candidate in (os.environ.get(env_var),
                      _beside_the_engine(name),
                      shutil.which(name),
                      str(getattr(settings, SETTING_FOR.get(env_var, ""), "") or "")):
        if candidate and os.path.exists(candidate):
            return candidate
    return ""
