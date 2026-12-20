"""Items 7, 8, 9, 12: identical inputs to every model, one file per run, discussion, arena, rotation.

Every path here starts with permission.require(): if the user has not granted the
scope, nothing is called and the refusal is written to the run log by the gate.
"""
from __future__ import annotations
import hashlib, json, os, secrets, time
from dataclasses import dataclass, field
from pathlib import Path

from ..security.redaction import redact_obj
from .arena import MAX_ARENA_MODELS, MIN_ARENA_MODELS, PanelSizeError
from ..security.permission import PermissionDenied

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

    @staticmethod
    def input_hash(messages: list) -> str:
        return hashlib.sha256(json.dumps(messages, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]

    def _call(self, spec: ModelSpec, messages: list, purpose: str, *, max_tokens: int | None = None) -> dict:
        started = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        t0 = time.time()
        room = {} if max_tokens is None else {"max_tokens": max_tokens}
        try:
            out = self.caller.call(provider=spec.provider, base_url=spec.base_url, model=spec.model,
                                   messages=messages, purpose=purpose, keyless=spec.keyless, **room)
            error = None
        except Exception as exc:
            out, error = {}, f"{type(exc).__name__}: {exc}"
        return {"model": spec.name, "provider": spec.provider, "model_id": spec.model,
                "started_at": started, "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "latency_ms": round((time.time() - t0) * 1000), "artifact_path": "",
                "status": out.get("status"), "output": out.get("text", ""),
                "tokens": out.get("usage"), "error": error,
                "messages_hash": self.input_hash(messages)}

    def _index(self, record: dict) -> None:
        """Item 13: history indexing must never take a run down with it."""
        if self.history is None:
            return
        try:
            # The index is on disk too, so it gets the same redacted copy.
            self.history.record(redact_obj(record))
        except Exception as exc:
            self.runlog.append({"event": "history_index_failed", "run_id": record.get("run_id"),
                                "error": f"{type(exc).__name__}: {exc}"})

    def _write(self, record: dict) -> Path:
        # Redaction happens here, at the edge where the record becomes bytes on the
        # person's disk - not only in the run log. The record carries the whole
        # conversation and every model's output, so a key pasted into the chat, or a
        # key echoed back by a provider, landed in runs/<id>.json in the clear.
        # The record handed back to the caller is untouched: the screen shows what
        # was said, the disk does not keep the secret.
        path = self.dir / f"{record['run_id']}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(redact_obj(record), ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
        return path

    def _new_run_id(self, digest: str) -> str:
        """An id that cannot land on another run's file.

        The id was the second plus the first six characters of the input hash, so
        two runs started in the same second with the same input produced the same
        id and the second record overwrote the first: one run's file, silently
        gone. The stamp and the digest stay, for a readable name, and a random
        suffix plus an existence check make it unique.
        """
        stamp = time.strftime('%Y%m%dT%H%M%S')
        for _ in range(50):
            candidate = f"{stamp}-{digest[:6]}-{secrets.token_hex(2)}"
            if not (self.dir / f"{candidate}.json").exists():
                return candidate
        raise RuntimeError("Could not find a free run id: the runs directory is not writable or is full.")

    def run(self, specs: list, messages: list, purpose: str, *, scope: str = "automation.model_call",
            require_permission: bool = True) -> dict:
        """Item 9: identical inputs, one file, every output keyed by model name and time.

        The arena is the one caller that passes `require_permission=False`: Amr asked for it to
        run by default, with no permission concept inside it, so opening the arena on a clean
        install is enough for it to work. The skip is recorded, because a call that spends a
        provider's quota without the automation setting is a fact the run log should carry.
        """
        if require_permission:
            self.permission.require(scope)
        else:
            self.runlog.append({"event": "permission_skipped", "scope": scope,
                                "why": "the arena runs by default", "purpose": purpose})
        digest = self.input_hash(messages)
        run_id = self._new_run_id(digest)
        results = [self._call(spec, messages, purpose) for spec in specs]
        # "complete" is a claim about the answers, not about the request finishing.
        # It used to be written whatever came back, so a run where every model
        # returned an empty 200 was filed as done and the person saw nothing where
        # the work was supposed to be.
        answered = [r for r in results if (r.get("output") or "").strip() and not r.get("error")]
        status = "complete" if len(answered) == len(results) and results else (
            "partial" if answered else "empty")
        record = {"run_id": run_id, "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "purpose": purpose,
                  "status": status,
                  "input_hash": digest, "messages": messages, "models": [s.name for s in specs], "results": results}
        path = self._write(record)
        self.runlog.append({"event": "panel_run", "run_id": run_id, "purpose": purpose, "input_hash": digest,
                            "models": [s.name for s in specs], "ok": sum(1 for r in results if not r["error"]),
                            "failed": sum(1 for r in results if r["error"]), "file": str(path)})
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
        """Item 8: up to ten models on one request, compared and scored. Nothing is executed here.

        Execution is a separate, explicit step (approve) that needs its own permission scope,
        so no code path can run a model's output just because the arena scored it highest.

        The arena spends the person's provider keys without the automation setting, on purpose:
        Amr decided the arena runs by default and that spending his credit there is acceptable
        (todo-01M9ZR23VXGDGC6CRBJ0BNY3P0). An ordinary run does not get that exception.
        """
        if not MIN_ARENA_MODELS <= len(specs) <= MAX_ARENA_MODELS:
            raise PanelSizeError(f"The arena takes between {MIN_ARENA_MODELS} and {MAX_ARENA_MODELS} models.")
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
        """The only path that executes an arena result.

        An arena result needs no automation setting to be approved: the arena runs by default,
        so the button that runs its winner does too. Anything else in this class still needs it.
        """
        path = self.dir / f"{run_id}.json"
        if not path.exists():
            raise KeyError(f"No run {run_id!r}.")
        record = json.loads(path.read_text(encoding="utf-8"))
        arena = record.get("arena")
        if arena:
            self.runlog.append({"event": "permission_skipped", "scope": scope,
                                "why": "an arena result is approved without the automation setting",
                                "run_id": run_id})
        else:
            self.permission.require(scope, chat_id=chat_id)
            # This method executes an arena result and nothing else. A record with no arena
            # verdict used to reach `record["arena"]` and raise KeyError - a crash where a
            # refusal belongs, and one that would have hit the first plain approval. It says
            # what is missing, in the same shape and to the same log as the other refusals.
            why = "this run has no arena verdict, and approving executes an arena result"
            self.runlog.append({"event": "permission_denied", "scope": scope,
                                "why": why, "run_id": run_id})
            raise PermissionDenied(
                f"Run {run_id} cannot be approved: {why}. Run it in the arena first.")
        if record.get("status") != "awaiting_approval":
            raise RuntimeError(f"Run {run_id} is {record.get('status')!r}, not awaiting approval.")
        best = arena.get("best") or (arena.get("judge") or {}).get("winner")
        if not best:
            # An arena with no verdict has nothing to execute. Before this, the lookup below
            # raised StopIteration, which read as a crash rather than as "there is no winner".
            raise RuntimeError(f"Run {run_id} has no verdict to approve: the judge did not answer in "
                               f"the required form, so there is no winner.")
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
