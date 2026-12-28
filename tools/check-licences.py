#!/usr/bin/env python3
"""Fail the build when any file in the tree declares no licence.

A file is licensed if either:
  * it contains a line with an SPDX-License-Identifier, or
  * a path glob in REUSE.toml covers it.

Every SPDX identifier used must have a text in LICENSES/<id>.txt, or be a
LicenseRef-* whose text is LICENSES/<id>.txt.

What counts as "a file in the tree": the files git tracks, when the root is a git checkout, and
every file on disk only when it is not one. A file this build made is not a file this tree
carries. On 28 December this check ran in the step that assembles the payload, over a working
tree that also held `build-mel-port/` (CMake's own output, 281 files) and the downloaded
`py-embed.zip`, and it reported 283 files with no licence - not one of them ours to license, and
every one of them in `.gitignore`. The payload's own contents are checked separately, by
`--binaries`, which is where what actually ships is measured.

Usage: python3 tools/check-licences.py [--root .]
Exit: 0 when every file is covered, 1 with a list of the uncovered ones.
"""
import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "dist", "build", "bin", "obj"}
SKIP_FILES = {".DS_Store"}
SPDX_RE = re.compile(r"SPDX-License-Identifier:\s*([^\*]+)")


def read_reuse(root):
    """Minimal reader for the subset of REUSE.toml we use: [[annotations]] blocks with
    path (string or array), SPDX-License-Identifier and optional precedence."""
    path = os.path.join(root, "REUSE.toml")
    if not os.path.exists(path):
        return []
    blocks, cur = [], None
    for raw in open(path, encoding="utf-8"):
        line = raw.strip()
        if line.startswith("[[annotations]]"):
            if cur:
                blocks.append(cur)
            cur = {"path": [], "licence": None, "precedence": "closest"}
        elif cur is not None and "=" in line and not line.startswith("#"):
            key, _, val = line.partition("=")
            key, val = key.strip(), val.strip().strip('"')
            if key == "path":
                if val.startswith("["):
                    cur["path"] = re.findall(r'"([^"]+)"', val)
                else:
                    cur["path"] = [val]
            elif key == "SPDX-License-Identifier":
                cur["licence"] = val
            elif key == "precedence":
                cur["precedence"] = val
    if cur:
        blocks.append(cur)
    return blocks


