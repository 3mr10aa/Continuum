"""Regenerate SHA256SUMS.json and SHA256SUMS.txt at the repository root.

Reproducible by hand: run `python3 native/tools/make-manifest.py` from the repo root.
Standard library only.

Two things beyond the file hashes, because a build that cannot be reproduced is not
evidence:

  build_dependencies  the SDKs and runtimes the builds in this tree actually need, with
                      the versions that were installed here.
  reference_sets      every Autodesk reference assembly the readers compile against,
                      its assembly and file version, whether it is mixed-mode, and
                      whether it can be loaded into a .NET process on Linux at all.
                      That last column is a property of the assembly, not of our work.
"""

import datetime
import subprocess
import hashlib
import json
import os
import sys

EXCLUDES = [
    "MANIFEST.json",
    "SHA256SUMS.json",
    "SHA256SUMS.txt",
    "*.pyc",
    "__pycache__/",
    "native/*/bin/",
    "native/*/obj/",
    "native/revit-appbundle/Contents/*.dll",
]
SKIP_DIRECTORIES = {".git", "__pycache__", "bin", "obj", ".vs", "internal-notes",
                    "target", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".venv",
                    "node_modules"}
SKIP_FILES = {"SHA256SUMS.json", "SHA256SUMS.txt", "MANIFEST.json", ".gitignore"}

BUILD_DEPENDENCIES = [
    {
        "tool": ".NET SDK",
        "version": "8.0.428",
        "needed_for": "the net8 targets (Revit 2026, Inventor, Civil 3D, and the Python "
                      "registry's pythonnet host) and every build in native/ except the net10 target",
        "installed_at": "$HOME/dotnet",
    },
    {
        "tool": ".NET SDK",
        "version": "10.0.405",
        "needed_for": "the net10 target of native/revit (Revit 2027); the Revit 2027 "
                      "packages support net10.0-windows7.0 only",
        "installed_at": "$HOME/dotnet10",
    },
    {
        "tool": "pythonnet + Python 3",
        "version": "as installed in the sandbox",
        "needed_for": "native/registry.py calling the .NET entry points; without it the "
                      "registry refuses by name (HostUnavailable), it does not guess",
        "installed_at": "system",
    },
]

