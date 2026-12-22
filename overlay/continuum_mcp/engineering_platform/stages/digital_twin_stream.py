"""Durable, idempotent local telemetry event intake for Digital Twin adapters."""
from __future__ import annotations
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from math import isfinite
from pathlib import Path
from typing import Iterable


class TelemetryConflictError(ValueError):
    """An external event ID was reused with a different payload."""


class TelemetryEventStore:
    """SQLite spool/store with transactional batch writes and at-least-once-safe IDs."""
    def __init__(self, path):
        self.path=str(Path(path))
        Path(self.path).parent.mkdir(parents=True,exist_ok=True)
        with self._connect() as con:
            con.execute("""CREATE TABLE IF NOT EXISTS telemetry_events (
                source_system TEXT NOT NULL,
                external_event_id TEXT NOT NULL,
                asset_id TEXT NOT NULL,
                metric TEXT NOT NULL,
                value REAL NOT NULL,
                unit TEXT NOT NULL,
                timestamp_utc TEXT NOT NULL,
                quality TEXT NOT NULL,
                payload_sha256 TEXT NOT NULL,
                ingested_at_utc TEXT NOT NULL,
                PRIMARY KEY(source_system, external_event_id)
            )""")
            con.execute("CREATE INDEX IF NOT EXISTS idx_telemetry_asset_metric_time ON telemetry_events(asset_id,metric,timestamp_utc)")

    def _connect(self):
        con=sqlite3.connect(self.path,timeout=15.0)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("PRAGMA foreign_keys=ON")
        return con

    @staticmethod
    def _normalise(event):
        required=("source_system","external_event_id","asset_id","metric","value","unit","timestamp","quality")
        if any(event.get(k) in (None,"") for k in required):
            raise ValueError("telemetry event is missing a required identity, value, unit or timestamp field")
        value=float(event["value"])
        if not isfinite(value): raise ValueError("telemetry value must be finite")
        timestamp=event["timestamp"]
        if isinstance(timestamp,str): timestamp=datetime.fromisoformat(timestamp.replace("Z","+00:00"))
        if not isinstance(timestamp,datetime) or timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError("telemetry timestamp must be timezone-aware")
        quality=str(event["quality"])
        if quality not in {"good","uncertain","bad"}:
            raise ValueError("telemetry quality must be good, uncertain or bad")
        payload={"source_system":str(event["source_system"]),"external_event_id":str(event["external_event_id"]),
                 "asset_id":str(event["asset_id"]),"metric":str(event["metric"]),"value":value,
                 "unit":str(event["unit"]),"timestamp_utc":timestamp.astimezone(timezone.utc).isoformat(),
                 "quality":quality}
        digest=hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
        return payload,digest

    def ingest(self, events: Iterable[dict], *, known_assets=None, allowed_metrics=None) -> dict:
        prepared=[self._normalise(e) for e in events]
        known=None if known_assets is None else set(known_assets)
        allowed=None if allowed_metrics is None else set(allowed_metrics)
        for payload,_ in prepared:
            if known is not None and payload["asset_id"] not in known:
                raise ValueError(f"telemetry references unregistered asset {payload['asset_id']!r}")
            if allowed is not None and payload["metric"] not in allowed:
                raise ValueError(f"telemetry metric {payload['metric']!r} is not registered")
        accepted=duplicates=0
        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            for payload,digest in prepared:
                key=(payload["source_system"],payload["external_event_id"])
                prior=con.execute("SELECT payload_sha256 FROM telemetry_events WHERE source_system=? AND external_event_id=?",key).fetchone()
                if prior:
                    if prior[0]!=digest:
                        raise TelemetryConflictError(f"event ID {key!r} was reused with a different payload")
                    duplicates+=1
                    continue
                con.execute("""INSERT INTO telemetry_events
                    (source_system,external_event_id,asset_id,metric,value,unit,timestamp_utc,quality,payload_sha256,ingested_at_utc)
                    VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (payload["source_system"],payload["external_event_id"],payload["asset_id"],payload["metric"],
                     payload["value"],payload["unit"],payload["timestamp_utc"],payload["quality"],digest,
                     datetime.now(timezone.utc).isoformat()))
                accepted+=1
        return {"accepted":accepted,"duplicates":duplicates,"rejected":0,"transactional":True}

    def latest(self, asset_id: str, metric: str):
        with self._connect() as con:
            row=con.execute("""SELECT value,unit,timestamp_utc,quality,source_system,external_event_id
                FROM telemetry_events WHERE asset_id=? AND metric=? ORDER BY timestamp_utc DESC,source_system,external_event_id LIMIT 1""",
                (asset_id,metric)).fetchone()
        if row is None: return None
        return {"asset_id":asset_id,"metric":metric,"value":row[0],"unit":row[1],"timestamp":row[2],
                "quality":row[3],"source_system":row[4],"external_event_id":row[5]}

    def count(self) -> int:
        with self._connect() as con:
            return int(con.execute("SELECT COUNT(*) FROM telemetry_events").fetchone()[0])


class TelemetrySourceConnector:
    """Adapter contract only; vendor protocol clients must implement poll()."""
    connector_id = "abstract"
    def poll(self):
        raise NotImplementedError("concrete MQTT/OPC-UA/BACnet/Modbus connector is not installed")