def tracked_files(root):
    """The files git tracks under root, relative and slash-separated; None when it is not a repo."""
    try:
        done = subprocess.run(["git", "-C", root, "ls-files", "-z"],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    names = [name for name in done.stdout.decode("utf-8", "replace").split("\0") if name]
    return names or None


def files_on_disk(root):
    """Every file under root, relative, for a tree that is not a git checkout."""
    names = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if name in SKIP_FILES:
                continue
            names.append(os.path.relpath(os.path.join(dirpath, name), root).replace(os.sep, "/"))
    return names


def covered(rel, blocks):
    for b in blocks:
        for pat in b["path"]:
            pat = pat.rstrip("/")
            if fnmatch.fnmatch(rel, pat) or rel == pat or rel.startswith(pat + "/"):
                return b["licence"]
    return None


BINARY_SUFFIXES = (".exe", ".dll")

#: Where the payload's own binaries are not. A Python wheel's compiled modules (`py/Lib/
#: site-packages/**`) are covered by the package's own licence and its CREDITS row, and asking
#: each `.pyd` to be named by hand turned the first real run of this guard into 461 lines about
#: PIL and numpy (run 52258110540, step 47, 08:52:44Z). The rule is about the programs the
#: payload carries, not about every compiled file a wheel happened to ship.
NOT_OUR_BINARIES = ("site-packages", "__pycache__", "/.git/")

#: The program's own binary: covered by this repository's LICENSE, not a third-party notice. It
#: is named here so the rule is explicit instead of every first-party file being quietly skipped.
FIRST_PARTY = {"continuum-ui.exe"}

#: Where the one pin of the DWG converter lives, and the header that marks a file as superseded.
CONVERTER_MANIFEST = os.path.join("ci", "drawings", "manifest.json")
SUPERSEDED_HEADER = "UNUSED — superseded by ci/drawings/manifest.json"


def check_converter_pin(root):
    """One version of LibreDWG in the tree, the manifest's, and no second one anywhere.

    On 28 December the tree carried three: 0.13.4 in local_runtime/libredwg.py, 0.15 in a release
    page, 0.15.9622 in the manifest and CREDITS.md. The payload is built from the manifest, so a
    second number is not a note - it is a second answer to "what ships", and the next person to
    read it would update the wrong one. A file may say a different version only if its first lines
    carry the header that says it is superseded and must not be updated.
    """
    manifest_path = os.path.join(root, CONVERTER_MANIFEST)
    if not os.path.exists(manifest_path):
        return []
    with open(manifest_path, encoding="utf-8") as handle:
        converter = (json.load(handle) or {}).get("converter") or {}
    pinned_version = str(converter.get("version") or "").strip()
    pinned_sha = str(converter.get("sha256") or "").strip().lower()
    if not pinned_version:
        return [f"{CONVERTER_MANIFEST}: no converter.version, so nothing can be checked against it"]
    # What a second pin looks like: the version string, any LibreDWG archive name, and any
    # 64-hex string that the manifest does not pin.
    # Only a line that names LibreDWG is a line about the converter's version. A bare `0.31`
    # anywhere in the tree is a DWG format version or a sample file's name, and a rule that read
    # every `0.x` as a pin reported 0.31, 0.405 and 0.628 from a file of drawing hashes.
    version_re = re.compile(r"\b0\.\d+(?:\.\d+)*\b")
    archive_re = re.compile(r"libredwg-[0-9][0-9A-Za-z.\-]*win64\.zip", re.IGNORECASE)
    problems = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if not name.lower().endswith((".py", ".ps1", ".yml", ".yaml", ".md", ".json", ".txt")):
                continue
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if rel in (CONVERTER_MANIFEST.replace(os.sep, "/"), "tools/check-licences.py"):
                # This file names the old versions in the rule that finds them; the manifest is
                # the pin everything is compared to.
                continue
            try:
                text = open(full, encoding="utf-8", errors="replace").read()
            except OSError:
                continue
            if SUPERSEDED_HEADER in "\n".join(text.splitlines()[:12]):
                continue
            for number, line in enumerate(text.splitlines(), start=1):
                if "libredwg" not in line.lower():
                    continue
                for found in set(version_re.findall(line)):
                    if found != pinned_version and not pinned_version.startswith(found):
                        problems.append(f"{rel}:{number}: says LibreDWG {found}, and the manifest "
                                        f"pins {pinned_version}")
                for archive in set(archive_re.findall(line)):
                    if pinned_version not in archive:
                        problems.append(f"{rel}:{number}: names {archive}, and the manifest pins a "
                                        f"{pinned_version} archive")
    if problems:
        print(f"converter pin: {len(problems)} place(s) disagree with {CONVERTER_MANIFEST}")
        for line in problems[:20]:
            print(f"  OTHER PIN: {line}")
    else:
        print(f"converter pin: one version in the tree, {pinned_version}")
    return problems


def named_in(text, filename):
    """Is this file named in the text, by its name or by a glob that covers it?

    A glob and not a literal: the payload carries `ggml-cpu-*.dll`, fourteen kernels whose names
    differ by the CPU feature they were built for, and a guard that demanded each one by name
    would fail a build that is correct - or, worse, be given fourteen lines to keep quiet, and
    then miss the fifteenth.
    """
    for token in re.findall(r"[A-Za-z0-9._*?\-/\\]+\.(?:exe|dll|pyd)", text, re.IGNORECASE):
        token = os.path.basename(token.replace("\\", "/"))
        if fnmatch.fnmatch(filename.lower(), token.lower()):
            return True
    return False


def check_binaries(package_dir, root):
    """Every binary in the payload is named in NOTICE and in CREDITS.md.

    A DLL that ships without a notice is a licence obligation nobody wrote down, and the only
    place it can be caught is where the payload is assembled - which is why this runs after the
    staging steps and not in the licence gate that runs before anything is built.
    """
    notice = os.path.join(root, "NOTICE")
    credits = os.path.join(root, "CREDITS.md")
    missing = []
    binaries = []
    for dirpath, _dirs, files in os.walk(package_dir):
        here = dirpath.replace(os.sep, "/")
        if any(part in here for part in NOT_OUR_BINARIES):
            continue
        for name in files:
            if name.lower().endswith(BINARY_SUFFIXES):
                binaries.append(os.path.join(dirpath, name))
    if not binaries:
        print("binaries: none in the payload, nothing to name")
        return []
    notice_text = open(notice, encoding="utf-8", errors="replace").read() if os.path.exists(notice) else ""
    credits_text = open(credits, encoding="utf-8", errors="replace").read() if os.path.exists(credits) else ""
    for path in sorted(binaries):
        name = os.path.basename(path)
        rel = os.path.relpath(path, package_dir).replace(os.sep, "/")
        if name.lower() not in FIRST_PARTY and not named_in(notice_text, name):
            missing.append(f"{rel}: not named in NOTICE")
        if not named_in(credits_text, name):
            missing.append(f"{rel}: not named in CREDITS.md")
    print(f"binaries: {len(binaries)} in the payload, {len(missing)} without a notice")
    for line in missing:
        print(f"  NO NOTICE: {line}")
    return missing


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--binaries", default="",
                    help="a payload directory whose .exe/.dll files must be named in NOTICE and "
                         "CREDITS.md; run it after the payload is assembled, not before")
    args = ap.parse_args()
    root = os.path.abspath(args.root)
    blocks = read_reuse(root)
    declared, uncovered = {}, []
    tracked = tracked_files(root)
    checked_from = "git tracks" if tracked else "on disk (not a git checkout)"
    for rel in (tracked or files_on_disk(root)):
        if rel == "REUSE.toml" or rel.startswith("LICENSES/"):
            continue
        lic = covered(rel, blocks)
        if not lic:
            try:
                with open(os.path.join(root, rel), encoding="utf-8", errors="ignore") as fh:
                    head = fh.read(4096)
                m = SPDX_RE.search(head)
                lic = m.group(1).strip() if m else None
            except OSError:
                lic = None
        if lic:
            declared[rel] = lic
        else:
            uncovered.append(rel)

    def texts_for(identifier):
        # "A WITH B" needs a text for A and a text for B.
        return [part.strip() for part in identifier.split(" WITH ")]

    missing_texts = sorted({part for l in declared.values() for part in texts_for(l)
                            if not os.path.exists(os.path.join(root, "LICENSES", part + ".txt"))})

    print(f"checked {len(declared) + len(uncovered)} files {checked_from}, {len(declared)} "
          f"declared, {len(uncovered)} not")
    for rel in uncovered[:40]:
        print(f"  NO LICENCE: {rel}")
    if len(uncovered) > 40:
        print(f"  ... and {len(uncovered) - 40} more")
    for m in missing_texts:
        print(f"  MISSING TEXT: LICENSES/{m}.txt")

    pin_problems = check_converter_pin(root)
    binary_problems = check_binaries(args.binaries, root) if args.binaries else []

    if uncovered or missing_texts or pin_problems or binary_problems:
        if uncovered or missing_texts:
            print("FAIL: every file must declare a licence and every identifier must have a text")
        if pin_problems:
            print("FAIL: one converter version in the tree, and it is the manifest's")
        if binary_problems:
            print("FAIL: every binary in the payload is named in NOTICE and in CREDITS.md")
        return 1
    print("OK: every file declares a licence, every identifier has a text, one converter pin, "
          "and every shipped binary is named")
    return 0


if __name__ == "__main__":
    sys.exit(main())
