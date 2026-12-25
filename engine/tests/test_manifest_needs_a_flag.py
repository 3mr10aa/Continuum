"""A bare make-manifest call must not read like it wrote the manifest.

The tool does two jobs behind two flags. Called with neither, it wrote SHA256SUMS.* and left
MANIFEST.json as it was while printing a file count - so a commit went out with a manifest
missing three new files and five stale hashes, and premerge refused it (d6e8d4f75). This test
is the reason nobody has to remember that again.
"""
import subprocess
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[2] / "native" / "tools" / "make-manifest.py"


def test_a_bare_call_refuses_and_names_both_flags():
    done = subprocess.run([sys.executable, str(TOOL)], capture_output=True, text=True,
                          cwd=str(TOOL.parents[2]))
    assert done.returncode != 0, "a bare call passed, and it wrote only half of what it printed"
    said = done.stderr + done.stdout
    assert "MANIFEST.json" in said, said
    assert "--manifest" in said and "--sums" in said, said
