"""The reader's stamp says which files it was taken over, and it is checkable from that list.

A stamp whose coverage is unstated is a number on a screen: two people comparing two of them
cannot see whether the difference is a change or a hole. The payload names the files, and the name
is a claim that can be checked - recomputing the hash from the names and the bytes on disk must
give the stamp back, in the payload's own order.
"""
import hashlib
from pathlib import Path

from continuum_mcp.core_geometry import read_drawing
from continuum_mcp.reader.model import _reader_files

FIXTURE = Path(__file__).parent / "fixtures" / "two_hatch_records.dxf"


def test_the_stamp_names_the_files_it_was_taken_over_and_the_list_recomputes_it():
    reader = read_drawing(str(FIXTURE))["model"]["reader"]
    names = reader["reader_stamp_files"]
    assert names, reader
    assert names == sorted(names), names
    engine = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    for name in names:
        digest.update(name.encode("utf-8"))
        digest.update((engine / name).read_bytes())
    assert digest.hexdigest() == reader["reader_stamp"], (
        f"the stamp is not the hash of the files it names: {names}")


def test_the_list_is_the_import_closure_and_it_reaches_past_the_reader_folder():
    reader = read_drawing(str(FIXTURE))["model"]["reader"]
    names = reader["reader_stamp_files"]
    # Every module the reader loads, named from the package root - not just its own folder. The
    # decoder that produces every primitive the counts divide is one of them.
    assert "continuum_mcp/programs/unified/dxf_reader.py" in names, names
    assert all(name.startswith("continuum_mcp/") for name in names), names
    assert len(names) > len(list(Path(_reader_files.__code__.co_filename).parent.glob("*.py"))), names
