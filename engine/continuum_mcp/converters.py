"""Where a converter is found, in one place, for every reader that needs one.

A DWG is read by handing it to dwg2dxf (LibreDWG) and reading the DXF that comes back. Two
readers need that converter - the page route in drawing/dwg_route.py and the program's own
geometry reader in core_geometry.py - and they used to look it up separately. One lookup means a
machine where the converter is configured one way cannot have one reader find it and the other
refuse: the person would meet two different sentences about one missing file.

The order is fixed and nothing is guessed:

1. the environment variable, because a launcher that knows where it put the converter can say so;
2. PATH, because an install that puts it beside the others needs no configuration at all;
3. the setting, because the app's own launcher starts the engine with an environment of its own
   and the setting survives where an inherited variable may not.

Nothing is installed from here and nothing is downloaded.
"""
from __future__ import annotations

import os
import shutil

from .config import settings

# The environment variable each converter answers to, and the setting that carries the same path
# for a process that was started without the variable.
SETTING_FOR = {
    "DWG2DXF": "dwg2dxf_path",
    "DWGREAD": "dwgread_path",
}


def converter_path(name: str, env_var: str | None = None) -> str:
    """The converter's path, or "" when this machine has none. Never raises."""
    env_var = env_var or name.upper()
    for candidate in (os.environ.get(env_var),
                      shutil.which(name),
                      str(getattr(settings, SETTING_FOR.get(env_var, ""), "") or "")):
        if candidate and os.path.exists(candidate):
            return candidate
    return ""