REFERENCE_SETS = [
    {
        "product": "Revit",
        "year": 2027,
        "package": "Nice3point.Revit.Api.RevitAPI 2027.0.0 (net10.0-windows7.0)",
        "assembly": "RevitAPI.dll",
        "assembly_version": "27.0.0.0",
        "file_version": "27.0.0.370",
        "sha256": "fa938ecb4e4c0a4c03abe345655c342f1c3209c726fdfdb302eca19ea4e7acc9",
        "mixed_mode": True,
        "loads_in_dotnet_on_linux": False,
        "note": "pinned for the net10 target. 2027.0.20 reports 27.0.20.0 / 27.0.20.10 and "
                "2027.4.0 reports 27.4.0.0 / 27.4.0.31; both compile too, and the release "
                "build is pinned so the reader binds to the surface a 2027 install has",
    },
    {
        "product": "Revit",
        "year": 2026,
        "package": "Nice3point.Revit.Api.RevitAPI 2026.4.0 (net8.0-windows7.0)",
        "assembly": "RevitAPI.dll",
        "assembly_version": "26.4.0.0",
        "file_version": "26.4.0.32",
        "mixed_mode": True,
        "loads_in_dotnet_on_linux": False,
        "note": "the net8 target, and the year the Design Automation AppBundle packages",
    },
    {
        "product": "Civil 3D",
        "year": 2027,
        "package": "Civil3D.NET 13.9.628 (net10.0)",
        "assembly": "AeccDbMgd.dll",
        "assembly_version": "13.9.0.628",
        "mixed_mode": True,
        "loads_in_dotnet_on_linux": False,
        "note": "readers in this tree compile against 13.8.1516 (Civil 3D 2026); 13.9.628 is the 2027 set",
    },
    {
        "product": "AutoCAD",
        "year": 2027,
        "package": "AutoCAD.NET.Model 26.0.0 / AutoCAD.NET.Core 26.0.0 (net10.0)",
        "assembly": "AcDbMgd.dll",
        "assembly_version": "26.0.0.0",
        "mixed_mode": False,
        "loads_in_dotnet_on_linux": True,
        "note": "acdbmgd is pure IL and resolves types at run time here",
    },
    {
        "product": "AutoCAD",
        "year": 2026,
        "package": "AutoCAD.NET.Model 25.0.0 / AutoCAD.NET.Core 25.0.0 (net8.0)",
        "assembly": "AcDbMgd.dll",
        "assembly_version": "25.0.0.0",
        "mixed_mode": False,
        "loads_in_dotnet_on_linux": True,
        "note": "the net8 target of native/autocad; pure IL, so it loads and resolves here",
    },
    {
        "product": "3ds Max",
        "year": 2022,
        "package": "3dsMax_API_x64 2022.0.2 (net8.0)",
        "assembly": "Autodesk.Max.dll",
        "assembly_version": "24.0.0.923",
        "mixed_mode": False,
        "loads_in_dotnet_on_linux": True,
        "note": "pure IL; it loads and answers with a null host, which is the refusal the reader reports",
    },
    {
        "product": "Navisworks",
        "year": 2026,
        "package": "Speckle.Navisworks.API 2026.0.1 (net48)",
        "assembly": "Autodesk.Navisworks.Api.dll",
        "assembly_version": "23.0.0.0",
        "mixed_mode": True,
        "loads_in_dotnet_on_linux": False,
        "note": "package says 2026, assembly says 23.0.0.0; mixed-mode, so metadata only here",
    },
    {
        "product": "Inventor",
        "year": 2026,
        "package": "TylerWarner.Inventor.Api.Interop 2026.4.1 (net8.0)",
        "assembly": "Autodesk.Inventor.Interop.dll",
        "assembly_version": "30.40.43500.0",
        "mixed_mode": False,
        "loads_in_dotnet_on_linux": True,
        "note": "pure IL and strong-named; loads and resolves Inventor.Application here",
    },
]

REFERENCE_SETS_RULE = (
    "mixed_mode is read from the CLR header of the file itself: ILONLY=False with "
    "NATIVE_ENTRYPOINT=True. A mixed-mode assembly cannot be loaded into a .NET process "
    "on Linux, for any purpose, so a type can only be resolved from its metadata. That "
    "is a permanent property of the assembly, not a gap in the tooling. Nothing in this "
    "column says anything about whether the product is installed."
)


def ignored_paths(root, paths):
    """Paths in `paths` that git ignores under `root`.

    A hash record that covers build output is a directory listing, not a record: it is
    large, it changes on every build, and nobody can check a file against it. So the
    generator asks git which of the files it collected are ignored, and refuses to write
    anything when the answer is not empty. Outside a git checkout (a plain copy of the
    tree) there is no ignore list to consult and the SKIP_DIRECTORIES above are the only
    filter; that is said in the output rather than assumed.
    """
    if not paths or not os.path.isdir(os.path.join(root, ".git")):
        return None
    try:
        completed = subprocess.run(["git", "-C", root, "check-ignore", "--stdin"],
                                   input="\n".join(paths), capture_output=True, text=True)
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode not in (0, 1):
        return None
    return sorted(line for line in completed.stdout.splitlines() if line.strip())



def tracked_paths(root):
    """Every file git has in the tree, or None outside a checkout.

    The generator used to walk the filesystem, and `check-ignore` was the only question it asked
    git. That leaves untracked files that are not ignored - build output nobody gitignored, a
    scratch file - recorded in the manifest and then absent from every checkout of the same
    commit: CI reported `in the manifest but not in the tree: .git` and, later, 23 `.o` files and
    a `conversations/current` under shell-slint/. A record of the tree has to be a record of the
    tree, so the question is asked of git, which is the thing that decides what the tree is.
    """
    try:
        completed = subprocess.run(["git", "-C", root, "ls-files", "-z"],
                                   capture_output=True, text=True)
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return sorted(path for path in completed.stdout.split("\0") if path)


