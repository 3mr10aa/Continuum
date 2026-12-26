"""Where the reader's memory goes, measured and written down.

    python3 -m continuum_mcp.reader.measure_memory <file.dxf> [--out artifact.json]

A number in a comment is a number nobody can reproduce. This runs the two phases of a read under
tracemalloc, writes the peak and the retained total for each, and the top allocations by line, and
the difference between the two phases - so a claim about memory in this tree points at a file that
holds its own evidence.
"""
import argparse
import hashlib
import json
import os
import resource
import sys
import time
import tracemalloc


def _sha256(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def _top(snapshot, limit=30):
    rows = []
    for stat in snapshot.statistics("lineno")[:limit]:
        frame = stat.traceback.format()[0].strip() if stat.traceback else ""
        rows.append({"size_mb": round(stat.size / 1e6, 2), "blocks": stat.count,
                     "site": frame})
    return rows


def measure(path, top=30, phase="both"):
    from continuum_mcp.reader.model import build_model, open_drawing

    tracemalloc.start(1)
    started = time.time()
    drawing = open_drawing(path)
    parse_seconds = round(time.time() - started, 2)
    parse_current, parse_peak = tracemalloc.get_traced_memory()
    parse_snapshot = tracemalloc.take_snapshot()
    tracemalloc.reset_peak()
    if phase == "parse":
        tracemalloc.stop()
        return {
            "file": str(path),
            "file_sha256": _sha256(path),
            "file_bytes": os.path.getsize(path),
            "record_stream": os.environ.get("CONTINUUM_RECORD_STREAM", "slices"),
            "reproduce": (f"CONTINUUM_MAX_DXF_MB=300 CONTINUUM_RECORD_STREAM="
                          f"{os.environ.get('CONTINUUM_RECORD_STREAM', 'slices')} python3 -m "
                          f"continuum_mcp.reader.measure_memory {path} --phase parse --out <json>"),
            "primitives": len(drawing.prims),
            "parse": {"seconds": parse_seconds,
                      "peak_mb": round(parse_peak / 1e6, 1),
                      "retained_mb": round(parse_current / 1e6, 1),
                      "top": _top(parse_snapshot, top)},
            "rss_peak_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024,
            "rss_note": "parse only: a number that includes the model build is a different number",
        }

    started = time.time()
    model = build_model(path)
    model_seconds = round(time.time() - started, 2)
    model_current, model_peak = tracemalloc.get_traced_memory()
    model_snapshot = tracemalloc.take_snapshot()
    tracemalloc.stop()

    diff = model_snapshot.compare_to(parse_snapshot, "lineno")[:top]
    return {
        "file": str(path),
        "file_sha256": _sha256(path),
        "record_stream": os.environ.get("CONTINUUM_RECORD_STREAM", "slices"),
        "file_bytes": os.path.getsize(path),
        "reproduce": (f"CONTINUUM_MAX_DXF_MB=300 python3 -m continuum_mcp.reader.measure_memory "
                      f"{path} --out <json>"),
        "primitives": len(drawing.prims),
        "parse": {"seconds": parse_seconds,
                  "peak_mb": round(parse_peak / 1e6, 1),
                  "retained_mb": round(parse_current / 1e6, 1),
                  "top": _top(parse_snapshot, top)},
        "model": {"seconds": model_seconds,
                  "peak_mb": round(model_peak / 1e6, 1),
                  "retained_mb": round(model_current / 1e6, 1),
                  "top": _top(model_snapshot, top)},
        "model_minus_parse": [{"size_mb": round(stat.size_diff / 1e6, 2),
                               "blocks": stat.count_diff,
                               "site": stat.traceback.format()[0].strip()}
                              for stat in diff],
        "rss_peak_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024,
        "note": ("peak is transient by nature: the retained total is what stays, the difference "
                 "between them is memory that was allocated and freed during the read"),
        "rss_note": ("rss_peak_mb is the whole process after parse AND model build. A number "
                     "measured on the parse alone is a different number on the same file and is "
                     "not comparable: quote the scope with it."),
        "model_kind": model.get("kind"),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path")
    parser.add_argument("--out")
    parser.add_argument("--top", type=int, default=30)
    parser.add_argument("--phase", choices=("parse", "both"), default="both")
    args = parser.parse_args(argv)
    result = measure(args.path, args.top, args.phase)
    text = json.dumps(result, indent=1)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
        print(f"wrote {args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
