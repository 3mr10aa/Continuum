"""Writes every `run:` script of a workflow's job to its own file, one per step.

Why this exists: a syntax error inside a step's own script is not a failing step, it is a step
whose code never ran - and the only place that shows up is forty minutes into a build, after
everything before it has passed. The signature job parses each script with the same parser the
shell itself uses, in seconds, so that class of mistake is found before the build starts.

GitHub's own ${{ ... }} expressions are substituted before the shell ever sees the script, so
they are replaced here with a plain word first. Left in place, the parser reports them as
errors in scripts that run perfectly well, which is a false alarm the check cannot afford.

Usage: steps_parse.py <workflow.yml> <out-dir> [job]
"""
import pathlib
import re
import sys

EXPR = re.compile(r"\$\{\{.*?\}\}", re.S)
STEP = re.compile(r"^(\s*)- name: (.*)$")
RUN = re.compile(r"^(\s*)run: \|\s*$")
# A step whose script lives in `.github/scripts/` is one line of YAML and a file. The check has to
# follow that line, or it parses nothing and passes: the workflow was emptied into 108 files to get
# it off its 512 KB ceiling, and a check that stopped at the YAML would have gone on reporting
# "0 step script(s)" as success.
RUN_FILE = re.compile(r"^(\s*)run: \./(\.github/scripts/[A-Za-z0-9._/-]+\.ps1)\s*$")
JOB = re.compile(r"^  [A-Za-z0-9_-]+:$")


def job_span(lines, job):
    try:
        start = lines.index("  %s:" % job)
    except ValueError:
        raise SystemExit("the workflow carries no '%s' job" % job)
    for i in range(start + 1, len(lines)):
        if JOB.match(lines[i]):
            return start, i
    return start, len(lines)


def scripts(path, job):
    lines = pathlib.Path(path).read_text(encoding="utf-8").split("\n")
    start, end = job_span(lines, job)
    found = []
    name = "(no name)"
    i = start + 1
    while i < end:
        m = STEP.match(lines[i])
        if m:
            name = m.group(2).strip()
        found_file = RUN_FILE.match(lines[i])
        if found_file:
            target = pathlib.Path(found_file.group(2))
            if not target.exists():
                raise SystemExit("%s runs %s, and that file is not in the repository"
                                 % (name, found_file.group(2)))
            body = EXPR.sub("GITHUB_EXPR", target.read_text(encoding="utf-8"))
            found.append((name, body))
            i += 1
            continue
        m = RUN.match(lines[i])
        if not m:
            i += 1
            continue
        indent = len(m.group(1))
        i += 1
        block = []
        while i < end:
            line = lines[i]
            if line.strip() == "":
                block.append("")
                i += 1
                continue
            if len(line) - len(line.lstrip(" ")) <= indent:
                break
            block.append(line)
            i += 1
        while block and block[-1] == "":
            block.pop()
        indents = [len(l) - len(l.lstrip(" ")) for l in block if l.strip()]
        cut = min(indents) if indents else 0
        body = "\n".join(l[cut:] if l.strip() else "" for l in block) + "\n"
        body = EXPR.sub("GITHUB_EXPR", body)
        found.append((name, body))
    return found


def main(argv):
    if len(argv) < 3:
        raise SystemExit(__doc__)
    workflow, out = argv[1], argv[2]
    job = argv[3] if len(argv) > 3 else "windows"
    items = scripts(workflow, job)
    pathlib.Path(out).mkdir(parents=True, exist_ok=True)
    for n, (name, body) in enumerate(items, start=1):
        safe = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-")[:60] or "step"
        target = pathlib.Path(out) / ("%03d-%s.ps1" % (n, safe))
        target.write_text(body, encoding="utf-8")
        print("%s  <- %s" % (target.name, name))
    print("%d step script(s) from the '%s' job" % (len(items), job))


if __name__ == "__main__":
    main(sys.argv)