def excluded(path):
    """The same filters the walk applied, in terms of a repository-relative path."""
    name = path.rsplit("/", 1)[-1]
    if name in SKIP_FILES or name.endswith(".pyc"):
        return True
    parts = path.split("/")
    if any(part in SKIP_DIRECTORIES for part in parts[:-1]):
        return True
    if path.startswith("native/revit-appbundle/Contents/") and name.endswith(".dll"):
        return True
    # The drawing suite results record one run on one machine, and its whole point is that it is
    # regenerated before every bundle. A manifest line for it would make the tree disagree with
    # itself every time it is written, and the manifest is the thing that has to stay true.
    if path == "ci/drawings/suite-results.json":
        return True
    return path in ("native/revit-appbundle/Contents.sha256", "native/revit-appbundle/SHA256SUMS.txt")


def blob_entries(root, paths, revision=":"):
    """The bytes git stores for each path, hashed - not the bytes in the working tree.

    A working-tree file is a checkout, and a checkout is not the content: core.autocrlf rewrites
    line endings on Windows, .gitattributes can rewrite them anywhere, and a file somebody opened
    and saved is not the file that was committed. A manifest that pins a working-tree hash pins
    whatever the checkout did, and that is how the gate refused a drawing on 24 December 2026 for
    a difference git made: 456ddd32 on the Windows runner against a050b988 where the file was
    generated.

    So the hash comes from the blob. `git cat-file --batch` answers every path in one process -
    one subprocess per file over 1,400 files is a wait nobody would keep paying.
    """
    request = "".join(revision + path + "\n" for path in paths).encode()
    completed = subprocess.run(["git", "-C", root, "cat-file", "--batch"],
                               input=request, capture_output=True)
    if completed.returncode != 0:
        raise RuntimeError("git cat-file --batch failed: %s"
                           % completed.stderr.decode("utf-8", "replace")[:300])
    data, at, entries = completed.stdout, 0, []
    for path in paths:
        end = data.index(b"\n", at)
        header = data[at:end].decode("utf-8", "replace").split()
        at = end + 1
        if len(header) < 3 or header[-1] == b"missing".decode():
            raise RuntimeError("git has no blob for %s: %s" % (path, " ".join(header)))
        size = int(header[2])
        body = data[at:at + size]
        at += size + 1  # the newline git writes after each body
        entries.append({"path": path, "bytes": size,
                        "sha256": hashlib.sha256(body).hexdigest()})
    return entries

def collect_head(root):
    """The tree as a fresh checkout of HEAD gets it, which is what CI sees.

    --check-manifest compares the manifest with the index, and the manifest is written from the
    index, so the two agree even when the index is a commit behind the work: d6e8d4f75, f9e6e51ce
    and d29ce75bf all passed the local check and were refused by premerge four minutes into a
    build. A check that cannot disagree with what it checks is not a check. This one reads HEAD.
    """
    completed = subprocess.run(["git", "-C", root, "ls-tree", "-r", "--name-only", "-z", "HEAD"],
                               capture_output=True)
    if completed.returncode != 0:
        raise RuntimeError("git has no HEAD to compare the manifest with")
    names = [name.decode("utf-8", "replace") for name in completed.stdout.split(b"\0") if name]
    entries = blob_entries(root, [name for name in names if not excluded(name)], revision="HEAD:")
    entries.sort(key=lambda item: item["path"])
    return entries


