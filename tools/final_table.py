"""The final table: four files, every column measured by this reader, each named.

records    records in the file's ENTITIES and BLOCKS sections
expanded   records after every placed block is unfolded (counted from the file alone)
primitives what the reader made of them, after block expansion
solids     the watertight solids built from those primitives
legend     text primitives on a legend layer, the drawing's own key
attrib     block references carrying attribute values, and the pairs they carry
unread     record types the reader has no rule for, with counts
unused     records inside block definitions the drawing never places
"""
import csv
import json
import re
import sys

sys.path.insert(0, "/workspace/ua/engine")
sys.path.insert(0, "/workspace/ua/tools")
from continuum_mcp.reader.drawing import open_drawing  # noqa: E402
from expanded_census import census as expanded_census  # noqa: E402

LEGEND = re.compile(r"legend|key|schluessel|schlüssel", re.I)


def entity_records(path):
    """Records in the ENTITIES section only, counted from the file's own code/value pairs."""
    from pathlib import Path
    from continuum_mcp.programs.unified.dxf_reader import _decode, _records

    total, section = 0, None
    for record in _records(_decode(Path(path).read_bytes())):
        if record.kind == "SECTION":
            section = record.first(2, "").strip().upper()
            continue
        if record.kind == "ENDSEC":
            section = None
            continue
        if section == "ENTITIES" and record.kind not in ("SEQEND", "VERTEX"):
            total += 1
    return total


def row(path):
    drawing = open_drawing(path)
    from continuum_mcp.reader.model import build_model

    model = build_model(path)
    ledger = model["ledger"]
    prims = drawing.prims
    legend = [p for p in prims if p["type"] == "text" and LEGEND.search(p.get("layer") or "")]
    with_attrib = [p for p in prims if p.get("attributes")]
    pairs = sum(len(p["attributes"]) for p in with_attrib)
    return {
        "file": path.rsplit("/", 1)[-1],
        "records_entities": entity_records(path),
        "records_total": sum((drawing.meta.get("file_types") or {}).values()),
        "expanded": sum(expanded_census(path).values()),
        "primitives": model["counts"]["primitives"],
        "solids": model["counts"].get("solids"),
        "legend_texts": len(legend),
        "attrib_refs": len(with_attrib),
        "attrib_pairs": pairs,
        "heights": len(model.get("heights") or []),
        "hatch_lines": sum(1 for p in drawing.prims if p.get("type") == "hatch_line"),
        "origin_suspects": len(model.get("origin_suspects") or []),
        "unread": json.dumps(ledger.get("unread_types") or {}, ensure_ascii=False),
        "unused_blocks": json.dumps(ledger.get("unused_block_records") or {}, ensure_ascii=False),
    }


if __name__ == "__main__":
    files = sys.argv[1:-1] if sys.argv[-1].endswith(".csv") else sys.argv[1:]
    out = sys.argv[-1] if sys.argv[-1].endswith(".csv") else None
    rows = [row(path) for path in files]
    if out:
        with open(out, "w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        print(f"written {out}")
    for entry in rows:
        print(entry)
