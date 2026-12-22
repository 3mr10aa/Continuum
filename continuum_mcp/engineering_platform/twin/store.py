"""Durable time-series store for the Continuum Digital Twin.

Samples live in SQLite (WAL, indexed by series and time) with a primary key on
(series_id, timestamp) so replayed connector batches cannot duplicate a sample.
A timestamp that arrives twice with a different value is a conflict, not a
silent overwrite.

Queries cover a time range, the latest sample, windowed aggregation and gap
detection. Nothing is interpolated: a missing sample stays missing and is
reported as a gap.
"""
from __future__ import annotations

import json
import math
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

__all__ = [
    "Sample",
    "SeriesInfo",
    "WriteReport",
    "SampleConflictError",
    "TimeSeriesStore",
    "AGGREGATE_FUNCTIONS",
    "QUALITY_FLAGS",
]

QUALITY_FLAGS = ("good", "uncertain", "bad")
AGGREGATE_FUNCTIONS = ("count", "avg", "min", "max", "first", "last", "sum")


class SampleConflictError(ValueError):
    """A timestamp arrived twice with a different value."""


@dataclass(frozen=True)
class Sample:
    series_id: str
    timestamp: datetime
    value: float
    quality: str = "good"
    received_at: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"series_id": self.series_id, "timestamp": self.timestamp.astimezone(timezone.utc).isoformat(),
                "value": self.value, "quality": self.quality}


@dataclass(frozen=True)
class SeriesInfo:
    series_id: str
    metric: str
    unit: str
    source: str
    data_origin: str
    element_id: str | None = None
    created_at: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"series_id": self.series_id, "metric": self.metric, "unit": self.unit, "source": self.source,
                "data_origin": self.data_origin, "element_id": self.element_id,
                "created_at": self.created_at, "metadata": dict(self.metadata)}


