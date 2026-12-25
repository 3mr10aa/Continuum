#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Write the built-in parameter table: Autodesk's published ids and names, read from its page.

    cd engine
    python3 tools/revit-builtin-parameters.py            # fetch the page, write the table
    python3 tools/revit-builtin-parameters.py --check    # verify the table in the tree, no network

Why a generated file and not a hand-written dictionary: the names are Autodesk's, there are
3,700 of them, and a list that size typed by hand is a list with a wrong name in it somewhere.
The page is the source; this tool is the command behind the file; the file records the page it
came from, the API version it documents, how many members it has and the SHA-256 of its own
contents, and `tests/test_revit_parameters.py` recomputes the last two.

The id in the table is the value Revit writes into a file's element table for a built-in
parameter, which is why the reader can name one from it: `rvt` reports the id and no name, and
`revit_parameters.name_of()` answers with the name published for that id.
"""
from __future__ import annotations

import argparse
import datetime
import html
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.programs.unified.revit_parameters import DATA, check, fingerprint  # noqa: E402

#: The page: Autodesk's Revit API reference, `BuiltInParameter` enumeration. The GUID is the
#: page's own and has been the same across the releases that publish it; the year in the path
#: picks the release whose member list is written into the table.
URL = ("https://help.autodesk.com/cloudhelp/{year}/ENU/Revit-API-MainReference/files/html/"
       "fb011c91-be7e-f737-28c7-3f1e1917a0e0.htm")
YEAR = "2026"

ROW = re.compile(r"<tr><td>([A-Za-z0-9_]+)</td><td>(-?[\d,]+)</td><td>(.*?)</td></tr>", re.S)
VERSION = re.compile(r"RevitAPI \(in RevitAPI\.dll\) Version:\s*([\d.]+)")
TAG = re.compile(r"<[^>]+>")


def fetch(year: str = YEAR) -> str:
    with urllib.request.urlopen(URL.format(year=year), timeout=120) as response:
        return response.read().decode("utf-8", errors="replace")


def parse(page: str) -> tuple:
    """The members table -> ({id: {"name", "label"}}, api version)."""
    version = VERSION.search(page)
    entries = {}
    for name, value, description in ROW.findall(page):
        label = html.unescape(TAG.sub("", description)).strip()
        # The page writes the UI label in quotes and a note after a colon: `"Cost"`.
        if label.startswith('"'):
            label = label[1:].split('"', 1)[0]
        parameter_id = int(value.replace(",", ""))
        # One id can carry two names: C# lets two enum members share a value, and Autodesk's
        # page does it once (-1007900, ARC_CURVE_CNTR_MRK_VISIBLE and ARC_WALL_CNTR_MRK_VISIBLE).
        # Both are kept: dropping either would make the table disagree with the page it came from.
        entry = entries.setdefault(parameter_id, {"names": [], "label": label})
        if name not in entry["names"]:
            entry["names"].append(name)
    if not entries:
        raise SystemExit("no members parsed: the page's shape changed, and a table written "
                         "from it would be empty rather than wrong, which is worse")
    return entries, (version.group(1) if version else None)


def write(year: str = YEAR) -> dict:
    page = fetch(year)
    entries, api_version = parse(page)
    document = {
        "what": "Revit BuiltInParameter: the id Revit writes for a built-in parameter, and the "
                "name and UI label Autodesk publishes for it",
        "source": URL.format(year=year),
        "api_version": api_version,
        "retrieved_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "members": len(entries),
        "sha256": fingerprint(entries),
        "generated_by": "tools/revit-builtin-parameters.py",
        "entries": {str(key): value for key, value in sorted(entries.items())},
    }
    DATA.parent.mkdir(parents=True, exist_ok=True)
    DATA.write_text(json.dumps(document, indent=0, sort_keys=False, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    aliases = sum(1 for v in entries.values() if len(v["names"]) > 1)
    print(f"{len(entries)} members ({aliases} id(s) with two published names), api {api_version}, "
          f"{DATA.stat().st_size:,} bytes -> "
          f"{DATA.relative_to(ROOT)}")
    print(f"sha256 {document['sha256']}")
    return document


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", default=YEAR, help="the Revit API reference year to read")
    parser.add_argument("--check", action="store_true", help="verify the table in the tree")
    args = parser.parse_args()
    if not args.check:
        write(args.year)
    problems = check()
    for problem in problems:
        print("PROBLEM " + problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
