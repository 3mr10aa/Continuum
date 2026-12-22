"""Transactional SQLite project snapshot and append-only event store.

The store provides atomic project revision changes, optimistic concurrency, and a SHA-256
hash chain. It is not a replacement for source-file archival; snapshots should retain source
artifact hashes and immutable source references.
"""
from __future__ import annotations
import json, sqlite3
from pathlib import Path
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any
from .contracts import canonical_digest, _canonical_value

SCHEMA_VERSION=1
GENESIS="0"*64

class RevisionConflict(RuntimeError): pass

class ProjectStore:
    def __init__(self,path: str|Path):
        self.path=str(path)
        self._initialize()

    def _connect(self):
        con=sqlite3.connect(self.path,timeout=30,isolation_level=None)
        con.row_factory=sqlite3.Row
        con.execute('PRAGMA foreign_keys=ON')
        con.execute('PRAGMA journal_mode=WAL')
        con.execute('PRAGMA synchronous=FULL')
        return con

    @contextmanager
    def _session(self):
        con=self._connect()
        try: yield con
        finally: con.close()

    def _initialize(self):
        with self._session() as con:
            con.executescript('''
            CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS projects (
                project_id TEXT PRIMARY KEY, name TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
                snapshot_json TEXT NOT NULL, snapshot_digest TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS project_events (
                project_id TEXT NOT NULL, sequence INTEGER NOT NULL, event_id TEXT NOT NULL,
                event_type TEXT NOT NULL, actor_id TEXT NOT NULL, reason TEXT NOT NULL,
                subject_ids_json TEXT NOT NULL, before_json TEXT, after_json TEXT,
                evidence_refs_json TEXT NOT NULL, previous_hash TEXT NOT NULL,
                event_hash TEXT NOT NULL, created_at TEXT NOT NULL,
                PRIMARY KEY(project_id,sequence), UNIQUE(project_id,event_id),
                FOREIGN KEY(project_id) REFERENCES projects(project_id)
            );
            CREATE TRIGGER IF NOT EXISTS project_events_no_update
            BEFORE UPDATE ON project_events BEGIN SELECT RAISE(ABORT,'project events are append-only'); END;
            CREATE TRIGGER IF NOT EXISTS project_events_no_delete
            BEFORE DELETE ON project_events BEGIN SELECT RAISE(ABORT,'project events are append-only'); END;
            ''')
            row=con.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
            if row and int(row['value'])>SCHEMA_VERSION: raise RuntimeError('project database schema is newer than this engine')
            con.execute("INSERT OR REPLACE INTO schema_meta(key,value) VALUES('schema_version',?)",(str(SCHEMA_VERSION),))

    @staticmethod
    def _json(value):
        return json.dumps(_canonical_value(value),sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)

    def create_project(self,project_id: str,name: str,snapshot: Any):
        if not project_id or not name: raise ValueError('project id and name are required')
        now=datetime.now(timezone.utc).isoformat(); payload=self._json(snapshot)
        with self._session() as con:
            con.execute('BEGIN IMMEDIATE')
            try:
                con.execute('INSERT INTO projects(project_id,name,revision,snapshot_json,snapshot_digest,created_at,updated_at) VALUES(?,?,0,?,?,?,?)',
                            (project_id,name,payload,canonical_digest(snapshot),now,now))
                con.commit()
            except Exception:
                con.rollback(); raise

    def commit(self,project_id: str,expected_revision: int,event_id: str,event_type: str,
               actor_id: str,reason: str,subject_ids, snapshot: Any,
               before: Any=None, after: Any=None,evidence_refs=()) -> int:
        if not all((event_id,event_type,actor_id,reason)) or not subject_ids:
            raise ValueError('event id/type, actor, reason and subject IDs are required')
        if event_type in {'auto_approve','silent_snap','silent_heal','silent_unit_conversion'}:
            raise ValueError('implicit engineering decisions are prohibited')
        now=datetime.now(timezone.utc).isoformat(); snap_json=self._json(snapshot)
        before_json=None if before is None else self._json(before)
        after_json=None if after is None else self._json(after)
        subjects_json=self._json(tuple(subject_ids)); refs_json=self._json(tuple(evidence_refs))
        with self._session() as con:
            con.execute('BEGIN IMMEDIATE')
            try:
                project=con.execute('SELECT revision FROM projects WHERE project_id=?',(project_id,)).fetchone()
                if project is None: raise KeyError(project_id)
                if project['revision']!=expected_revision:
                    raise RevisionConflict(f'expected revision {expected_revision}, current is {project["revision"]}')
                seq=expected_revision+1
                prevrow=con.execute('SELECT event_hash FROM project_events WHERE project_id=? ORDER BY sequence DESC LIMIT 1',(project_id,)).fetchone()
                prev=prevrow['event_hash'] if prevrow else GENESIS
                payload={'project_id':project_id,'sequence':seq,'event_id':event_id,'event_type':event_type,
                         'actor_id':actor_id,'reason':reason,'subject_ids':tuple(subject_ids),
                         'before':before,'after':after,'evidence_refs':tuple(evidence_refs),
                         'previous_hash':prev,'created_at':now}
                digest=canonical_digest(payload)
                con.execute('INSERT INTO project_events(project_id,sequence,event_id,event_type,actor_id,reason,subject_ids_json,before_json,after_json,evidence_refs_json,previous_hash,event_hash,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (project_id,seq,event_id,event_type,actor_id,reason,subjects_json,before_json,after_json,refs_json,prev,digest,now))
                cur=con.execute('UPDATE projects SET revision=?,snapshot_json=?,snapshot_digest=?,updated_at=? WHERE project_id=? AND revision=?',
                                (seq,snap_json,canonical_digest(snapshot),now,project_id,expected_revision))
                if cur.rowcount!=1: raise RevisionConflict('project revision changed during commit')
                con.commit(); return seq
            except Exception:
                con.rollback(); raise

    def load_snapshot(self,project_id: str) -> dict:
        with self._session() as con:
            row=con.execute('SELECT * FROM projects WHERE project_id=?',(project_id,)).fetchone()
        if row is None: raise KeyError(project_id)
        snapshot=json.loads(row['snapshot_json'])
        if canonical_digest(snapshot)!=row['snapshot_digest']:
            raise ValueError('project snapshot digest mismatch')
        return {'project_id':project_id,'name':row['name'],'revision':row['revision'],
                'snapshot':snapshot,'snapshot_digest':row['snapshot_digest']}

    def verify_chain(self,project_id: str) -> bool:
        previous=GENESIS; expected=1
        with self._session() as con:
            rows=con.execute('SELECT * FROM project_events WHERE project_id=? ORDER BY sequence',(project_id,)).fetchall()
        for row in rows:
            if row['sequence']!=expected or row['previous_hash']!=previous: return False
            payload={'project_id':project_id,'sequence':row['sequence'],'event_id':row['event_id'],
                     'event_type':row['event_type'],'actor_id':row['actor_id'],'reason':row['reason'],
                     'subject_ids':tuple(json.loads(row['subject_ids_json'])),
                     'before':None if row['before_json'] is None else json.loads(row['before_json']),
                     'after':None if row['after_json'] is None else json.loads(row['after_json']),
                     'evidence_refs':tuple(json.loads(row['evidence_refs_json'])),
                     'previous_hash':previous,'created_at':row['created_at']}
            if canonical_digest(payload)!=row['event_hash']: return False
            previous=row['event_hash']; expected+=1
        snap=self.load_snapshot(project_id)
        return snap['revision']==expected-1

    def events(self,project_id: str) -> list[dict]:
        with self._session() as con:
            rows=con.execute('SELECT * FROM project_events WHERE project_id=? ORDER BY sequence',(project_id,)).fetchall()
        return [dict(r) for r in rows]