@dataclass(frozen=True)
class WriteReport:
    accepted: int
    duplicates: int
    rejected: int
    conflicts: tuple[dict[str, Any], ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {"accepted": self.accepted, "duplicates": self.duplicates, "rejected": self.rejected,
                "conflicts": [dict(c) for c in self.conflicts]}


def _to_ms(value: datetime) -> int:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return int(round(value.timestamp() * 1000))


def _from_ms(value: int) -> datetime:
    return datetime.fromtimestamp(value / 1000.0, tz=timezone.utc)


class TimeSeriesStore:
    """SQLite-backed time-series store with explicit series registration."""

    schema_version = 1

    def __init__(self, path: str | Path):
        self.path = str(Path(path))
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS series (
                    series_id TEXT PRIMARY KEY,
                    metric TEXT NOT NULL,
                    unit TEXT NOT NULL,
                    source TEXT NOT NULL,
                    data_origin TEXT NOT NULL,
                    element_id TEXT,
                    created_at TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS samples (
                    series_id TEXT NOT NULL REFERENCES series(series_id),
                    ts_ms INTEGER NOT NULL,
                    value REAL NOT NULL,
                    quality TEXT NOT NULL,
                    received_ms INTEGER NOT NULL,
                    PRIMARY KEY (series_id, ts_ms)
                ) WITHOUT ROWID;
                CREATE INDEX IF NOT EXISTS idx_samples_series_time ON samples(series_id, ts_ms);
                CREATE TABLE IF NOT EXISTS alert_state (
                    rule_id TEXT PRIMARY KEY,
                    state TEXT NOT NULL,
                    since TEXT NOT NULL,
                    pending_since TEXT,
                    last_value REAL,
                    last_ts TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS alert_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    rule_id TEXT NOT NULL,
                    series_id TEXT NOT NULL,
                    state TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    message TEXT NOT NULL,
                    value REAL,
                    threshold REAL,
                    ts TEXT NOT NULL,
                    evidence_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                """)
            connection.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
                               (str(self.schema_version),))

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=20.0, isolation_level=None)
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=20000")
        return connection

    # -- series registry -------------------------------------------------
    def register_series(self, series_id: str, *, metric: str, unit: str, source: str,
                        data_origin: str = "live", element_id: str | None = None,
                        metadata: Mapping[str, Any] | None = None) -> SeriesInfo:
        if not series_id.strip() or not metric.strip() or not unit.strip() or not source.strip():
            raise ValueError("a series needs an id, metric, unit and source")
        if data_origin not in {"live", "simulator", "file"}:
            raise ValueError("data_origin must be live, simulator or file")
        created = datetime.now(timezone.utc).isoformat()
        with self._connect() as connection:
            existing = connection.execute("SELECT series_id, metric, unit, source, data_origin, element_id, "
                                          "created_at, metadata_json FROM series WHERE series_id=?",
                                          (series_id,)).fetchone()
            if existing:
                if existing[1] != metric or existing[2] != unit:
                    raise ValueError(f"series {series_id} is already registered as {existing[1]!r} in {existing[2]!r}")
                if element_id is not None and existing[5] not in (None, element_id):
                    raise ValueError(f"series {series_id} is already bound to {existing[5]!r}")
                if element_id is not None and existing[5] is None:
                    connection.execute("UPDATE series SET element_id=? WHERE series_id=?", (element_id, series_id))
                    existing = existing[:5] + (element_id,) + existing[6:]
                return SeriesInfo(existing[0], existing[1], existing[2], existing[3], existing[4], existing[5],
                                  existing[6], json.loads(existing[7] or "{}"))
            connection.execute("INSERT INTO series(series_id, metric, unit, source, data_origin, element_id, "
                               "created_at, metadata_json) VALUES (?,?,?,?,?,?,?,?)",
                               (series_id, metric, unit, source, data_origin, element_id, created,
                                json.dumps(dict(metadata or {}), sort_keys=True)))
        return SeriesInfo(series_id, metric, unit, source, data_origin, element_id, created, dict(metadata or {}))

    def series(self, series_id: str) -> SeriesInfo | None:
        with self._connect() as connection:
            row = connection.execute("SELECT series_id, metric, unit, source, data_origin, element_id, "
                                     "created_at, metadata_json FROM series WHERE series_id=?",
                                     (series_id,)).fetchone()
        if row is None:
            return None
        return SeriesInfo(row[0], row[1], row[2], row[3], row[4], row[5], row[6], json.loads(row[7] or "{}"))

    def list_series(self) -> list[SeriesInfo]:
        with self._connect() as connection:
            rows = connection.execute("SELECT series_id, metric, unit, source, data_origin, element_id, "
                                      "created_at, metadata_json FROM series ORDER BY series_id").fetchall()
        return [SeriesInfo(r[0], r[1], r[2], r[3], r[4], r[5], r[6], json.loads(r[7] or "{}")) for r in rows]

    def bind_element(self, series_id: str, element_id: str) -> None:
        if not element_id.strip():
            raise ValueError("element id is required")
        with self._connect() as connection:
            row = connection.execute("SELECT element_id FROM series WHERE series_id=?", (series_id,)).fetchone()
            if row is None:
                raise KeyError(f"unknown series: {series_id}")
            if row[0] not in (None, element_id):
                raise ValueError(f"series {series_id} is already bound to {row[0]!r}")
            connection.execute("UPDATE series SET element_id=? WHERE series_id=?", (element_id, series_id))

    # -- writes ----------------------------------------------------------
    def write(self, samples: Iterable[Any], *, conflict: str = "reject") -> WriteReport:
        """Write samples in one transaction.

        ``conflict`` is ``reject`` (default; raise on a changed duplicate),
        ``ignore`` (keep the stored value) or ``replace`` (overwrite).
        """
        if conflict not in {"reject", "ignore", "replace"}:
            raise ValueError("conflict policy must be reject, ignore or replace")
        prepared: list[tuple[str, int, float, str, int]] = []
        rejected = 0
        known = {info.series_id for info in self.list_series()}
        for raw in samples:
            sample = self._normalise(raw, known)
            if sample is None:
                rejected += 1
                continue
            prepared.append((sample.series_id, _to_ms(sample.timestamp), sample.value, sample.quality,
                             _to_ms(datetime.now(timezone.utc))))
        accepted = duplicates = 0
        conflicts: list[dict[str, Any]] = []
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                for series_id, ts_ms, value, quality, received_ms in prepared:
                    row = connection.execute("SELECT value, quality FROM samples WHERE series_id=? AND ts_ms=?",
                                             (series_id, ts_ms)).fetchone()
                    if row is not None:
                        if math.isclose(row[0], value, rel_tol=0.0, abs_tol=1e-12) and row[1] == quality:
                            duplicates += 1
                            continue
                        if conflict == "ignore":
                            duplicates += 1
                            continue
                        if conflict == "replace":
                            connection.execute("UPDATE samples SET value=?, quality=?, received_ms=? "
                                               "WHERE series_id=? AND ts_ms=?",
                                               (value, quality, received_ms, series_id, ts_ms))
                            accepted += 1
                            continue
                        conflicts.append({"series_id": series_id, "timestamp": _from_ms(ts_ms).isoformat(),
                                          "stored": row[0], "incoming": value})
                        continue
                    connection.execute("INSERT INTO samples(series_id, ts_ms, value, quality, received_ms) "
                                       "VALUES (?,?,?,?,?)", (series_id, ts_ms, value, quality, received_ms))
                    accepted += 1
                if conflicts:
                    raise SampleConflictError(
                        f"{len(conflicts)} sample(s) arrived twice with a different value")
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return WriteReport(accepted=accepted, duplicates=duplicates, rejected=rejected, conflicts=tuple(conflicts))

    def _normalise(self, raw: Any, known_series: set[str] | None = None) -> Sample | None:
        if isinstance(raw, Sample):
            series_id, timestamp, value, quality = raw.series_id, raw.timestamp, raw.value, raw.quality
        elif isinstance(raw, Mapping):
            series_id = str(raw.get("series_id", ""))
            timestamp = raw.get("timestamp")
            value = raw.get("value")
            quality = str(raw.get("quality", "good"))
        else:
            raise TypeError(f"unsupported sample type: {type(raw).__name__}")
        if isinstance(timestamp, str):
            timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if not isinstance(timestamp, datetime) or timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError("sample timestamp must be a timezone-aware datetime or ISO string")
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"sample value for {series_id} is not a number: {value!r}") from None
        if not math.isfinite(numeric):
            raise ValueError("sample value must be finite")
        if quality not in QUALITY_FLAGS:
            raise ValueError(f"sample quality must be one of {QUALITY_FLAGS}")
        if known_series is None:
            known_series = {info.series_id for info in self.list_series()}
        if series_id not in known_series:
            raise KeyError(f"unknown series: {series_id}")
        return Sample(series_id, timestamp.astimezone(timezone.utc), numeric, quality)

    # -- reads -----------------------------------------------------------
    def query(self, series_id: str, *, start: datetime | None = None, end: datetime | None = None,
              limit: int | None = None, descending: bool = False) -> list[Sample]:
        clauses = ["series_id=?"]
        parameters: list[Any] = [series_id]
        if start is not None:
            clauses.append("ts_ms>=?")
            parameters.append(_to_ms(start))
        if end is not None:
            clauses.append("ts_ms<=?")
            parameters.append(_to_ms(end))
        order = "DESC" if descending else "ASC"
        sql = f"SELECT series_id, ts_ms, value, quality, received_ms FROM samples WHERE {' AND '.join(clauses)} ORDER BY ts_ms {order}"
        if limit is not None:
            if limit <= 0:
                raise ValueError("limit must be positive")
            sql += " LIMIT ?"
            parameters.append(int(limit))
        with self._connect() as connection:
            rows = connection.execute(sql, parameters).fetchall()
        return [Sample(r[0], _from_ms(r[1]), r[2], r[3], _from_ms(r[4])) for r in rows]

    def latest(self, series_id: str, *, before: datetime | None = None) -> Sample | None:
        samples = self.query(series_id, end=before, limit=1, descending=True)
        return samples[0] if samples else None

    def count(self, series_id: str | None = None) -> int:
        with self._connect() as connection:
            if series_id is None:
                return int(connection.execute("SELECT COUNT(*) FROM samples").fetchone()[0])
            return int(connection.execute("SELECT COUNT(*) FROM samples WHERE series_id=?", (series_id,)).fetchone()[0])

    def time_range(self, series_id: str) -> tuple[datetime, datetime, int] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT MIN(ts_ms), MAX(ts_ms), COUNT(*) FROM samples WHERE series_id=?",
                                     (series_id,)).fetchone()
        if row is None or row[2] == 0:
            return None
        return _from_ms(row[0]), _from_ms(row[1]), int(row[2])

    def aggregate(self, series_id: str, *, start: datetime, end: datetime, bucket_seconds: int,
                  functions: Sequence[str] = AGGREGATE_FUNCTIONS) -> list[dict[str, Any]]:
        if bucket_seconds <= 0:
            raise ValueError("bucket seconds must be positive")
        unknown = set(functions) - set(AGGREGATE_FUNCTIONS)
        if unknown:
            raise ValueError(f"unsupported aggregate functions: {sorted(unknown)}")
        samples = self.query(series_id, start=start, end=end)
        bucket_ms = bucket_seconds * 1000
        grouped: dict[int, list[Sample]] = {}
        for sample in samples:
            key = (_to_ms(sample.timestamp) // bucket_ms) * bucket_ms
            grouped.setdefault(key, []).append(sample)
        buckets: list[dict[str, Any]] = []
        for key in sorted(grouped):
            group = grouped[key]
            values = [sample.value for sample in group]
            computed = {"count": len(values), "avg": sum(values) / len(values), "min": min(values),
                        "max": max(values), "sum": sum(values), "first": values[0], "last": values[-1]}
            bucket_start = _from_ms(key)
            bucket = {"bucket_start": bucket_start.isoformat(),
                      "bucket_end": (bucket_start + timedelta(seconds=bucket_seconds)).isoformat(),
                      "quality_counts": {flag: sum(1 for s in group if s.quality == flag) for flag in QUALITY_FLAGS}}
            for function in functions:
                bucket[function] = computed[function]
            buckets.append(bucket)
        return buckets

    def gaps(self, series_id: str, *, start: datetime, end: datetime,
             max_gap_seconds: float) -> list[dict[str, Any]]:
        if max_gap_seconds <= 0:
            raise ValueError("max gap seconds must be positive")
        samples = self.query(series_id, start=start, end=end)
        gaps: list[dict[str, Any]] = []
        if not samples:
            return [{"from": start.isoformat(), "to": end.isoformat(),
                     "gap_seconds": (end - start).total_seconds(), "kind": "no_data_in_window"}]
        if (samples[0].timestamp - start).total_seconds() > max_gap_seconds:
            gaps.append({"from": start.isoformat(), "to": samples[0].timestamp.isoformat(),
                         "gap_seconds": (samples[0].timestamp - start).total_seconds(), "kind": "leading_gap"})
        for previous, current in zip(samples, samples[1:]):
            delta = (current.timestamp - previous.timestamp).total_seconds()
            if delta > max_gap_seconds:
                gaps.append({"from": previous.timestamp.isoformat(), "to": current.timestamp.isoformat(),
                             "gap_seconds": delta, "kind": "internal_gap"})
        if (end - samples[-1].timestamp).total_seconds() > max_gap_seconds:
            gaps.append({"from": samples[-1].timestamp.isoformat(), "to": end.isoformat(),
                         "gap_seconds": (end - samples[-1].timestamp).total_seconds(), "kind": "trailing_gap"})
        return gaps

    def statistics(self, series_id: str, *, start: datetime, end: datetime) -> dict[str, Any]:
        samples = self.query(series_id, start=start, end=end)
        if not samples:
            return {"series_id": series_id, "count": 0, "status": "NO_DATA"}
        values = [sample.value for sample in samples]
        mean = sum(values) / len(values)
        variance = sum((value - mean) ** 2 for value in values) / len(values)
        return {"series_id": series_id, "count": len(values), "status": "OK",
                "first": values[0], "last": values[-1], "min": min(values), "max": max(values),
                "mean": mean, "stdev": math.sqrt(variance),
                "first_timestamp": samples[0].timestamp.isoformat(),
                "last_timestamp": samples[-1].timestamp.isoformat()}

    def prune(self, series_id: str, *, before: datetime) -> int:
        with self._connect() as connection:
            cursor = connection.execute("DELETE FROM samples WHERE series_id=? AND ts_ms<?",
                                        (series_id, _to_ms(before)))
            return int(cursor.rowcount or 0)

    def delete_series(self, series_id: str) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM samples WHERE series_id=?", (series_id,))
            connection.execute("DELETE FROM series WHERE series_id=?", (series_id,))

    # -- alert persistence ----------------------------------------------
    def record_alert_state(self, rule_id: str, *, state: str, since: str, pending_since: str | None,
                           last_value: float | None, last_ts: str | None) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO alert_state(rule_id, state, since, pending_since, last_value, last_ts, updated_at) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(rule_id) DO UPDATE SET state=excluded.state, "
                "since=excluded.since, pending_since=excluded.pending_since, last_value=excluded.last_value, "
                "last_ts=excluded.last_ts, updated_at=excluded.updated_at",
                (rule_id, state, since, pending_since, last_value, last_ts,
                 datetime.now(timezone.utc).isoformat()))

    def alert_state(self, rule_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT rule_id, state, since, pending_since, last_value, last_ts, updated_at "
                                     "FROM alert_state WHERE rule_id=?", (rule_id,)).fetchone()
        if row is None:
            return None
        return {"rule_id": row[0], "state": row[1], "since": row[2], "pending_since": row[3],
                "last_value": row[4], "last_ts": row[5], "updated_at": row[6]}

    def record_alert_event(self, *, rule_id: str, series_id: str, state: str, severity: str, message: str,
                           value: float | None, threshold: float | None, ts: str,
                           evidence: Mapping[str, Any]) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO alert_events(rule_id, series_id, state, severity, message, value, threshold, ts, "
                "evidence_json) VALUES (?,?,?,?,?,?,?,?,?)",
                (rule_id, series_id, state, severity, message, value, threshold, ts,
                 json.dumps(dict(evidence), sort_keys=True, default=str)))
            return int(cursor.lastrowid)

    def alert_events(self, *, rule_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        sql = "SELECT id, rule_id, series_id, state, severity, message, value, threshold, ts, evidence_json FROM alert_events"
        parameters: list[Any] = []
        if rule_id:
            sql += " WHERE rule_id=?"
            parameters.append(rule_id)
        sql += " ORDER BY id DESC LIMIT ?"
        parameters.append(int(limit))
        with self._connect() as connection:
            rows = connection.execute(sql, parameters).fetchall()
        return [{"id": r[0], "rule_id": r[1], "series_id": r[2], "state": r[3], "severity": r[4],
                 "message": r[5], "value": r[6], "threshold": r[7], "ts": r[8],
                 "evidence": json.loads(r[9] or "{}")} for r in rows]
