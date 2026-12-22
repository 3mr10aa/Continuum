#!/usr/bin/env python3
"""Prove code mode reaches the real tool, by running it - no pytest, no patch.

`tools.run` dispatches into the registry the chat uses. A defect in that path once hid for
weeks because every test that covered it patched `chat_tools.execute_call` first, so the tests
were reading a stub and the code was reading a frozen reference: the answer was the same 183
elements whatever was asked. Reading the code did not settle it. Running it did.

So this script is the standing proof. It writes two drawings with different numbers of walls,
runs the same program against each through `tools.run`, and fails when the two answers are equal
or when either answer does not describe the drawing it was given. Anyone who doubts what the
tool does can run it in a second.

    python3 tools/check-code-mode-live.py            # exit 0 when the answers differ and match
    python3 tools/check-code-mode-live.py --keep     # leave the temporary folder in place

What it does not cover: which tool a sentence in the chat chooses. That is the intent layer, and
tests/test_intent_layer_is_wired.py holds it.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))

WALLS = {"seven.dxf": 7, "three.dxf": 3}


def _dxf(path: Path, walls: int) -> None:
    """A drawing of `walls` parallel lines on A-WALL, 6 m long, 4 m apart."""
    lines = ["0", "SECTION", "2", "ENTITIES"]
    for index in range(walls):
        y = index * 4000
        lines += ["0", "LINE", "8", "A-WALL", "10", "0", "20", str(y),
                  "11", "6000", "21", str(y)]
    lines += ["0", "ENDSEC", "0", "EOF"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true", help="keep the temporary folder")
    args = parser.parse_args()

    folder = Path(tempfile.mkdtemp(prefix="continuum-code-mode-"))
    from continuum_mcp.config import settings
    settings.data_dir = folder / "data"
    settings.data_dir.mkdir(parents=True, exist_ok=True)

    from continuum_mcp.agent.chat_tools import chat_catalogue, chat_registry
    from continuum_mcp.agent.code_mode import code_registry

    runner = code_registry(chat_registry(chat_catalogue()))
    answers = {}
    for name, walls in WALLS.items():
        drawing = folder / name
        _dxf(drawing, walls)
        program = 'result = call("dwg.inspect", dwg_path=' + repr(str(drawing)) + ')\n'
        out = runner.get("tools.run").handler(program)
        answers[name] = out
        print(f"--- {name} ({walls} walls)")
        print(json.dumps(out, ensure_ascii=False)[:400])

    failed = []
    for name, walls in WALLS.items():
        out = answers[name]
        if not out.get("ok"):
            failed.append(f"{name}: tools.run refused: {out.get('error')}")
            continue
        got = (out.get("result") or {}).get("elements")
        if got != walls:
            failed.append(f"{name}: the reader returned {got} elements for a drawing of {walls}")
    if not failed:
        seen = {(answers[n].get("result") or {}).get("elements") for n in WALLS}
        if len(seen) < 2:
            failed.append(f"both drawings answered {seen.pop()} - the tool is not reading the file")

    if failed:
        for line in failed:
            print("FAIL:", line)
        print(f"the temporary folder is {folder}" if args.keep else "")
        return 1
    print("OK: tools.run read each drawing and the two answers differ")
    if not args.keep:
        import shutil
        shutil.rmtree(folder, ignore_errors=True)
    else:
        print(f"kept: {folder}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
