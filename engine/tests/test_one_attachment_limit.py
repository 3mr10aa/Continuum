"""One number, one place: the shell's attachment limit is generated from the engine's.

The two doors refused the same file at different sizes because the size was typed twice - 8 MB in
Python and 8 MB in Rust - and then one of them was changed on its own. A 7 MB video passed the
shell and was refused by the engine after the message had been built.

Now the engine owns the number and the shell's copy is generated. This test is the tie: if the
two disagree, the suite fails instead of the product.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GENERATOR = ROOT / "native" / "tools" / "gen-attachment-limit.py"
RUST = ROOT / "shell-slint" / "src" / "attachment_limit.rs"

sys.path.insert(0, str(ROOT / "engine"))


def test_the_shells_limit_is_generated_from_the_engines():
    result = subprocess.run([sys.executable, str(GENERATOR), "--check"],
                            capture_output=True, text=True, cwd=str(ROOT))
    assert result.returncode == 0, (
        "the shell's attachment limit does not match the engine's: "
        + (result.stdout or "") + (result.stderr or ""))


def test_the_number_appears_once_in_the_tree():
    # The Rust side may only be the generated file. A second `MAX_ATT_BYTES: u64 = ...` in
    # files.rs is exactly the hand-written twin this replaces.
    from continuum_mcp.limits import MAX_ATTACHMENT_BYTES

    assert MAX_ATTACHMENT_BYTES == 6 * 1024 * 1024
    assert f"= {MAX_ATTACHMENT_BYTES};" in RUST.read_text(encoding="utf-8")
    files = (ROOT / "shell-slint" / "src" / "files.rs").read_text(encoding="utf-8")
    assert "MAX_ATT_BYTES: u64 =" not in files, (
        "files.rs writes the limit itself again - it must come from the generated file")


def test_the_engine_still_exports_the_name():
    # http_api.MAX_ATTACHMENT_BYTES is what the rest of the engine and the tests read; importing
    # it from limits.py must not have moved it out of reach.
    from continuum_mcp.http_api import MAX_ATTACHMENT_BYTES as from_http
    from continuum_mcp.limits import MAX_ATTACHMENT_BYTES as from_limits

    assert from_http == from_limits
