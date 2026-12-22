"""Durable SQLite-backed append-only evidence ledger with hash-chain verification.

The chain is tamper-evident, not a digital signature or WORM guarantee. Protect
the database with filesystem permissions, backups, and external signing/storage
for regulated or adversarial environments.
"""
from __future__ import annotations
from datetime import datetime, timezone
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable
import hashlib
import hmac
import json
import os
import sqlite3
import uuid


GENESIS_HASH = "0" * 64


def sha256_file(path: str | Path, *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while chunk := stream.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


class PersistentEvidenceLedger:
    """SQLite evidence store safe for independent concurrent writers.

    UPDATE/DELETE triggers reject accidental mutation. Every append is wrapped
    in BEGIN IMMEDIATE and chained to the prior event hash inside the transaction.
    """
    def __init__(self, database_path: str | Path, *, busy_timeout_ms: int = 30000,
                 signing_key: bytes | None = None, signing_key_id: str | None = None):
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.busy_timeout_ms = int(busy_timeout_ms)
        if signing_key is not None and (not isinstance(signing_key, bytes) or len(signing_key) < 32):
            raise ValueError("signing_key must be at least 32 bytes")
        if (signing_key is None) != (signing_key_id is None):
            raise ValueError("signing_key and signing_key_id must be provided together")
        if signing_key_id is not None and not signing_key_id.strip():
            raise ValueError("signing_key_id cannot be blank")
        self.signing_key = signing_key
        self.signing_key_id = signing_key_id
        if self.busy_timeout_ms <= 0:
            raise ValueError("busy_timeout_ms must be positive")
        self._initialize()

    def _connect(self):
        conn = sqlite3.connect(str(self.path), timeout=self.busy_timeout_ms / 1000, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
        return conn

    @contextmanager
    def _connection(self):
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    def _initialize(self):
        with self._connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("""CREATE TABLE IF NOT EXISTS evidence_events (
                sequence INTEGER PRIMARY KEY,
                event_id TEXT NOT NULL UNIQUE,
                event_type TEXT NOT NULL,
                subject_id TEXT NOT NULL,
                created_at_utc TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                source_digest TEXT,
                previous_hash TEXT NOT NULL,
                event_hash TEXT NOT NULL UNIQUE,
                signature TEXT,
                signing_key_id TEXT
            )""")
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(evidence_events)")}
            if "signature" not in columns:
                conn.execute("ALTER TABLE evidence_events ADD COLUMN signature TEXT")
            if "signing_key_id" not in columns:
                conn.execute("ALTER TABLE evidence_events ADD COLUMN signing_key_id TEXT")
            conn.execute("PRAGMA user_version=1")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_evidence_subject ON evidence_events(subject_id, sequence)")
            conn.execute("""CREATE TRIGGER IF NOT EXISTS evidence_no_update
                BEFORE UPDATE ON evidence_events BEGIN SELECT RAISE(ABORT, 'evidence ledger is append-only'); END""")
            conn.execute("""CREATE TRIGGER IF NOT EXISTS evidence_no_delete
                BEFORE DELETE ON evidence_events BEGIN SELECT RAISE(ABORT, 'evidence ledger is append-only'); END""")
        if os.name == "posix":
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass

    @staticmethod
    def _normalize_timestamp(value: str) -> str:
        if not isinstance(value, str):
            raise ValueError("created_at_utc must be an ISO timestamp string")
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("created_at_utc must include a timezone offset")
        return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")

    @staticmethod
    def _event_hash(body: dict[str, Any]) -> str:
        return hashlib.sha256(_canonical_json(body).encode("utf-8")).hexdigest()

    def _sign_hash(self, event_hash: str) -> str | None:
        if self.signing_key is None:
            return None
        message = f"{self.signing_key_id}:{event_hash}".encode("utf-8")
        return hmac.new(self.signing_key, message, hashlib.sha256).hexdigest()

    def append(self, event_type: str, subject_id: str, payload: dict[str, Any], *,
               source_digest: str | None = None, event_id: str | None = None,
               created_at_utc: str | None = None) -> dict[str, Any]:
        if not isinstance(event_type, str) or not event_type.strip() or not isinstance(subject_id, str) or not subject_id.strip():
            raise ValueError("event_type and subject_id are required")
        if not isinstance(payload, dict):
            raise TypeError("payload must be a JSON object")
        payload_json = _canonical_json(payload)  # validate serializability before transaction
        if source_digest is not None and (not isinstance(source_digest, str) or len(source_digest) != 64 or any(c not in "0123456789abcdef" for c in source_digest.lower())):
            raise ValueError("source_digest must be a SHA-256 hex digest")
        event_id = event_id or str(uuid.uuid4())
        created_at_utc = created_at_utc or datetime.now(timezone.utc).isoformat(timespec="microseconds")
        # Require an offset-aware ISO timestamp to avoid local-time ambiguity.
        created_at_utc = self._normalize_timestamp(created_at_utc)
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT sequence, event_hash FROM evidence_events ORDER BY sequence DESC LIMIT 1").fetchone()
            sequence = 0 if row is None else int(row["sequence"]) + 1
            previous_hash = GENESIS_HASH if row is None else str(row["event_hash"])
            body = {"sequence": sequence, "event_id": event_id, "event_type": event_type,
                    "subject_id": subject_id, "created_at_utc": created_at_utc,
                    "payload_json": payload_json, "source_digest": source_digest,
                    "previous_hash": previous_hash}
            event_hash = self._event_hash(body)
            signature = self._sign_hash(event_hash)
            conn.execute("""INSERT INTO evidence_events
                (sequence,event_id,event_type,subject_id,created_at_utc,payload_json,source_digest,previous_hash,event_hash,signature,signing_key_id)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (sequence,event_id,event_type,subject_id,created_at_utc,payload_json,source_digest,previous_hash,event_hash,
                 signature,self.signing_key_id if signature else None))
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
        return {**body, "payload": json.loads(payload_json), "event_hash": event_hash,
                "signature": signature, "signing_key_id": self.signing_key_id if signature else None}

    def append_batch(self, events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        """Append a batch atomically; rollback the whole batch on any invalid event."""
        pending = list(events)
        if not pending:
            return []
        # Reuse append semantics but keep a single write transaction.
        conn = self._connect()
        appended = []
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT sequence,event_hash FROM evidence_events ORDER BY sequence DESC LIMIT 1").fetchone()
            sequence = 0 if row is None else int(row["sequence"]) + 1
            previous_hash = GENESIS_HASH if row is None else str(row["event_hash"])
            for item in pending:
                event_type, subject_id, payload = item.get("event_type"), item.get("subject_id"), item.get("payload")
                if not isinstance(event_type, str) or not event_type.strip() or not isinstance(subject_id, str) or not subject_id.strip():
                    raise ValueError("event_type and subject_id are required")
                if not isinstance(payload, dict):
                    raise TypeError("payload must be a JSON object")
                payload_json = _canonical_json(payload)
                source_digest = item.get("source_digest")
                if source_digest is not None and (not isinstance(source_digest, str) or len(source_digest) != 64 or any(c not in "0123456789abcdef" for c in source_digest.lower())):
                    raise ValueError("source_digest must be a SHA-256 hex digest")
                event_id = item.get("event_id") or str(uuid.uuid4())
                created_at = item.get("created_at_utc") or datetime.now(timezone.utc).isoformat(timespec="microseconds")
                created_at = self._normalize_timestamp(created_at)
                body = {"sequence": sequence, "event_id": event_id, "event_type": event_type,
                        "subject_id": subject_id, "created_at_utc": created_at, "payload_json": payload_json,
                        "source_digest": source_digest, "previous_hash": previous_hash}
                event_hash = self._event_hash(body)
                signature = self._sign_hash(event_hash)
                conn.execute("""INSERT INTO evidence_events
                    (sequence,event_id,event_type,subject_id,created_at_utc,payload_json,source_digest,previous_hash,event_hash,signature,signing_key_id)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (sequence,event_id,event_type,subject_id,created_at,payload_json,source_digest,previous_hash,event_hash,
                     signature,self.signing_key_id if signature else None))
                appended.append({**body,"payload":json.loads(payload_json),"event_hash":event_hash,
                                 "signature":signature,"signing_key_id":self.signing_key_id if signature else None})
                sequence += 1
                previous_hash = event_hash
            conn.execute("COMMIT")
            return appended
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def verify(self) -> dict[str, Any]:
        with self._connection() as conn:
            rows = conn.execute("SELECT * FROM evidence_events ORDER BY sequence").fetchall()
        previous = GENESIS_HASH
        for expected_sequence, row in enumerate(rows):
            body = {"sequence": int(row["sequence"]), "event_id": row["event_id"],
                    "event_type": row["event_type"], "subject_id": row["subject_id"],
                    "created_at_utc": row["created_at_utc"], "payload_json": row["payload_json"],
                    "source_digest": row["source_digest"], "previous_hash": row["previous_hash"]}
            actual = self._event_hash(body)
            if body["sequence"] != expected_sequence or body["previous_hash"] != previous or row["event_hash"] != actual:
                return {"valid": False, "failed_sequence": expected_sequence, "events": len(rows),
                        "reason": "sequence, previous hash, or event hash mismatch"}
            signature = row["signature"]
            key_id = row["signing_key_id"]
            if self.signing_key is not None:
                if not signature or key_id != self.signing_key_id:
                    return {"valid": False, "failed_sequence": expected_sequence, "events": len(rows),
                            "reason": "missing signature or signing key id mismatch"}
                expected_signature = self._sign_hash(actual)
                if not hmac.compare_digest(signature, expected_signature):
                    return {"valid": False, "failed_sequence": expected_sequence, "events": len(rows),
                            "reason": "HMAC signature mismatch"}
            previous = actual
        signed = any(row["signature"] for row in rows)
        signature_status = "verified" if self.signing_key is not None and signed else ("not_checked" if signed else "unsigned")
        return {"valid": True, "events": len(rows), "head": previous, "database": str(self.path),
                "signature_status": signature_status,
                "signature_algorithm": "HMAC-SHA256" if signed else None,
                "tamper_model": "hash-chain detection with optional shared-key HMAC; not public-key signature or WORM storage"}

    def events(self, *, subject_id: str | None = None) -> list[dict[str, Any]]:
        with self._connection() as conn:
            if subject_id is None:
                rows = conn.execute("SELECT * FROM evidence_events ORDER BY sequence").fetchall()
            else:
                rows = conn.execute("SELECT * FROM evidence_events WHERE subject_id=? ORDER BY sequence", (subject_id,)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["payload"] = json.loads(item.pop("payload_json"))
            result.append(item)
        return result

    def backup_to(self, destination: str | Path) -> dict[str, Any]:
        """Create a transactionally consistent SQLite backup, including committed WAL data."""
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.resolve() == self.path.resolve():
            raise ValueError("backup destination must differ from source database")
        source = self._connect()
        target = sqlite3.connect(str(destination))
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
        backup_ledger = PersistentEvidenceLedger(destination, busy_timeout_ms=self.busy_timeout_ms,
                                                   signing_key=self.signing_key, signing_key_id=self.signing_key_id)
        verification = backup_ledger.verify()
        return {"path": str(destination), "bytes": destination.stat().st_size,
                "sha256": sha256_file(destination), "verification": verification,
                "passed": verification["valid"]}

    def export_json(self, output_path: str | Path) -> dict[str, Any]:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"format": "continuum-evidence-chain-v1", "verification": self.verify(), "events": self.events()}
        temp = output_path.with_suffix(output_path.suffix + ".tmp")
        temp.write_text(_canonical_json(payload) + "\n", encoding="utf-8")
        temp.replace(output_path)
        return {"path": str(output_path), "bytes": output_path.stat().st_size,
                "events": len(payload["events"]), "chain_valid": payload["verification"]["valid"]}
