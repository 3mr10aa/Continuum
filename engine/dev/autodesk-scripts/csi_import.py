"""Import an official MasterFormat numbers-and-titles export into autodesk_mcp/data/csi_masterformat.json.

  python scripts/csi_import.py FILE --edition "MasterFormat 20XX" [--format text|csv] [--dry-run]

FILE comes from your own CSI licence (this repo does not contain it). Only numbers and titles are kept.
Prints a JSON report; exit code 1 if the file produced zero sections or has conflicting titles for one number,
so a bad import cannot pass silently. Levels are read from a csv 'level' column when present; for text files they are
guessed from the number pattern and stored with level_basis='pattern'."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from autodesk_mcp import csi  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--edition", required=True)
    ap.add_argument("--format", choices=["text", "csv"], default=None)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    p = Path(a.file)
    fmt = a.format or ("csv" if p.suffix.lower() == ".csv" else "text")
    text = p.read_text(encoding="utf-8-sig")
    new, report = csi.import_into(csi.load_tree(), text, fmt=fmt, source_name=p.name, edition=a.edition)
    if not a.dry_run and report["sections_added_or_updated"] > 0:
        csi.TREE_FILE.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
    report["written"] = (not a.dry_run) and report["sections_added_or_updated"] > 0
    print(json.dumps(report, ensure_ascii=False, indent=1))
    bad = report["sections_added_or_updated"] == 0 or report["title_conflicts_in_file"]
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
