"""SQLite-backed, resumable DAG execution runtime for CONTINUUM stages.

Stages are pure/idempotent computations from JSON inputs and dependency outputs.
External side effects must use the supplied idempotency key and be made safe by
its receiver; SQLite cannot provide distributed exactly-once side effects.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import traceback
from contextlib import contextmanager
from typing import Any, Callable, Mapping, Sequence


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _canonical(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, separators=(",",":"), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"runtime payload must be finite JSON-compatible data: {exc}") from exc


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class StageSpec:
    stage_id: str
    name: str
    version: str
    dependencies: tuple[str, ...] = ()
    inputs: Mapping[str, Any] | None = None
    approval_required: bool = False
    retries: int = 0

    def __post_init__(self):
        if not all(isinstance(v,str) and v.strip() for v in (self.stage_id,self.name,self.version)):
            raise ValueError("stage_id, name, and version are required")
        if len(set(self.dependencies)) != len(self.dependencies) or self.stage_id in self.dependencies:
            raise ValueError("stage dependencies must be unique and cannot include the stage itself")
        if not isinstance(self.retries,int) or self.retries < 0:
            raise ValueError("retries must be a non-negative integer")
        _canonical(dict(self.inputs or {}))


@dataclass(frozen=True)
class StageContext:
    project_id: str
    run_id: str
    stage_id: str
    idempotency_key: str
    attempt: int


StageExecutor = Callable[[Mapping[str, Any], StageContext], Any]


class SQLiteProjectRuntime:
    """Durable stage scheduler with DAG isolation, content cache and approvals."""

    def __init__(self, database_path: str | Path, *, project_id: str):
        if not isinstance(project_id,str) or not project_id.strip():
            raise ValueError("project_id is required")
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True,exist_ok=True)
        self.project_id = project_id
        self._executors: dict[str,StageExecutor] = {}
        self._lock = threading.RLock()
        self._initialize()
        self.recover_interrupted_runs()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.database_path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        try:
            yield conn
            if conn.in_transaction:
                conn.commit()
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise
        finally:
            conn.close()

    def _initialize(self):
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
            CREATE TABLE IF NOT EXISTS project_runs (
              project_id TEXT NOT NULL, run_id TEXT NOT NULL, status TEXT NOT NULL,
              plan_digest TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
              PRIMARY KEY(project_id,run_id));
            CREATE TABLE IF NOT EXISTS project_stages (
              project_id TEXT NOT NULL, run_id TEXT NOT NULL, stage_id TEXT NOT NULL,
              stage_name TEXT NOT NULL, stage_version TEXT NOT NULL,
              dependencies_json TEXT NOT NULL, inputs_json TEXT NOT NULL,
              approval_required INTEGER NOT NULL, approved INTEGER NOT NULL DEFAULT 0,
              approver TEXT, approval_reason TEXT, evidence_id TEXT, approved_at TEXT,
              retries INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
              status TEXT NOT NULL, cache_key TEXT, output_json TEXT, output_digest TEXT,
              error TEXT, created_at TEXT NOT NULL, started_at TEXT, completed_at TEXT,
              PRIMARY KEY(project_id,run_id,stage_id),
              FOREIGN KEY(project_id,run_id) REFERENCES project_runs(project_id,run_id) ON DELETE CASCADE);
            CREATE TABLE IF NOT EXISTS stage_content_cache (
              cache_key TEXT PRIMARY KEY, output_json TEXT NOT NULL, output_digest TEXT NOT NULL,
              created_at TEXT NOT NULL, hit_count INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS stage_events (
              event_id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL,
              run_id TEXT NOT NULL, stage_id TEXT, event_type TEXT NOT NULL,
              event_json TEXT NOT NULL, created_at TEXT NOT NULL,
              FOREIGN KEY(project_id,run_id) REFERENCES project_runs(project_id,run_id) ON DELETE CASCADE);
            CREATE INDEX IF NOT EXISTS idx_stage_status ON project_stages(project_id,run_id,status);
            CREATE INDEX IF NOT EXISTS idx_stage_events ON stage_events(project_id,run_id,event_id);
            """)

    def register_executor(self, name: str, executor: StageExecutor):
        if not isinstance(name,str) or not name.strip() or not callable(executor):
            raise ValueError("executor name and callable are required")
        self._executors[name] = executor

    @staticmethod
    def _validate_plan(specs: Sequence[StageSpec]):
        specs = list(specs)
        mapping = {s.stage_id:s for s in specs}
        if not specs or len(mapping) != len(specs):
            raise ValueError("run plan must contain unique stages")
        for spec in specs:
            missing = [dep for dep in spec.dependencies if dep not in mapping]
            if missing:
                raise ValueError(f"{spec.stage_id}: missing dependencies {missing}")
        indegree = {sid:0 for sid in mapping}
        outgoing = {sid:[] for sid in mapping}
        for spec in specs:
            for dep in spec.dependencies:
                indegree[spec.stage_id] += 1
                outgoing[dep].append(spec.stage_id)
        ready = sorted(sid for sid,count in indegree.items() if count == 0)
        order = []
        while ready:
            sid = ready.pop(0); order.append(sid)
            for nxt in sorted(outgoing[sid]):
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    ready.append(nxt); ready.sort()
        if len(order) != len(specs):
            raise ValueError("stage dependency graph contains a cycle")
        return mapping, order

    def _event(self, db, run_id, stage_id, event_type, payload):
        db.execute("INSERT INTO stage_events(project_id,run_id,stage_id,event_type,event_json,created_at) VALUES(?,?,?,?,?,?)",
                   (self.project_id,run_id,stage_id,event_type,_canonical(payload),_utc_now()))

    def create_run(self, run_id: str, stages: Sequence[StageSpec]) -> dict:
        if not isinstance(run_id,str) or not run_id.strip():
            raise ValueError("run_id is required")
        mapping, order = self._validate_plan(stages)
        plan = [{"stage_id":s.stage_id,"name":s.name,"version":s.version,
                 "dependencies":list(s.dependencies),"inputs":dict(s.inputs or {}),
                 "approval_required":bool(s.approval_required),"retries":s.retries}
                for s in sorted(stages,key=lambda x:x.stage_id)]
        plan_digest = _digest(plan)
        now = _utc_now()
        with self._connect() as db:
            existing = db.execute("SELECT plan_digest,status FROM project_runs WHERE project_id=? AND run_id=?",
                                  (self.project_id,run_id)).fetchone()
            if existing:
                if existing["plan_digest"] != plan_digest:
                    raise ValueError("run_id already exists with a different immutable plan")
                return self.get_run(run_id)
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO project_runs VALUES(?,?,?,?,?,?)",
                       (self.project_id,run_id,"pending",plan_digest,now,now))
            for sid in order:
                spec = mapping[sid]
                status = "awaiting_approval" if spec.approval_required else "pending"
                db.execute("""INSERT INTO project_stages(
                    project_id,run_id,stage_id,stage_name,stage_version,dependencies_json,inputs_json,
                    approval_required,retries,status,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (self.project_id,run_id,sid,spec.name,spec.version,_canonical(list(spec.dependencies)),
                     _canonical(dict(spec.inputs or {})),int(spec.approval_required),spec.retries,status,now))
                self._event(db,run_id,sid,"stage_created",{"status":status,"dependencies":list(spec.dependencies)})
            self._event(db,run_id,None,"run_created",{"plan_digest":plan_digest,"stage_order":order})
            db.execute("UPDATE project_runs SET updated_at=? WHERE project_id=? AND run_id=?",
                       (now,self.project_id,run_id))
        return self.get_run(run_id)

    def approve_stage(self, run_id: str, stage_id: str, *, approver: str, reason: str, evidence_id: str):
        if not all(isinstance(v,str) and v.strip() for v in (approver,reason,evidence_id)):
            raise ValueError("approval requires named approver, reason, and evidence_id")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status,approval_required FROM project_stages WHERE project_id=? AND run_id=? AND stage_id=?",
                             (self.project_id,run_id,stage_id)).fetchone()
            if row is None:
                raise KeyError(stage_id)
            if not row["approval_required"]:
                raise ValueError("stage does not require an approval gate")
            if row["status"] not in {"awaiting_approval","pending"}:
                raise RuntimeError(f"cannot approve stage in state {row['status']}")
            now = _utc_now()
            db.execute("""UPDATE project_stages SET approved=1,approver=?,approval_reason=?,evidence_id=?,
                          approved_at=?,status='pending' WHERE project_id=? AND run_id=? AND stage_id=?""",
                       (approver,reason,evidence_id,now,self.project_id,run_id,stage_id))
            self._event(db,run_id,stage_id,"approval_granted",{"approver":approver,"reason":reason,"evidence_id":evidence_id})
        return self.get_run(run_id)

    def _dependency_outputs(self, db, run_id, deps):
        outputs = {}
        for dep in deps:
            row = db.execute("SELECT status,output_json,output_digest FROM project_stages WHERE project_id=? AND run_id=? AND stage_id=?",
                             (self.project_id,run_id,dep)).fetchone()
            if row is None or row["status"] != "succeeded":
                return None
            outputs[dep] = {"output":json.loads(row["output_json"]),"digest":row["output_digest"]}
        return outputs

    def execute(self, run_id: str) -> dict:
        """Execute all currently runnable stages; failures do not stop independent branches."""
        with self._lock:
            with self._connect() as db:
                exists = db.execute("SELECT 1 FROM project_runs WHERE project_id=? AND run_id=?",
                                    (self.project_id,run_id)).fetchone()
                if not exists:
                    raise KeyError(run_id)
                rows = db.execute("SELECT * FROM project_stages WHERE project_id=? AND run_id=? ORDER BY stage_id",
                                  (self.project_id,run_id)).fetchall()
                stage_rows = {r["stage_id"]:dict(r) for r in rows}
            progressed = True
            while progressed:
                progressed = False
                for stage_id in sorted(stage_rows):
                    row = stage_rows[stage_id]
                    if row["status"] not in {"pending","failed","awaiting_approval"}:
                        continue
                    if row["approval_required"] and not row["approved"]:
                        if row["status"] != "awaiting_approval":
                            self._set_status(run_id,stage_id,"awaiting_approval","approval_pending",{})
                            row["status"] = "awaiting_approval"
                        continue
                    deps = json.loads(row["dependencies_json"])
                    with self._connect() as db:
                        dep_outputs = self._dependency_outputs(db,run_id,deps)
                        dep_statuses = {dep:db.execute(
                            "SELECT status FROM project_stages WHERE project_id=? AND run_id=? AND stage_id=?",
                            (self.project_id,run_id,dep)).fetchone()["status"] for dep in deps}
                    failed_deps = [dep for dep,state in dep_statuses.items() if state in {"failed","blocked"}]
                    if failed_deps:
                        self._set_status(run_id,stage_id,"blocked","dependency_failed",{"dependencies":failed_deps})
                        row["status"]="blocked"; progressed=True; continue
                    if dep_outputs is None:
                        continue
                    inputs = json.loads(row["inputs_json"])
                    material = {"stage_name":row["stage_name"],"version":row["stage_version"],
                               "inputs":inputs,"dependencies":dep_outputs}
                    cache_key = _digest(material)
                    max_attempts = int(row["retries"])+1
                    if row["status"] == "failed" and row["attempts"] >= max_attempts:
                        continue
                    with self._connect() as db:
                        cached = db.execute("SELECT output_json,output_digest FROM stage_content_cache WHERE cache_key=?",
                                            (cache_key,)).fetchone()
                    if cached:
                        output_json, output_digest = cached["output_json"],cached["output_digest"]
                        actual_digest = hashlib.sha256(output_json.encode("utf-8")).hexdigest()
                        try:
                            json.loads(output_json)
                            cache_valid = actual_digest == output_digest
                        except json.JSONDecodeError:
                            cache_valid = False
                        if not cache_valid:
                            with self._connect() as db:
                                db.execute("BEGIN IMMEDIATE")
                                db.execute("DELETE FROM stage_content_cache WHERE cache_key=?",(cache_key,))
                                self._event(db,run_id,stage_id,"cache_integrity_failure",{"cache_key":cache_key,
                                            "recorded_digest":output_digest,"actual_digest":actual_digest})
                            cached = None
                        else:
                            with self._connect() as db:
                                db.execute("BEGIN IMMEDIATE")
                                db.execute("""UPDATE project_stages SET status='succeeded',cache_key=?,output_json=?,
                                              output_digest=?,error=NULL,completed_at=? WHERE project_id=? AND run_id=? AND stage_id=?""",
                                           (cache_key,output_json,output_digest,_utc_now(),self.project_id,run_id,stage_id))
                                db.execute("UPDATE stage_content_cache SET hit_count=hit_count+1 WHERE cache_key=?",(cache_key,))
                                self._event(db,run_id,stage_id,"cache_hit",{"cache_key":cache_key,"output_digest":output_digest})
                            row.update(status="succeeded",cache_key=cache_key,output_json=output_json,output_digest=output_digest)
                            progressed=True; continue
                    executor = self._executors.get(row["stage_name"])
                    if executor is None:
                        self._set_status(run_id,stage_id,"failed","executor_missing",{"stage_name":row["stage_name"]})
                        row["status"]="failed"; progressed=True; continue
                    attempt = int(row["attempts"])+1
                    context = StageContext(self.project_id,run_id,stage_id,cache_key,attempt)
                    if not self._set_running(run_id,stage_id,attempt,cache_key):
                        # Another process/worker has already claimed this stage.
                        continue
                    row["status"]="running"; row["attempts"]=attempt
                    try:
                        output = executor({"inputs":inputs,
                                           "dependencies":{k:v["output"] for k,v in dep_outputs.items()},
                                           "dependency_digests":{k:v["digest"] for k,v in dep_outputs.items()}},context)
                        output_json = _canonical(output)
                        output_digest = hashlib.sha256(output_json.encode("utf-8")).hexdigest()
                    except Exception as exc:
                        error = {"type":type(exc).__name__,"message":str(exc),
                                 "traceback":"".join(traceback.format_exception_only(type(exc),exc)).strip()}
                        self._set_failed(run_id,stage_id,error,attempt)
                        row["status"]="failed"; row["attempts"]=attempt; progressed=True
                        continue
                    with self._connect() as db:
                        db.execute("BEGIN IMMEDIATE")
                        db.execute("INSERT OR IGNORE INTO stage_content_cache(cache_key,output_json,output_digest,created_at) VALUES(?,?,?,?)",
                                   (cache_key,output_json,output_digest,_utc_now()))
                        # Verify an existing cache value matches the computed digest (collision/corruption fail-closed).
                        old = db.execute("SELECT output_digest FROM stage_content_cache WHERE cache_key=?",(cache_key,)).fetchone()
                        if old["output_digest"] != output_digest:
                            raise RuntimeError("content cache integrity conflict for identical cache key")
                        db.execute("""UPDATE project_stages SET status='succeeded',cache_key=?,output_json=?,
                                      output_digest=?,error=NULL,completed_at=? WHERE project_id=? AND run_id=? AND stage_id=?""",
                                   (cache_key,output_json,output_digest,_utc_now(),self.project_id,run_id,stage_id))
                        self._event(db,run_id,stage_id,"stage_succeeded",{"attempt":attempt,"cache_key":cache_key,
                                                                           "output_digest":output_digest})
                    row.update(status="succeeded",cache_key=cache_key,output_json=output_json,output_digest=output_digest)
                    progressed=True
            self._refresh_run_status(run_id)
            return self.get_run(run_id)

    def _set_status(self,run_id,stage_id,status,event_type,payload):
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE project_stages SET status=?,completed_at=? WHERE project_id=? AND run_id=? AND stage_id=?",
                       (status,_utc_now() if status in {"blocked","failed"} else None,self.project_id,run_id,stage_id))
            self._event(db,run_id,stage_id,event_type,payload)

    def _set_running(self,run_id,stage_id,attempt,cache_key):
        """Atomically claim a pending/failed approved stage for one worker."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            now=_utc_now()
            cursor = db.execute("UPDATE project_stages SET status='running',attempts=?,cache_key=?,started_at=?,completed_at=NULL,error=NULL "
                                "WHERE project_id=? AND run_id=? AND stage_id=? AND status IN ('pending','failed') "
                                "AND (approval_required=0 OR approved=1)",
                                (attempt,cache_key,now,self.project_id,run_id,stage_id))
            if cursor.rowcount != 1:
                return False
            self._event(db,run_id,stage_id,"stage_started",{"attempt":attempt,"idempotency_key":cache_key})
            return True

    def _set_failed(self,run_id,stage_id,error,attempt):
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE project_stages SET status='failed',error=?,completed_at=? WHERE project_id=? AND run_id=? AND stage_id=?",
                       (_canonical(error),_utc_now(),self.project_id,run_id,stage_id))
            self._event(db,run_id,stage_id,"stage_failed",{"attempt":attempt,**error})

    def retry_failed(self,run_id: str, *, stage_ids: Sequence[str] | None = None):
        """Authorize manual retry and reopen descendants blocked by those failures."""
        selected = set(stage_ids or ())
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT stage_id,dependencies_json,attempts,retries,status,approval_required,approved "
                              "FROM project_stages WHERE project_id=? AND run_id=?",
                              (self.project_id,run_id)).fetchall()
            failed_ids = {row["stage_id"] for row in rows
                          if row["status"] == "failed" and (not selected or row["stage_id"] in selected)}
            if selected and not failed_ids:
                raise ValueError("none of the selected stages is currently failed")
            # Find the complete transitive set of descendants previously blocked by these failures.
            requeue = set(failed_ids)
            changed = True
            while changed:
                changed = False
                for row in rows:
                    if row["status"] == "blocked" and row["stage_id"] not in requeue:
                        deps = set(json.loads(row["dependencies_json"]))
                        if deps & requeue:
                            requeue.add(row["stage_id"]); changed = True
            by_id = {row["stage_id"]:row for row in rows}
            for sid in sorted(requeue):
                row = by_id[sid]
                next_status = "awaiting_approval" if row["approval_required"] and not row["approved"] else "pending"
                db.execute("UPDATE project_stages SET status=?,error=NULL,completed_at=NULL "
                           "WHERE project_id=? AND run_id=? AND stage_id=?",
                           (next_status,self.project_id,run_id,sid))
                event_type = "manual_retry_authorized" if sid in failed_ids else "blocked_descendant_requeued"
                self._event(db,run_id,sid,event_type,{"previous_attempts":row["attempts"],"new_status":next_status})
        return self.get_run(run_id)

    def recover_interrupted_runs(self):
        """Requeue stages left in `running` by a terminated process; history is retained."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT project_id,run_id,stage_id,attempts FROM project_stages WHERE project_id=? AND status='running'",
                              (self.project_id,)).fetchall()
            for row in rows:
                db.execute("UPDATE project_stages SET status='pending',error=NULL WHERE project_id=? AND run_id=? AND stage_id=?",
                           (row["project_id"],row["run_id"],row["stage_id"]))
                self._event(db,row["run_id"],row["stage_id"],"interrupted_run_recovered",{"previous_attempts":row["attempts"]})
        return len(rows)

    def _refresh_run_status(self,run_id):
        with self._connect() as db:
            rows = db.execute("SELECT status FROM project_stages WHERE project_id=? AND run_id=?",
                              (self.project_id,run_id)).fetchall()
            statuses = [r["status"] for r in rows]
            if any(s in {"failed","blocked"} for s in statuses): status="failed"
            elif any(s == "awaiting_approval" for s in statuses): status="awaiting_approval"
            elif all(s == "succeeded" for s in statuses): status="completed"
            else: status="pending"
            db.execute("UPDATE project_runs SET status=?,updated_at=? WHERE project_id=? AND run_id=?",
                       (status,_utc_now(),self.project_id,run_id))
            self._event(db,run_id,None,"run_status_updated",{"status":status,"stage_statuses":statuses})

    def get_run(self,run_id: str) -> dict:
        with self._connect() as db:
            run = db.execute("SELECT * FROM project_runs WHERE project_id=? AND run_id=?",
                             (self.project_id,run_id)).fetchone()
            if run is None:
                raise KeyError(run_id)
            stages = db.execute("SELECT * FROM project_stages WHERE project_id=? AND run_id=? ORDER BY stage_id",
                                (self.project_id,run_id)).fetchall()
        stage_data=[]
        for row in stages:
            item=dict(row)
            for key in ("dependencies_json","inputs_json","output_json","error"):
                raw=item.pop(key)
                item[key[:-5] if key.endswith("_json") else key] = json.loads(raw) if raw else None
            item["approval_required"]=bool(item["approval_required"]); item["approved"]=bool(item["approved"])
            stage_data.append(item)
        return {"project_id":self.project_id,"run_id":run_id,"status":run["status"],
                "plan_digest":run["plan_digest"],"created_at":run["created_at"],
                "updated_at":run["updated_at"],"stages":stage_data}

    def event_history(self,run_id: str) -> list[dict]:
        with self._connect() as db:
            rows = db.execute("SELECT event_id,stage_id,event_type,event_json,created_at FROM stage_events WHERE project_id=? AND run_id=? ORDER BY event_id",
                              (self.project_id,run_id)).fetchall()
        return [{"event_id":r["event_id"],"stage_id":r["stage_id"],"event_type":r["event_type"],
                 "payload":json.loads(r["event_json"]),"created_at":r["created_at"]} for r in rows]
