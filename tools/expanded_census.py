"""How many records a drawing draws once its blocks are placed: counted from the file alone.

Not a reader: it takes the DXF's records as code/value pairs, keeps the block definitions, and
for every INSERT puts the block's records in place of the reference, all the way down. That is
the `expanded` column - records after unfolding the blocks - and it is counted from the file,
not from what a reader made of it.

    python3 tools/expanded_census.py FILE [FILE ...]
"""
import collections
import sys

sys.path.insert(0, "/workspace/ua/engine")
from continuum_mcp.programs.unified.dxf_reader import _decode, _records  # noqa: E402
from pathlib import Path  # noqa: E402

#: Records that hold the file together or describe a block rather than draw: not counted.
STRUCTURE = {"SECTION", "ENDSEC", "EOF", "BLOCK", "ENDBLK", "SEQEND", "VERTEX", "TABLE",
             "ENDTAB", "LAYER", "STYLE", "APPID", "DIMSTYLE", "VPORT", "LTYPE", "CLASS",
             "VIEWPORT"}


def census(path):
    text = _decode(Path(path).read_bytes())
    definitions, entities = {}, []
    section, block = None, None
    for record in _records(text):
        if record.kind == "SECTION":
            section = record.first(2, "").strip().upper()
            continue
        if record.kind == "ENDSEC":
            section = None
            continue
        if section == "BLOCKS":
            if record.kind == "BLOCK":
                block = (record.first(2, "") or "").strip().upper()
                definitions.setdefault(block, [])
                continue
            if record.kind == "ENDBLK":
                block = None
                continue
            if block is not None and record.kind not in STRUCTURE:
                definitions[block].append(record)
        elif section == "ENTITIES" and record.kind not in STRUCTURE:
            entities.append(record)

    counted = collections.Counter()

    def place(record, depth=0):
        if record.kind == "INSERT" and depth < 16:
            name = (record.first(2, "") or "").strip().upper()
            for child in definitions.get(name, ()):
                place(child, depth + 1)
            return
        counted[record.kind] += 1

    for record in entities:
        place(record)
    return counted


if __name__ == "__main__":
    for path in sys.argv[1:]:
        counted = census(path)
        print(f"{path.rsplit('/', 1)[-1]}: expanded {sum(counted.values())} records")
        for name, count in counted.most_common():
            print(f"   {name:<14} {count}")
