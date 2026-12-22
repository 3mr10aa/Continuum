"""Durable time-series store: writes, dedupe, conflicts, queries, aggregation, gaps."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from continuum_mcp.engineering_platform.twin import SampleConflictError, TimeSeriesStore

T0 = datetime(2026, 12, 20, 6, 0, tzinfo=timezone.utc)


def _store(tmp_path, name="twin.db"):
    return TimeSeriesStore(tmp_path / name)


def _series(store, series_id="pump1.pressure", unit="bar", metric="pressure"):
    return store.register_series(series_id, metric=metric, unit=unit, source="test", data_origin="live")


def test_register_and_reopen(tmp_path):
    store = _store(tmp_path)
    info = _series(store)
    assert info.metric == "pressure" and info.unit == "bar"
    again = TimeSeriesStore(tmp_path / "twin.db").series("pump1.pressure")
    assert again is not None and again.series_id == "pump1.pressure"


def test_series_registration_conflict_is_rejected(tmp_path):
    store = _store(tmp_path)
    _series(store)
    with pytest.raises(ValueError, match="already registered"):
        store.register_series("pump1.pressure", metric="pressure", unit="kPa", source="test")


def test_write_dedupes_identical_samples(tmp_path):
    store = _store(tmp_path)
    _series(store)
    batch = [{"series_id": "pump1.pressure", "timestamp": T0 + timedelta(seconds=i), "value": 4.0 + i}
             for i in range(5)]
    first = store.write(batch)
    assert (first.accepted, first.duplicates) == (5, 0)
    second = store.write(batch)
    assert (second.accepted, second.duplicates) == (0, 5)
    assert store.count("pump1.pressure") == 5


def test_changed_duplicate_is_a_conflict(tmp_path):
    store = _store(tmp_path)
    _series(store)
    store.write([{"series_id": "pump1.pressure", "timestamp": T0, "value": 4.0}])
    with pytest.raises(SampleConflictError):
        store.write([{"series_id": "pump1.pressure", "timestamp": T0, "value": 4.5}])
    assert store.latest("pump1.pressure").value == 4.0


def test_conflict_policies_ignore_and_replace(tmp_path):
    store = _store(tmp_path)
    _series(store)
    store.write([{"series_id": "pump1.pressure", "timestamp": T0, "value": 4.0}])
    assert store.write([{"series_id": "pump1.pressure", "timestamp": T0, "value": 4.5}],
                       conflict="ignore").duplicates == 1
    assert store.latest("pump1.pressure").value == 4.0
    assert store.write([{"series_id": "pump1.pressure", "timestamp": T0, "value": 4.5}],
                       conflict="replace").accepted == 1
    assert store.latest("pump1.pressure").value == 4.5


def test_invalid_samples_are_rejected(tmp_path):
    store = _store(tmp_path)
    _series(store)
    with pytest.raises(ValueError, match="timezone-aware"):
        store.write([{"series_id": "pump1.pressure", "timestamp": datetime(2026, 12, 20), "value": 1.0}])
    with pytest.raises(ValueError, match="finite"):
        store.write([{"series_id": "pump1.pressure", "timestamp": T0, "value": float("nan")}])
    with pytest.raises(ValueError, match="quality"):
        store.write([{"series_id": "pump1.pressure", "timestamp": T0, "value": 1.0, "quality": "great"}])
    with pytest.raises(KeyError, match="unknown series"):
        store.write([{"series_id": "nope", "timestamp": T0, "value": 1.0}])


def test_range_query_and_ordering(tmp_path):
    store = _store(tmp_path)
    _series(store)
    store.write([{"series_id": "pump1.pressure", "timestamp": T0 + timedelta(minutes=i), "value": float(i)}
                 for i in range(10)])
    window = store.query("pump1.pressure", start=T0 + timedelta(minutes=2), end=T0 + timedelta(minutes=4))
    assert [sample.value for sample in window] == [2.0, 3.0, 4.0]
    newest = store.query("pump1.pressure", limit=2, descending=True)
    assert [sample.value for sample in newest] == [9.0, 8.0]
    assert store.count() == 10
    first, last, count = store.time_range("pump1.pressure")
    assert first == T0 and last == T0 + timedelta(minutes=9) and count == 10


def test_aggregation_buckets(tmp_path):
    store = _store(tmp_path)
    _series(store)
    store.write([{"series_id": "pump1.pressure", "timestamp": T0 + timedelta(minutes=i), "value": float(i)}
                 for i in range(10)])
    buckets = store.aggregate("pump1.pressure", start=T0, end=T0 + timedelta(minutes=9), bucket_seconds=300)
    assert len(buckets) == 2
    assert buckets[0]["count"] == 5
    assert buckets[0]["avg"] == pytest.approx(2.0)
    assert buckets[0]["first"] == 0.0 and buckets[0]["last"] == 4.0
    assert buckets[1]["min"] == 5.0 and buckets[1]["max"] == 9.0
    assert buckets[0]["quality_counts"]["good"] == 5
    with pytest.raises(ValueError, match="bucket"):
        store.aggregate("pump1.pressure", start=T0, end=T0, bucket_seconds=0)


def test_gap_detection_reports_missing_time(tmp_path):
    store = _store(tmp_path)
    _series(store)
    store.write([{"series_id": "pump1.pressure", "timestamp": T0, "value": 1.0},
                 {"series_id": "pump1.pressure", "timestamp": T0 + timedelta(seconds=10), "value": 1.1},
                 {"series_id": "pump1.pressure", "timestamp": T0 + timedelta(seconds=200), "value": 1.2}])
    gaps = store.gaps("pump1.pressure", start=T0, end=T0 + timedelta(seconds=300), max_gap_seconds=60)
    kinds = {gap["kind"] for gap in gaps}
    assert kinds == {"internal_gap", "trailing_gap"}
    internal = next(gap for gap in gaps if gap["kind"] == "internal_gap")
    assert internal["gap_seconds"] == pytest.approx(190.0)
    empty = store.gaps("pump1.pressure", start=T0 + timedelta(days=1), end=T0 + timedelta(days=2),
                       max_gap_seconds=60)
    assert empty[0]["kind"] == "no_data_in_window"


def test_statistics_and_prune(tmp_path):
    store = _store(tmp_path)
    _series(store)
    store.write([{"series_id": "pump1.pressure", "timestamp": T0 + timedelta(minutes=i), "value": float(i)}
                 for i in range(6)])
    stats = store.statistics("pump1.pressure", start=T0, end=T0 + timedelta(minutes=5))
    assert stats["count"] == 6 and stats["mean"] == pytest.approx(2.5)
    assert stats["stdev"] == pytest.approx(1.7078, abs=1e-3)
    removed = store.prune("pump1.pressure", before=T0 + timedelta(minutes=3))
    assert removed == 3
    assert store.count("pump1.pressure") == 3
