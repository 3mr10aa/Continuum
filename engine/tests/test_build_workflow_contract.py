"""The steps after the preflight read four things only the preflight writes.

Deleting them cost a whole windows run: CHECK 1 compared the exe's version with an empty
variable and said "the exe says version 0.8.0; the build says ", and thirteen steps behind it
failed for the missing number rather than for their own reasons. A block edit in a 499 KB YAML
file is where a line goes missing, so the contract is written down here instead of in memory.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "build-windows.yml"
SCRIPTS = ROOT / ".github" / "scripts"


def build_text():
    """Everything the build runs, wherever it lives.

    The steps were moved out of the workflow and into `.github/scripts/` - 5,681 lines of
    PowerShell against a 512,000-byte ceiling - and these two tests went on reading only the
    workflow, so they failed on a build that had not lost anything: the lines they look for are
    in the files the workflow now calls. What the contract is about is that the build still
    writes what the steps behind it read, not which file those lines are typed in.
    """
    parts = [WORKFLOW.read_text(encoding="utf-8")]
    for script in sorted(SCRIPTS.glob("*.ps1")):
        parts.append(script.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(parts)

REQUIRED = [
    '"CONTINUUM_VERSION=$ver" | Out-File -FilePath $env:GITHUB_ENV',
    '"CONTINUUM_BUILD_DATE=',
    '"CONTINUUM_PKGS=$($pkgs -join \',\')" | Out-File',
    'Write-Host "preflight: version=$ver binary=$bin packages=',
]


def test_the_preflight_still_exports_what_the_later_steps_read():
    text = build_text()
    missing = [line for line in REQUIRED if line not in text]
    assert not missing, (
        "the preflight no longer writes what the steps behind it read: %s" % missing)


def test_the_preflight_exits_zero_so_only_its_throw_decides_failure():
    text = build_text()
    assert "if ($providersExit -eq 1) { throw " in text, "the malformed table no longer stops the build"
    tail = text.split("if ($providersExit -eq 1) { throw ", 1)[1]
    # The indentation was the YAML's. In a file the line starts at the margin, so the check is
    # for the statement and not for the spaces in front of it.
    assert any(line.strip() == "exit 0" for line in tail.splitlines()), (
        "the step inherits python's exit code (2 for drift) without an explicit exit 0")


def test_the_converter_s_files_are_named_in_the_manifest_and_nowhere_else():
    """One list of the converter's files, and it is `ci/drawings/manifest.json`'s.

    The five names existed twice - once in the step that copies and hashes them from the
    manifest, once typed into the step that checks the payload carries them - so a file added to
    the manifest was copied and never checked, and a name edited in one place and not the other
    failed a build that was correct. The build reads `converter.files` in both places now, and
    this is what keeps a third copy from being typed.
    """
    text = build_text()
    for name in ("dwg2dxf.exe", "libredwg-0.dll", "libiconv-2.dll",
                 "libpcre2-8-0.dll", "libpcre2-16-0.dll"):
        assert f"'dwg/{name}'" not in text, (
            f"dwg/{name} is typed again in the build: the manifest's converter.files is the one "
            "list, and a second one goes stale")
