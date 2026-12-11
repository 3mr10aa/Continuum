"""Items 7, 8, 9, 12: identical inputs to every model, one file per run, discussion, arena, rotation.

Every path here starts with permission.require(): if the user has not granted the
scope, nothing is called and the refusal is written to the run log by the gate.
"""
from __future__ import annotations
import hashlib, json, os, time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

class RunNotDecidable(RuntimeError):
    """Raised when an arena run named no winner, so there is nothing to execute.

    Its own type so the HTTP layer can answer with a code a screen can read, rather than a 500 that
    reads as a crash. An undecided run is a refusal, not a fault.
    """


class RunStopped(RuntimeError):
    """Raised when the person stops a run from outside. Nothing further is called.

    Not a limit and not a refusal: the run was asked for, it started, and a person ended it. What was
    already spent is written into the record, with who stopped it and when, so the stop is auditable
    rather than invisible.
    """

    def __init__(self, message: str, record: dict | None = None, stop: dict | None = None):
        super().__init__(message)
        self.record = record or {}
        self.stop = stop or {}


@dataclass
class ModelSpec:
    name: str          # the key this model is recorded under
    provider: str
    base_url: str
    model: str
    keyless: bool = False

class Panel:
    def __init__(self, caller, runlog, runs_dir: Path, permission, history=None):
        self.caller, self.runlog, self.dir, self.permission, self.history = caller, runlog, Path(runs_dir), permission, history
        self.dir.mkdir(parents=True, exist_ok=True)
        self._spend = []
        self._stop_requests = {}
        self._active_key = None

    # -- what a run spent ------------------------------------------------
    def spend_summary(self) -> dict:
        """Every call this run made, with its tokens, and the total. No dollar figure is invented."""
        prompt = sum(int((row.get("tokens") or {}).get("prompt_tokens") or 0) for row in self._spend)
        completion = sum(int((row.get("tokens") or {}).get("completion_tokens") or 0) for row in self._spend)
        total = sum(int((row.get("tokens") or {}).get("total_tokens") or 0) for row in self._spend)
        return {"calls": len(self._spend), "per_call": list(self._spend),
                "tokens": {"prompt": prompt, "completion": completion, "total": total},
                "cost": {"available": False,
                         "says": "the provider returns token counts and no price; no dollar figure is claimed"}}

    # -- stopping a run that is still going ------------------------------
    def request_stop(self, key: str, *, by: str = "person", reason: str = "") -> dict:
        """Ask the run using this key to stop before its next call. The person's own control.

        The key is the run's `stop_key` when the caller supplied one, else the run id the engine
        generated - which a caller cannot know in advance, so a caller that wants to stop a run
        passes its own key.
        """
        record = {"key": str(key), "by": by or "person", "reason": reason or "",
                  "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        self._stop_requests[str(key)] = record
        self.runlog.append({"event": "stop_requested", "key": str(key), "by": record["by"],
                            "reason": record["reason"]})
        return record

    def _stop_for_active(self) -> dict | None:
        if self._active_key is None:
            return None
        return self._stop_requests.get(str(self._active_key))

    @contextmanager
    def stop_guard(self, build_record, *, event: str):
        """Write down what was spent when a run is stopped from outside, then let the stop out.

        A run that stops still spent money, so the record is written before the error travels.
        """
        try:
            yield
        except RunStopped as stop:
            record = build_record()
            record["status"] = "stopped_by_person"
            record["stopped"] = stop.stop
            record["spend"] = self.spend_summary()
            path = self._write(record)
            self.runlog.append({"event": event, "run_id": record.get("run_id"),
                                "stopped_by": stop.stop.get("by"), "stopped_at": stop.stop.get("at"),
                                "calls": record["spend"]["calls"],
                                "tokens": record["spend"]["tokens"]["total"], "file": str(path)})
            stop.record = record
            raise

    @staticmethod
    def input_hash(messages: list) -> str:
        return hashlib.sha256(json.dumps(messages, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]

    def _call(self, spec: ModelSpec, messages: list, purpose: str) -> dict:
        stop = self._stop_for_active()
        if stop is not None:
            # Before the call, so a stop costs nothing beyond what was already spent.
            raise RunStopped(
                "This run was stopped by %s at %s and made no further call."
                % (stop.get("by"), stop.get("at")), stop=stop)
        started = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        t0 = time.time()
        try:
            out = self.caller.call(provider=spec.provider, base_url=spec.base_url, model=spec.model,
                                   messages=messages, purpose=purpose, keyless=spec.keyless)
            error = None
        except Exception as exc:
            out, error = {}, f"{type(exc).__name__}: {exc}"
        result = {"model": spec.name, "provider": spec.provider, "model_id": spec.model,
                  "started_at": started, "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                  "latency_ms": round((time.time() - t0) * 1000), "artifact_path": "",
                  "status": out.get("status"), "output": out.get("text", ""),
                  "tokens": out.get("usage"), "error": error,
                  "messages_hash": self.input_hash(messages)}
        self._spend.append({"model": spec.name, "purpose": purpose, "tokens": result["tokens"],
                            "latency_ms": result["latency_ms"], "status": result["status"],
                            "error": result["error"]})
        return result

    def _index(self, record: dict) -> None:
        """Item 13: history indexing must never take a run down with it."""
        if self.history is None:
            return
        try:
            self.history.record(record)
        except Exception as exc:
            self.runlog.append({"event": "history_index_failed", "run_id": record.get("run_id"),
                                "error": f"{type(exc).__name__}: {exc}"})

    def _write(self, record: dict) -> Path:
        path = self.dir / f"{record['run_id']}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
        return path

    def run(self, specs: list, messages: list, purpose: str, *, scope: str = "automation.model_call",
            stop_key: str | None = None) -> dict:
        """Item 9: identical inputs, one file, every output keyed by model name and time."""
        self.permission.require(scope)
        self._spend = []
        digest = self.input_hash(messages)
        run_id = f"{time.strftime('%Y%m%dT%H%M%S')}-{digest[:6]}"
        self._active_key = str(stop_key) if stop_key else run_id
        results = []
        try:
            for spec in specs:
                results.append(self._call(spec, messages, purpose))
        except RunStopped as stop:
            # The spend so far is a fact about the person's account, so it is written down even
            # though the run stopped.
            partial = {"run_id": run_id, "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                       "purpose": purpose, "status": "stopped_by_person", "input_hash": digest,
                       "messages": messages, "models": [s.name for s in specs], "results": results,
                       "spend": self.spend_summary(), "stopped": stop.stop}
            path = self._write(partial)
            self.runlog.append({"event": "panel_run_stopped", "run_id": run_id, "purpose": purpose,
                                "stopped_by": stop.stop.get("by"), "stopped_at": stop.stop.get("at"),
                                "calls": partial["spend"]["calls"],
                                "tokens": partial["spend"]["tokens"]["total"], "file": str(path)})
            stop.record = partial
            raise
        finally:
            self._active_key = None
        record = {"run_id": run_id, "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "purpose": purpose,
                  "status": "complete",
                  "input_hash": digest, "messages": messages, "models": [s.name for s in specs], "results": results,
                  "spend": self.spend_summary()}
        path = self._write(record)
        self.runlog.append({"event": "panel_run", "run_id": run_id, "purpose": purpose, "input_hash": digest,
                            "models": [s.name for s in specs], "ok": sum(1 for r in results if not r["error"]),
                            "failed": sum(1 for r in results if r["error"]), "file": str(path),
                            "calls": record["spend"]["calls"],
                            "tokens": record["spend"]["tokens"]["total"]})
        self._index(record)
        return record

    def discuss(self, specs: list, messages: list, purpose: str, *, rounds: int = 2,
                scope: str = "automation.model_call") -> dict:
        """Item 7: each model sees what the others produced, then revises."""
        first = self.run(specs, messages, purpose, scope=scope)
        history = [{"round": 1, "results": first["results"]}]
        current = first
        for round_no in range(2, rounds + 1):
            results = []
            for spec in specs:
                others = "\n\n".join(f"[{r['model']}] {r['output']}" for r in current["results"]
                                     if r["model"] != spec.name and r["output"])
                own = next((r["output"] for r in current["results"] if r["model"] == spec.name), "")
                messages_n = list(messages) + [
                    {"role": "assistant", "content": own},
                    {"role": "user", "content": f"Other models answered:\n{others}\n\n"
                                                f"Revise your answer using what is correct in theirs. "
                                                f"Reply with the improved result only."},
                ]
                results.append(self._call(spec, messages_n, f"{purpose} (round {round_no})"))
            current = {"results": results}
            history.append({"round": round_no, "results": results})
        record = dict(first)
        record["rounds"] = history
        record["final"] = [{"model": r["model"], "output": r["output"]} for r in history[-1]["results"]]
        path = self._write(record)
        self.runlog.append({"event": "panel_discuss", "run_id": record["run_id"], "rounds": rounds,
                            "models": [s.name for s in specs], "file": str(path)})
        self._index(record)
        return record

    def arena(self, specs: list, messages: list, purpose: str, *, judge: ModelSpec | None = None) -> dict:
        """Item 8: 3 or 5 models on one request, compared and scored. Nothing is executed here.

        Execution is a separate, explicit step (approve) that needs its own permission scope,
        so no code path can run a model's output just because the arena scored it highest.
        """
        if len(specs) not in (3, 5):
            raise ValueError("The arena takes exactly 3 or 5 models.")
        base = self.run(specs, messages, purpose)
        scored = [r for r in base["results"] if not r["error"] and r["output"]]
        if not scored:
            raise RuntimeError("No model produced an answer; nothing to compare.")
        if judge is not None:
            listing = "\n\n".join(f"[{r['model']}] {r['output']}" for r in scored)
            verdict = self._call(judge, list(messages) + [{"role": "user", "content":
                                 f"Score each answer 0-10 for correctness and usefulness. Answers:\n{listing}\n"
                                 f"Reply as JSON: {{\"scores\": {{\"<model>\": <int>}}, \"best\": \"<model>\", \"why\": \"...\"}}"}],
                                 f"{purpose} (judge)")
            try:
                parsed = json.loads(verdict["output"][verdict["output"].find("{"):verdict["output"].rfind("}") + 1])
                scores, best, why = parsed.get("scores", {}), parsed.get("best"), parsed.get("why", "")
            except Exception:
                scores = {r["model"]: len(r["output"]) for r in scored}
                best = max(scores, key=scores.get) if scores else None
                why = "judge reply was not parseable JSON; ranked by output length"
        else:
            scores = {r["model"]: len(r["output"]) for r in scored}
            best = max(scores, key=scores.get)
            why = "no judge model configured; ranked by output completeness (length)"
        record = dict(base)
        record.update({"status": "awaiting_approval",
                       "arena": {"scores": scores, "best": best, "why": why,
                                 "executed": None, "candidates": [r["model"] for r in scored]},
                       "decision": None})
        path = self._write(record)
        self.runlog.append({"event": "arena_decision", "run_id": record["run_id"], "best": best,
                            "scores": scores, "executed": False, "status": "awaiting_approval", "file": str(path)})
        self._index(record)
        return record

    def approve(self, run_id: str, *, scope: str = "automation.execute", chat_id: str | None = None) -> dict:
        """The only path that executes an arena result. Refuses unless the automation setting covers it."""
        self.permission.require(scope, chat_id=chat_id)
        path = self.dir / f"{run_id}.json"
        if not path.exists():
            raise KeyError(f"No run {run_id!r}.")
        record = json.loads(path.read_text(encoding="utf-8"))
        if record.get("status") != "awaiting_approval":
            raise RuntimeError(f"Run {run_id} is {record.get('status')!r}, not awaiting approval.")
        best = record["arena"].get("best") or (record["arena"].get("judge") or {}).get("winner")
        if not best:
            raise RunNotDecidable(
                "This arena run named no winner (%s), so there is nothing to execute. A run whose "
                "verdict was undeterminable or incomplete cannot be approved into an action."
                % (record["arena"].get("judge", {}).get("winner_status") or "no winner recorded"))
        winner = next(r for r in record["results"] if r["model"] == best)
        record["status"] = "executed"
        record["arena"]["executed"] = {"model": best, "output": winner["output"],
                                       "approved_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        record["decision"] = f"executed {best}"
        self._write(record)
        self.runlog.append({"event": "run_approved", "run_id": run_id, "best": best,
                            "status": "executed", "file": str(path)})
        self._index(record)
        return record

    def get(self, run_id: str) -> dict:
        path = self.dir / f"{run_id}.json"
        if not path.exists():
            raise KeyError(f"No run {run_id!r}.")
        return json.loads(path.read_text(encoding="utf-8"))

class Rotation:
    """Item 12: rotate away from models that fail, and come back when the cooldown ends."""
    def __init__(self, specs: list, *, max_failures: int = 2, cooldown_seconds: float = 300):
        self.specs, self.max_failures, self.cooldown = list(specs), max_failures, cooldown_seconds
        self.failures = {s.name: 0 for s in self.specs}
        self.blocked_until = {s.name: 0.0 for s in self.specs}
        self.cursor = 0

    def next(self) -> ModelSpec:
        now = time.time()
        for _ in range(len(self.specs)):
            spec = self.specs[self.cursor % len(self.specs)]
            self.cursor += 1
            if self.blocked_until[spec.name] <= now and self.failures[spec.name] < self.max_failures:
                return spec
        raise RuntimeError("Every model is cooling down or has failed; ask the user before trying again.")

    def report(self, name: str, ok: bool) -> None:
        if ok:
            self.failures[name] = 0
            return
        self.failures[name] += 1
        if self.failures[name] >= self.max_failures:
            self.blocked_until[name] = time.time() + self.cooldown

    def status(self) -> dict:
        now = time.time()
        return {s.name: {"failures": self.failures[s.name], "available": self.blocked_until[s.name] <= now and self.failures[s.name] < self.max_failures}
                for s in self.specs}

class Chain:
    """Item 12: link models so one builds on the previous output, rotating away from failures."""
    def __init__(self, specs: list, caller, permission, *, scope: str = "automation.model_call",
                 rotation: Rotation | None = None):
        self.specs, self.caller, self.permission, self.scope = list(specs), caller, permission, scope
        self.rotation = rotation or Rotation(self.specs)

    def run(self, messages: list, purpose: str) -> dict:
        self.permission.require(self.scope)
        steps, context = [], ""
        for spec in self.specs:
            if not self.rotation.status()[spec.name]["available"]:
                steps.append({"model": spec.name, "ok": False, "skipped": "cooling down after failures"})
                continue
            payload = list(messages) + ([{"role": "user", "content": f"Previous step output:\n{context}"}] if context else [])
            t0 = time.time()
            try:
                out = self.caller.call(provider=spec.provider, base_url=spec.base_url, model=spec.model,
                                       messages=payload, purpose=f"{purpose} ({spec.name})", keyless=spec.keyless)
                self.rotation.report(spec.name, ok=True)
                context = out.get("text", "")
                steps.append({"model": spec.name, "ok": True, "latency_ms": round((time.time() - t0) * 1000), "output": context})
            except Exception as exc:
                self.rotation.report(spec.name, ok=False)
                steps.append({"model": spec.name, "ok": False, "error": f"{type(exc).__name__}: {exc}"})
        return {"purpose": purpose, "steps": steps, "final": context,
                "rotation": {k: v["available"] for k, v in self.rotation.status().items()}}
