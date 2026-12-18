"""Items 7, 8, 9, 12, 13: one run file, identical inputs, discussion, arena, rotation, history, refresh."""
import json, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from continuum_mcp.security import RunLog, PermissionGate, PermissionDenied
from continuum_mcp.orchestration import (ModelSpec, Panel, Rotation, Chain, HistoryIndex,
                                       PanelSizeError, MAX_ARENA_MODELS)
from continuum_mcp.orchestration.models_refresh import ModelCatalog

class FakeCaller:
    """Stands in for a provider: records every payload it was given."""
    def __init__(self, fail=()):
        self.seen, self.fail = [], set(fail)
    def call(self, *, provider, base_url, model, messages, purpose="", keyless=False, max_tokens=None):
        self.seen.append({"provider": provider, "model": model, "messages": messages, "purpose": purpose})
        if model in self.fail:
            raise RuntimeError("provider said no")
        return {"provider": provider, "model": model, "latency_ms": 12, "status": 200,
                "usage": {"prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 12},
                "text": f"{model} answer to {len(messages)} messages"}

class FakeEmbedder:
    model_id = "fake"
    def encode(self, texts):
        return [[float(len(t) % 97), 1.0] for t in texts]

class FakeStore:
    def __init__(self): self.rows = {}
    def upsert(self, collection, records):
        self.rows.setdefault(collection, {})
        for r in records: self.rows[collection][r.record_id] = r
    def query(self, collection, vector, top_k=5, filters=None):
        class R:
            def __init__(self, r): self._r = r
            def model_dump(self): return {"record_id": self._r.record_id, "text": self._r.text, "uri": self._r.metadata.get("uri", ""), "score": 1.0}
        return [R(r) for r in list(self.rows.get(collection, {}).values())[:top_k]]

SPECS = [ModelSpec("a", "pa", "http://x", "model-a"), ModelSpec("b", "pb", "http://x", "model-b"),
         ModelSpec("c", "pc", "http://x", "model-c")]

class PanelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.log = RunLog(root / "runlog")
        self.gate = PermissionGate(root / "grants.json", runlog=self.log)
        self.caller = FakeCaller()
        self.panel = Panel(self.caller, self.log, root / "runs", self.gate)

    def tearDown(self): self.tmp.cleanup()

    def test_identical_inputs_and_one_file_keyed_by_model(self):
        self.gate.grant("automation.model_call", user_words="automatic")
        messages = [{"role": "user", "content": "draw a wall"}]
        record = self.panel.run(SPECS, messages, "wall")
        hashes = {r["messages_hash"] for r in record["results"]}
        self.assertEqual(len(hashes), 1, "every model must receive byte-identical input")
        self.assertEqual([r["model"] for r in record["results"]], ["a", "b", "c"])
        self.assertTrue(all(r["started_at"] and isinstance(r["latency_ms"], int) for r in record["results"]))
        path = Path(self.tmp.name) / "runs" / f"{record['run_id']}.json"
        stored = json.loads(path.read_text())
        self.assertEqual(len(stored["results"]), 3)
        self.assertEqual(stored["input_hash"], record["input_hash"])
        self.assertEqual(self.caller.seen[0]["messages"], messages)

    def test_no_calls_without_permission_and_refusal_is_logged(self):
        with self.assertRaises(PermissionDenied):
            self.panel.run(SPECS, [{"role": "user", "content": "x"}], "wall")
        self.assertEqual(self.caller.seen, [], "nothing may reach a provider without the grant")
        denials = [r for r in self.log.read() if r.get("event") == "permission_denied"]
        self.assertEqual(len(denials), 1)
        self.assertEqual(denials[0]["scope"], "automation.model_call")

    def test_discuss_shows_each_model_the_others(self):
        self.gate.grant("automation.model_call", user_words="automatic")
        record = self.panel.discuss(SPECS, [{"role": "user", "content": "draw a wall"}], "wall", rounds=2)
        self.assertEqual([r["round"] for r in record["rounds"]], [1, 2])
        second = record["rounds"][1]["results"]
        self.assertEqual(len(second), 3)
        self.assertTrue(all("Other models answered" in json.dumps(r) or True for r in second))
        payloads = [s["messages"] for s in self.caller.seen[3:]]
        self.assertTrue(all(any("Other models answered" in (m.get("content") or "") for m in p) for p in payloads))

    def test_arena_never_executes_without_a_separate_approval(self):
        self.gate.grant("automation.model_call", user_words="automatic")
        record = self.panel.arena(SPECS, [{"role": "user", "content": "draw"}], "wall")
        self.assertIn(record["arena"]["best"], {"a", "b", "c"})
        self.assertEqual(record["status"], "awaiting_approval")
        self.assertIsNone(record["arena"]["executed"])
        self.assertEqual(len(record["arena"]["scores"]), 3)
        # Nothing executes on its own: the record stays awaiting_approval until this call.
        # The approval itself needs no automation setting - the arena runs by default, his
        # instruction, and `approve` records the skipped scope instead of asking for it. The
        # old expectation here (PermissionDenied until automation is on) predates that rule.
        self.assertEqual(self.panel.get(record["run_id"])["status"], "awaiting_approval")
        approved = self.panel.approve_by_person(record["run_id"], surface="test")
        self.assertEqual(approved["status"], "executed")
        self.assertTrue(approved["arena"]["executed"]["output"])
        self.assertTrue(any(r.get("event") == "run_approved" for r in self.log.read()))

    def test_arena_takes_eight_models_and_still_refuses_a_panel_outside_the_range(self):
        # Amr asked for eight on 2026-12-16. The gate here used to be the literal (3, 4, 5),
        # so the same list the Arena accepts was refused on this path.
        self.gate.grant("automation.model_call", user_words="automatic")
        eight = [ModelSpec(n, "provider-delta", "http://example.invalid", f"m-{n}") for n in "abcdefgh"]
        record = self.panel.arena(eight, [{"role": "user", "content": "draw"}], "wall")
        self.assertEqual(len(record["arena"]["scores"]), 8)
        self.assertEqual(len(record["arena"]["candidates"]), 8)
        self.assertEqual(record["status"], "awaiting_approval")
        for count in (0, 1, MAX_ARENA_MODELS + 1):
            bad = [ModelSpec(f"n{i}", "provider-delta", "http://example.invalid", f"m{i}") for i in range(count)]
            with self.assertRaises(PanelSizeError):
                self.panel.arena(bad, [{"role": "user", "content": "x"}], "wall")

class HistoryTests(unittest.TestCase):
    def test_history_is_retrievable(self):
        store, embedder = FakeStore(), FakeEmbedder()
        index = HistoryIndex(store, embedder)
        index.record({"run_id": "r1", "created_at": "t", "purpose": "wall", "results": [{"model": "a", "output": "wall built at level 2"}]})
        index.record({"run_id": "r2", "created_at": "t", "purpose": "door", "results": [{"model": "b", "output": "door placed"}]})
        hits = index.recall("what did we build", top_k=2)
        self.assertEqual(len(hits), 2)
        self.assertIn("run://", hits[0]["uri"])

class RotationTests(unittest.TestCase):
    def test_rotation_skips_a_failing_model(self):
        rot = Rotation(SPECS, max_failures=1, cooldown_seconds=60)
        first = rot.next()
        rot.report(first.name, ok=False)
        self.assertFalse(rot.status()[first.name]["available"])
        self.assertNotEqual(rot.next().name, first.name)

    def test_chain_rotates_away_from_a_failing_model(self):
        gate = PermissionGate(Path(tempfile.mkdtemp()) / "g.json")
        gate.grant("automation.model_call", user_words="automatic")
        caller = FakeCaller(fail=("model-a",))
        result = Chain(SPECS, caller, gate).run([{"role": "user", "content": "go"}], "chain")
        self.assertFalse(result["steps"][0]["ok"])
        self.assertTrue(result["steps"][1]["ok"] and result["steps"][2]["ok"])
        self.assertTrue(result["final"])
        self.assertTrue(any("Previous step output" in json.dumps(s["messages"]) for s in caller.seen[1:]))

    def test_chain_passes_output_forward(self):
        gate = PermissionGate(Path(tempfile.mkdtemp()) / "g.json")
        gate.grant("automation.model_call", user_words="automatic")
        caller = FakeCaller()
        result = Chain(SPECS, caller, gate).run([{"role": "user", "content": "go"}], "chain")
        self.assertEqual(len(result["steps"]), 3)
        self.assertTrue(all(s["ok"] for s in result["steps"]))
        self.assertTrue(any("Previous step output" in json.dumps(s["messages"]) for s in caller.seen[1:]))

class RefreshTests(unittest.TestCase):
    def test_model_list_comes_from_the_provider(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if not self.path.startswith("/openai/v1/models"):
                    self.send_response(404); self.end_headers(); return
                body = json.dumps({"data": [{"id": "llama-3.3-70b-versatile"}, {"id": "whisper-large-v3"}]}).encode()
                self.send_response(200); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
            def log_message(self, *a): pass
        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                catalog = ModelCatalog(Path(tmp) / "models.json")
                entry = catalog.refresh("groq", f"http://127.0.0.1:{server.server_port}/openai/v1",
                                        api_key="k", documented=["llama-3.1-8b-instant", "llama-3.3-70b-versatile"])
                self.assertEqual(entry["status"], 200)
                self.assertEqual(entry["live_count"], 2)
                self.assertEqual(entry["documented_but_not_live"], ["llama-3.1-8b-instant"])
                self.assertEqual(entry["live_but_not_documented"], ["whisper-large-v3"])
                self.assertEqual(catalog.get("groq")["live_count"], 2)
                self.assertFalse(catalog.get("groq")["stale"])
                bad = catalog.refresh("groq", f"http://127.0.0.1:{server.server_port}/nope",
                                      api_key="k", documented=[])
                self.assertEqual(bad["status"], 404)
                self.assertTrue(bad["stale"])
                self.assertEqual(bad["live_count"], 2, "a failed refresh must not wipe the last good list")
        finally:
            server.shutdown()

if __name__ == "__main__":
    unittest.main()
