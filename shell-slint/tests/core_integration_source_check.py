#!/usr/bin/env python3
"""Source-contract checks for the Continuum Core shell integration.

This is intentionally a static integration check. It does not pretend to compile Slint/Rust
or replace the Rust unit tests embedded in src/core/page/controller.rs.
"""
from __future__ import annotations
import argparse
import re
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path, help="one-build/shell-slint source root")
    args = parser.parse_args()
    root = args.root.resolve()
    lib = (root / "src/lib.rs").read_text(encoding="utf-8")
    core = (root / "src/core/mod.rs").read_text(encoding="utf-8")
    page_mod = (root / "src/core/page/mod.rs").read_text(encoding="utf-8")
    ctl_path = root / "src/core/page/controller.rs"
    palette = (root / "src/core/page/palette/mod.rs").read_text(encoding="utf-8")
    exec_src = (root / "src/core/page/palette/exec.rs").read_text(encoding="utf-8")
    ctl = ctl_path.read_text(encoding="utf-8") if ctl_path.exists() else ""

    checks: list[tuple[str, bool]] = []
    rows = re.findall(
        r'Tool\s*\{\s*n:\s*(\d+),\s*section:\s*Section::(\w+),\s*ar:\s*"([^"]*)",\s*en:\s*"([^"]*)",\s*key:\s*"([^"]*)",\s*ready:\s*(Ready::(?:Run\s*\{\s*exec:\s*"([^"]+)"\s*\}|Declared\s*\{\s*why:\s*"([^"]*)"\s*\})),\s*new:\s*(true|false)\s*\}',
        palette,
    )
    checks.append(("82 source rows are parsed", len(rows) == 82))
    numbers = sorted(int(r[0]) for r in rows)
    checks.append(("tool IDs are exactly 1..82", numbers == list(range(1, 83)))
    )
    running = [r for r in rows if "Ready::Run" in r[5]]
    declared = [r for r in rows if "Ready::Declared" in r[5]]
    checks.append(("39 rows have executors and 43 have named reasons", len(running) == 39 and len(declared) == 43))
    keys = [r[4].casefold() for r in rows]
    checks.append(("all 82 shortcuts are unique", len(keys) == len(set(keys))))
    checks.append(("every running table executor has a dispatch arm", all(f'"{r[6]}" =>' in exec_src for r in running)))
    checks.append(("Controller module is exported", "pub mod controller;" in page_mod and "pub use controller::{CommandResult, Controller};" in page_mod))
    checks.append(("Core owns and opens the canonical page runtime", "pub page_runtime: page::Controller" in core and "self.page_runtime.open(" in core))
    # The decision changed on 25 December, so the check changes with it. The gate used to
    # hide the Core tab when the new page was off, which made the old page unreachable. The
    # gate now chooses which page draws inside the tab; the tab itself is always there, and
    # going back is one word (CONTINUUM_CORE_PAGE=0).
    checks.append(("the Core tab is always reachable", "height: 38px;" in lib and "tab.screen == 2 && !root.core-page-enabled" not in lib))
    checks.append(("the Core feature gate chooses the page, not the tab", "root.screen == 2 && root.core-page-enabled" in lib and "CONTINUUM_CORE_PAGE" in lib))
    checks.append(("the same gate is applied to filtered navigation", "t.screen != 2 || ui.get_core_page_enabled()" in lib))
    checks.append(("the shell palette is sourced from the 82-row table", "use core::page::{Section, TOOLS};" in lib and "TOOLS.iter()" in lib[lib.find("fn pal_rows"):lib.find("fn aid_name")]))
    checks.append(("mouse tool press routes by stable row number", "c.page_runtime.run_tool(number)" in lib))
    checks.append(("keyboard commands use the same controller", "c.page_runtime.key_press(text.as_str(), ctrl)" in lib))
    checks.append(("visible frame is rendered from PageState", "c.page_runtime.render_solid" in lib and "c.page_runtime.render_plan" in lib))
    checks.append(("camera wheel and drag update PageState", "page_runtime.page.view3d.zoom_at" in lib and "page_runtime.page.view2d.zoom_at" in lib and "page_runtime.page.view3d.orbit" in lib))
    checks.append(("blocked tool rows are explicitly labelled", "محجوبة" in lib[lib.find("fn pal_rows"):lib.find("fn aid_name")]))
    checks.append(("controller log is surfaced in the Core history view", "c.page_runtime.log.entries.iter().rev()" in lib and "ui.set_core_history" in lib))
    checks.append(("pending-input outcomes are logged by the controller", 'LogKind::Tool, format!("{} [{}] · مستني · {waiting}"' in ctl))
    checks.append(("the Core header follows the canonical page view", "c.mode_3d = c.page_runtime.page.tab == core::page::Tab::Solid" in lib))
    checks.append(("tool results are shown in the command note", "ui.set_cmd_note(result.line().into())" in lib))

    failed = 0
    for name, ok in checks:
        print(("PASS" if ok else "FAIL") + " | " + name)
        failed += not ok
    print(f"RESULT | {len(checks)-failed}/{len(checks)} source checks passed")
    print(f"COUNTS | tools={len(rows)} executors={len(running)} declared={len(declared)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
