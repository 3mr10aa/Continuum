"""The steps after the preflight read four things only the preflight writes.

Deleting them cost a whole windows run: CHECK 1 compared the exe's version with an empty
variable and said "the exe says version 0.8.0; the build says ", and thirteen steps behind it
failed for the missing number rather than for their own reasons. A block edit in a 499 KB YAML
file is where a line goes missing, so the contract is written down here instead of in memory.
"""
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "build-windows.yml"

REQUIRED = [
    '"CONTINUUM_VERSION=$ver" | Out-File -FilePath $env:GITHUB_ENV',
    '"CONTINUUM_BUILD_DATE=',
    '"CONTINUUM_PKGS=$($pkgs -join \',\')" | Out-File',
    'Write-Host "preflight: version=$ver binary=$bin packages=',
]


def test_the_preflight_still_exports_what_the_later_steps_read():
    text = WORKFLOW.read_text(encoding="utf-8")
    missing = [line for line in REQUIRED if line not in text]
    assert not missing, (
        "the preflight no longer writes what the steps behind it read: %s" % missing)


def test_the_preflight_exits_zero_so_only_its_throw_decides_failure():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "if ($providersExit -eq 1) { throw " in text, "the malformed table no longer stops the build"
    tail = text.split("if ($providersExit -eq 1) { throw ", 1)[1]
    assert "\n          exit 0\n" in tail, (
        "the step inherits python's exit code (2 for drift) without an explicit exit 0")
