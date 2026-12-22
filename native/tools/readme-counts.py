"""Write the README's test counts from the artefacts, or check that they match.

The README said "9 of 9" and "13 of 13" while the artefacts beside it said 9 and 17.
A count typed by hand drifts the moment a case is added, and a wrong count in a
README is a claim about work that was not done. So the numbers come from the
artefacts: tests/client-tests.json carries cases/passed, and
tests/resolution-summary.md opens with "N acceptance cases, M pass".

    python3 native/tools/readme-counts.py            # print what it found
    python3 native/tools/readme-counts.py --check     # exit 1 when the README disagrees
    python3 native/tools/readme-counts.py --write     # put the found numbers in the README
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
README = ROOT / "README.md"
HANDOVER = ROOT / "HANDOVER.md"
CLIENT = ROOT / "tests" / "client-tests.json"
RESOLUTION = ROOT / "tests" / "resolution-summary.md"

CLIENT_LINE = re.compile(r"(\d+) of (\d+) offline cases")
RESOLUTION_LINE = re.compile(r"(resolution layer: )(\d+) of (\d+) cases")
TABLE_LINE = re.compile(r"(BUILT, )(\d+) of (\d+)( pass)")


def counts() -> dict:
    client = json.loads(CLIENT.read_text(encoding="utf-8"))
    text = RESOLUTION.read_text(encoding="utf-8")
    found = re.search(r"(\d+) acceptance cases,\s*(\d+) pass", text)
    if not found:
        raise SystemExit(f"{RESOLUTION} does not open with 'N acceptance cases, M pass'.")
    return {"client_cases": int(client["cases"]), "client_passed": int(client["passed"]),
            "resolution_cases": int(found.group(1)), "resolution_passed": int(found.group(2))}


def main(argv: list[str]) -> int:
    found = counts()
    print(f"client: {found['client_passed']} of {found['client_cases']} offline cases")
    print(f"resolution: {found['resolution_passed']} of {found['resolution_cases']} cases")
    docs = {path: path.read_text(encoding="utf-8") for path in (README, HANDOVER) if path.exists()}
    wanted = [
        (CLIENT_LINE, f"{found['client_passed']} of {found['client_cases']} offline cases"),
        (RESOLUTION_LINE, f"resolution layer: {found['resolution_passed']} of {found['resolution_cases']} cases"),
    ]
    table = (TABLE_LINE, f"BUILT, {found['client_passed']} of {found['client_cases']} pass")
    if "--write" in argv:
        for path, text in docs.items():
            for pattern, replacement in wanted + [table]:
                text = pattern.sub(replacement, text, count=0 if pattern is TABLE_LINE else 1)
            path.write_text(text, encoding="utf-8")
        print("README updated")
        return 0
    if "--check" in argv:
        bad = []
        for path, text in docs.items():
            for pattern, replacement in wanted + [table]:
                match = pattern.search(text)
                if match and match.group(0) != replacement:
                    bad.append(f"{path.name}: {replacement}")
        for line in bad:
            print(f"README disagrees with the artefact: expected '{line}'", file=sys.stderr)
        return 1 if bad else 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