def collect(root):
    tracked = tracked_paths(root)
    if tracked is not None:
        entries = blob_entries(root, [path for path in tracked if not excluded(path)])
        entries.sort(key=lambda item: item["path"])
        return entries
    entries = []
    for directory, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRECTORIES)
        for name in sorted(files):
            if name in SKIP_FILES or name.endswith(".pyc"):
                continue
            path = os.path.relpath(os.path.join(directory, name), root)
            if path.startswith("native/revit-appbundle/Contents/") and name.endswith(".dll"):
                continue
            if path in ("native/revit-appbundle/Contents.sha256", "native/revit-appbundle/SHA256SUMS.txt"):
                continue
            with open(os.path.join(directory, name), "rb") as handle:
                data = handle.read()
            entries.append({"path": path, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    entries.sort(key=lambda item: item["path"])
    return entries


MANIFEST = "MANIFEST.json"


def write_manifest(root, entries):
    """Every file in the tree, with its size and hash, in MANIFEST.json.

    The manifest described 35 files while the tree held 407: it was written for a
    hand-picked package and never regenerated, so the one document a reader would
    trust to say what is in the repository described a twelfth of it. It is now
    generated from the tree. A file that already carries a state and a purpose keeps
    them; a file nobody has classified yet is listed with state "unclassified" rather
    than left out, so the count is honest and the gap is visible.
    """
    path = os.path.join(root, MANIFEST)
    previous = {}
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                previous = {item.get("path"): item for item in json.load(handle).get("files", [])}
        except (OSError, ValueError):
            previous = {}
    files = []
    for item in entries:
        known = previous.get(item["path"], {})
        row = {"path": item["path"], "bytes": item["bytes"], "sha256": item["sha256"],
               "state": known.get("state") or "unclassified"}
        if known.get("purpose"):
            row["purpose"] = known["purpose"]
        files.append(row)
    document = {"package": "continuum", "form": "repository tree",
                "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
                # No file_count here. A count stored beside the list it counts goes stale the
                # moment a file is added, and a reader that trusts it reads a number that was
                # true once - which is how a tree with 1491 files was described as 1489 and the
                # gate refused it. The list is the count: len(files) is computed where it is
                # needed, from the same list the check compares.
                "files": files,
                "unclassified": [row["path"] for row in files if row["state"] == "unclassified"]}
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=1)
        handle.write("\n")
    print("manifest: %d files, %d unclassified" % (len(files), len(document["unclassified"])))
    return 0


def check_manifest(root, entries):
    """Exit 1 when MANIFEST.json no longer describes the tree."""
    path = os.path.join(root, MANIFEST)
    if not os.path.exists(path):
        sys.stderr.write("no %s to check\n" % MANIFEST)
        return 1
    with open(path, "r", encoding="utf-8") as handle:
        recorded = {item["path"]: item for item in json.load(handle).get("files", [])}
    actual = {item["path"]: item for item in entries}
    problems = []
    for name in sorted(set(actual) - set(recorded)):
        problems.append("not in the manifest: " + name)
    for name in sorted(set(recorded) - set(actual)):
        problems.append("in the manifest but not in the tree: " + name)
    # Hashes are deliberately not compared here. A hash gate goes red on every commit
    # that touches any file, and a gate that is always red teaches people to skip it.
    # What this catches is the defect it exists for: a manifest that describes part of
    # the tree. File contents are SHA256SUMS' job, and that file is checked on its own.
    # A hash in the manifest that is not the hash of the blob is a hash of a checkout: it was
    # computed from a working-tree file, and the working tree is what git rewrites. It is refused
    # rather than reported, because a manifest that describes something other than the content is
    # worse than no manifest - the gate reads it and refuses a file that never changed.
    changed = [name for name in sorted(set(actual) & set(recorded))
               if actual[name]["sha256"] != recorded[name].get("sha256")]
    if changed:
        problems.append("%d file(s) hash differently from their blob, so the manifest was written "
                        "from a working tree rather than from git: first %s"
                        % (len(changed), ", ".join(changed[:5])))
    # Off by default, because a clean clone would print it on every run and a gate that
    # talks about work it does not gate teaches people to skim its output. Ask for it with
    # MANIFEST_REPORT_CHANGED=1 when you actually want the list.
    if changed:
        print("contents changed since the manifest was written (%d file(s)): regenerate it, the "
              "hash comes from the blob and not from the working tree" % len(changed))
    for line in problems[:20]:
        sys.stderr.write(line + "\n")
    if problems:
        sys.stderr.write("%d file(s) disagree; run --manifest to regenerate\n" % len(problems))
        return 1
    print("manifest lists the tree: %d files" % len(actual))
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # Two jobs, two flags, and a bare call is neither. It used to write SHA256SUMS.* and leave
    # MANIFEST.json as it was while printing a file count that read like success - and that is
    # exactly how a commit shipped a manifest missing three new files and carrying five stale
    # hashes until premerge refused it (d6e8d4f75). A tool that reports a number for work it
    # did not do is worse than a tool that stops.
    if not ({"--manifest", "--check-manifest", "--check-head", "--sums"} & set(argv)):
        sys.stderr.write(
            "refusing to run with no flag: a bare call writes SHA256SUMS.* and leaves "
            "MANIFEST.json untouched, so the number it prints is not the work it did.\n"
            "  python3 native/tools/make-manifest.py --manifest        # write MANIFEST.json\n"
            "  python3 native/tools/make-manifest.py --sums            # write SHA256SUMS.*\n"
            "  python3 native/tools/make-manifest.py --check-manifest  # compare the index\n"
            "  python3 native/tools/make-manifest.py --check-head      # compare the commit (pre-push)\n")
        return 2
    root = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
    # This tool reads the git index, not the working tree: a new file that is not staged is not
    # in `git ls-files` yet, and an edited file that is not staged hashes as its old blob. So a
    # manifest written over a dirty tree is a manifest of a tree that does not exist - which is
    # how d6e8d4f75 and then d29ce75bf shipped a manifest missing a file and carrying one stale
    # hash, each time refused by premerge four minutes into a build.
    if "--check-head" in argv:
        return check_manifest(root, collect_head(root))
    if "--check-manifest" not in argv:
        status = subprocess.run(["git", "-C", root, "status", "--porcelain"],
                                capture_output=True, text=True).stdout
        # Only what the index does not already hold: a staged change (`M ` in the first column)
        # is what this tool reads, and refusing on it would refuse the very order that works.
        dirty = [line for line in status.splitlines()
                 if line.startswith("??") or (len(line) > 1 and line[1] != " ")]
        if dirty:
            sys.stderr.write(
                "refusing to write a manifest over an unstaged tree: %d path(s) differ from the "
                "index, so their hashes would be the old ones and a new file would be missing.\n"
                "  git add -A && python3 native/tools/make-manifest.py --manifest && "
                "python3 native/tools/make-manifest.py --sums && git add -A\n" % len(dirty))
            for line in dirty[:5]:
                sys.stderr.write("  " + line + "\n")
            return 3
    entries = collect(root)
    if "--manifest" in argv or "--check-manifest" in argv:
        # Git-ignored files are not part of the tree a reader gets: the run log, the key
        # store and session.json exist on the machine that ran the engine and nowhere
        # else. Without this filter the manifest listed three of them and CI, which never
        # has them, failed on files that were never in the repository.
        ignored = ignored_paths(root, [item["path"] for item in entries]) or []
        entries = [item for item in entries if item["path"] not in set(ignored)]
    if "--manifest" in argv:
        return write_manifest(root, entries)
    if "--check-manifest" in argv:
        return check_manifest(root, entries)
    ignored = ignored_paths(root, [item["path"] for item in entries])
    if ignored:
        sys.stderr.write("refusing to write a hash record over ignored paths: %d collected "
                         "path(s) are ignored by git, first %s\n"
                         % (len(ignored), ", ".join(ignored[:5])))
        return 2
    document = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "root": "continuum",
        "excludes": EXCLUDES,
        # The same rule as the tree manifest: the list is the count. total_bytes stays because
        # it is a sum a reader can recompute from the same rows, and nothing compares it to a
        # stored expectation.
        "total_bytes": sum(item["bytes"] for item in entries),
        "build_dependencies": BUILD_DEPENDENCIES,
        "reference_sets": REFERENCE_SETS,
        "reference_sets_rule": REFERENCE_SETS_RULE,
        "files": entries,
    }
    with open(os.path.join(root, "SHA256SUMS.json"), "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=1)
        handle.write("\n")
    with open(os.path.join(root, "SHA256SUMS.txt"), "w", encoding="utf-8") as handle:
        for item in entries:
            handle.write("%s  %s\n" % (item["sha256"], item["path"]))
    print("files: %d, bytes: %d, reference sets: %d, ignored paths: %s"
          % (len(entries), document["total_bytes"], len(REFERENCE_SETS),
             "not checked (no git checkout)" if ignored is None else "none"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
