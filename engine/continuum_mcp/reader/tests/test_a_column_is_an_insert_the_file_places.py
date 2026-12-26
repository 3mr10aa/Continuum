"""A column is an INSERT, and the file has 99 of them.

The reader said 99 columns and the official line said 13, and neither could settle it because both
were readers. This counts the drawing's own records: DXF is a stream of (group code, value) pairs,
and an INSERT is a record whose code 0 is INSERT with its block name in code 2. Nothing here calls
the reader, so the number is the file's.

The answer: 1,549 INSERT records over 19 block names, and 99 of them place a block whose name holds
"column" - 44 x hanging_25, 35 x hanging_29, 20 x hanging_33. The reader's 99 is the file's 99, and
the official line's 13 is the number that needs explaining.
"""

import collections

import pytest

pytestmark = pytest.mark.needs_drawing("26-3")


def _pairs(path):
    with open(path, "r", errors="ignore") as handle:
        lines = [line.rstrip("\r\n") for line in handle]
    for index in range(0, len(lines) - 1, 2):
        yield lines[index].strip(), lines[index + 1].strip()


def _records(path):
    """Every record as a dict of its first value per group code, with its section."""
    section, record = "", {}
    for code, value in _pairs(path):
        if code == "0":
            if record:
                yield section, record
            record = {"0": value}
        else:
            if code == "2" and record.get("0") == "SECTION":
                section = value
            record.setdefault(code, value)
    if record:
        yield section, record


@pytest.fixture
def inserts(drawing_path):
    return [record for _, record in _records(str(drawing_path)) if record.get("0") == "INSERT"]


def test_the_file_places_1549_inserts_over_19_block_names(inserts):
    assert len(inserts) == 1549
    names = collections.Counter(record.get("2", "") for record in inserts)
    assert len(names) == 19


def test_the_columns_are_99_by_the_files_own_records(inserts):
    columns = collections.Counter(record.get("2", "") for record in inserts
                                  if "column" in record.get("2", "").lower())
    assert sum(columns.values()) == 99
    assert dict(columns) == {"pb-bt-column_hanging_25": 44,
                             "pb-bt-column_hanging_29": 35,
                             "pb-bt-column_hanging_33": 20}


def test_the_reader_counts_what_the_file_places(drawing_path, inserts):
    """The reading and the file agree on the columns, which is what makes 13 the odd number out."""
    from continuum_mcp.reader.model import build_model

    model = build_model(str(drawing_path))
    by_file = sum(1 for record in inserts if "column" in record.get("2", "").lower())
    assert model["counts"]["columns"] == by_file == 99
