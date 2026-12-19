# SPDX-License-Identifier: GPL-3.0-or-later
"""Time each stage on a synthetic N x N grid of rooms, so the speed claims can be repeated.

    python unified_bim/examples/benchmark.py 10 20 30
"""
import json
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "examples"))
sys.path.insert(0, str(HERE.parent if HERE.name == "unified_bim" else HERE.parents[2]))

from make_sample import Dxf  # noqa: E402
try:  # standalone project, or inside Continuum
    from unified_bim.checks import run_checks  # noqa: E402
    from unified_bim.dxf_reader import read_dxf  # noqa: E402
    from unified_bim.model import build_model, load_project  # noqa: E402
except ImportError:
    from continuum_mcp.programs.unified.checks import run_checks  # noqa: E402
    from continuum_mcp.programs.unified.dxf_reader import read_dxf  # noqa: E402
    from continuum_mcp.programs.unified.model import build_model, load_project  # noqa: E402

CELL, T = 4000, 150


def make(folder, n):
    arch, struct, mech = Dxf(), Dxf(), Dxf()
    for i in range(n + 1):
        for j in range(n):
            x0, x1, y = j * CELL, (j + 1) * CELL, i * CELL
            for d, (a, b) in (("h", ((x0, y - T / 2), (x1, y - T / 2))), ("h", ((x0, y + T / 2), (x1, y + T / 2)))):
                arch.line("A-WALL", a, b)
            x, y0, y1 = i * CELL, j * CELL, (j + 1) * CELL
            arch.line("A-WALL", (x - T / 2, y0), (x - T / 2, y1)); arch.line("A-WALL", (x + T / 2, y0), (x + T / 2, y1))
    for i in range(n + 1):
        for j in range(n + 1):
            struct.rect("S-COLUMN", j * CELL - 150, i * CELL - 150, j * CELL + 150, i * CELL + 150)
    for i in range(n):
        mech.poly("M-DUCT", [(200, i * CELL + 2000), (n * CELL - 200, i * CELL + 2000)])
    folder.mkdir(parents=True, exist_ok=True)
    for name, d in (("arch", arch), ("struct", struct), ("mech", mech)):
        d.save(folder / f"{name}.dxf")
    (folder / "project.json").write_text(json.dumps({"levels": [{"id": "L1", "elevation": 0, "height": 3200}], "drawings": [
        {"id": k, "file": f"{k}.dxf", "discipline": k, "level": "L1"} for k in ("arch", "struct", "mech")]}))


def main(sizes):
    print(f"{'rooms':>6} {'dxf entities':>13} {'elements':>9} {'issues':>7} {'read s':>7} {'recognise s':>12} {'checks s':>9}")
    for n in sizes:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            make(folder, n)
            project = load_project(folder / "project.json")
            t0 = time.perf_counter()
            entities = sum(len(read_dxf(d["path"])["entities"]) for d in project["drawings"])
            t1 = time.perf_counter()
            model = build_model(project)
            t2 = time.perf_counter()
            issues = run_checks(model)
            t3 = time.perf_counter()
            print(f"{n * n:>6} {entities:>13} {len(model['elements']):>9} {len(issues):>7} "
                  f"{t1 - t0:>7.2f} {t2 - t1 - (t1 - t0):>8.2f} {t3 - t2:>9.2f}", flush=True)


if __name__ == "__main__":
    main([int(a) for a in sys.argv[1:]] or [5, 10, 20])
