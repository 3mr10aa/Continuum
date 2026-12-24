# SPDX-License-Identifier: GPL-3.0-or-later
"""The ledger's buckets partition the drawing exactly: one primitive, one bucket.

Two numbers came out of one run of the same file and neither could be trusted. On a reader build
that counted VERTEX, POINT, INSERT and MTEXT in the file's type census, the ledger named 60,335
records while the drawing held 57,895 primitives: the difference was exactly the 2,440 records the
ledger also called UNREAD, and the type table said 0 unread at the same moment. A number that
counts one thing twice is not a measurement, it is a second opinion.

So the invariants are asserted here, on a drawing that ships in the repository and on every
corpus drawing the machine has: bodies plus non-bodies are all the primitives, the type table is
all the primitives, and the ledger names each primitive once plus each unread file record once -
never the same record in both columns. A record type the ledger calls unread must also read as
unread in the type table, or not be in the type table at all.
"""
from pathlib import Path

import pytest

from continuum_mcp.reader import build_model

IN_REPO = Path(__file__).resolve().parents[4] / "ci" / "drawings" / "synthetic-plan-187.dxf"


def assert_partitioned(model, where):
    counts = model.get("counts") or {}
    ledger = model.get("ledger") or {}
    total = counts.get("primitives")
    assert isinstance(total, int) and total > 0, f"{where}: no primitive count"
    assert ledger.get("primitives") == total, f"{where}: the ledger counts {ledger.get('primitives')} primitives, the model {total}"
    modelled = counts.get("modelled")
    unmodelled = counts.get("unmodelled")
    assert modelled is not None and unmodelled is not None, f"{where}: no body split"
    assert modelled + unmodelled == total, (
        f"{where}: {modelled} in a body + {unmodelled} in none = {modelled + unmodelled}, "
        f"and the drawing holds {total} primitives")
    types = ledger.get("types") or {}
    in_types = sum(entry["read"] + entry["unread"] for entry in types.values())
    assert in_types == total, f"{where}: the type table adds up to {in_types}, the drawing holds {total}"
    named = ledger.get("named") or {}
    unread_records = sum((ledger.get("unread_types") or {}).values())
    assert sum(named.values()) == total + unread_records, (
        f"{where}: the ledger names {sum(named.values())} records for {total} primitives and "
        f"{unread_records} unread file records - one of them is named twice")
    for name, count in (ledger.get("unread_types") or {}).items():
        entry = types.get(name)
        if entry is not None:
            assert entry["unread"] > 0, (
                f"{where}: {count} {name} records are called unread, and the type table says "
                f"{entry['unread']} unread for {name}")


def test_the_shipped_plan_partitions():
    assert IN_REPO.exists(), f"the synthetic plan is not in the tree: {IN_REPO}"
    assert_partitioned(build_model(IN_REPO), "synthetic-plan-187")


@pytest.mark.needs_drawing("museum")
def test_the_museum_partitions(drawing_path):
    assert_partitioned(build_model(drawing_path), "museum")


@pytest.mark.needs_drawing("hall")
def test_the_hall_partitions(drawing_path):
    assert_partitioned(build_model(drawing_path), "hall")


@pytest.mark.needs_drawing("26-3")
def test_the_house_plan_partitions(drawing_path):
    assert_partitioned(build_model(drawing_path), "26-3")
