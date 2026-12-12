from __future__ import annotations

import os

import pytest

import asyncio
import json
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import continuum_mcp.server as server_module
from continuum_mcp.legacy_protocol import MCPServer
from continuum_mcp.knowledge.ingestion import KnowledgeService


class FakePromptMessage:
    def __init__(self, role, content):
        self.role, self.content = role, content


class FakeTextContent:
    def __init__(self, type, text):
        self.type, self.text = type, text


class FakeFastMCP:
    def __init__(self, name, lifespan=None):
        self.name, self.lifespan = name, lifespan
        self.tools, self.resources, self.prompts = {}, {}, {}
    def tool(self, *args, **kwargs):
        def deco(fn):
            self.tools[fn.__name__] = fn
            return fn
        return deco
    def resource(self, uri, **kwargs):
        def deco(fn):
            self.resources[uri] = (fn, kwargs)
            return fn
        return deco
    def prompt(self, *args, **kwargs):
        def deco(fn):
            self.prompts[kwargs.get("name", fn.__name__)] = (fn, kwargs)
            return fn
        return deco
    def run(self, transport="stdio"):
        raise AssertionError("Fake server must not start a transport in unit tests")


class FakeStore:
    def __init__(self):
        self.records = {"continuum_text": [], "continuum_clip": []}
    def upsert(self, collection, records):
        self.records.setdefault(collection, []).extend(records)
    def get_source(self, collection, source_id):
        return [{"record_id": r.record_id, "text": r.text, "metadata": r.metadata}
                for r in self.records.get(collection, []) if r.source_id == source_id]
    def query(self, *args, **kwargs): return []
    def delete(self, *args, **kwargs): pass
    def close(self): pass


class FakeEmbedder:
    model_id = "test-embedder"
    def __init__(self, *args, **kwargs): pass
    def encode(self, chunks): return [[0.1, 0.2] for _ in chunks]


class FakeSession:
    def __init__(self): self.changed = 0
    async def send_resource_list_changed(self): self.changed += 1


class FakeContext:
    def __init__(self, cancel_at=None):
        self.progress = []
        self.session = FakeSession()
        self.cancel_at = cancel_at
    async def report_progress(self, progress, total=None, message=None):
        self.progress.append((progress, total, message))
        if self.cancel_at is not None and progress == self.cancel_at:
            self.cancel_at = None
            raise asyncio.CancelledError()


class Phase4ContractTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "workspace"
        self.root.mkdir()
        self.data = Path(self.temp.name) / "data"
        self.data.mkdir()
        self.stack = []
        fake_types = types.ModuleType("mcp.types")
        fake_types.PromptMessage = FakePromptMessage
        fake_types.TextContent = FakeTextContent
        self.stack.append(patch.dict(sys.modules, {"mcp": types.ModuleType("mcp"), "mcp.types": fake_types}))
        for p in self.stack: p.start()
        self.stack.append(patch.object(server_module, "FastMCP", FakeFastMCP))
        self.stack.append(patch.object(server_module, "Context", FakeContext))
        self.stack.append(patch.object(server_module.settings, "workspace_roots", str(self.root)))
        self.stack.append(patch.object(server_module.settings, "data_dir", self.data))
        # knowledge_ingest is a changing tool and now asks the automation record before it runs.
        # The record lives beside the data dir, not in the real one, and this class turns it on
        # the way the settings surface does.
        self.grants = Path(self.temp.name) / "grants.json"
        self.stack.append(patch.object(server_module.settings, "grants_path", str(self.grants)))
        # One store instance, held here, so the test can prove the ingest reached it.
        self.store = FakeStore()
        store_factory = lambda *_a, **_k: self.store  # noqa: E731 - a stand-in for a function
        self.stack.append(patch("continuum_mcp.vectorstores.factory.create_vector_store", store_factory))
        self.stack.append(patch("continuum_mcp.embeddings.sentence_transformer.SentenceTransformerEmbedder", FakeEmbedder))
        for p in self.stack[1:]: p.start()
        # A patch resolved by dotted name can leave a different module object in sys.modules
        # than the one it patched, and then the server imports the real function: measured as
        # `knowledge()` building a real ChromaVectorStore in the second ingest test of a run.
        # That passed on this machine only because chromadb happens to be installed, and failed
        # on a machine without it. So the fake is installed on the module object the server will
        # actually import, and this setUp fails loudly if it cannot be installed at all.
        import importlib
        factory = importlib.import_module("continuum_mcp.vectorstores.factory")
        if getattr(factory, "create_vector_store", None) is not store_factory:
            reapplied = patch.object(factory, "create_vector_store", store_factory)
            self.stack.append(reapplied)
            reapplied.start()
            factory = importlib.import_module("continuum_mcp.vectorstores.factory")
        if getattr(factory, "create_vector_store", None) is not store_factory:
            raise AssertionError(
                "the fake vector store could not be installed, so this test would have used the "
                "real store and passed for the wrong reason")
        from continuum_mcp.security.permission import PermissionGate

        PermissionGate(self.grants).set_automation(automatic=True, surface="settings")
        self.app = server_module.create_mcp_server()

    def tearDown(self):
        for p in reversed(self.stack):
            try: p.stop()
            except Exception: pass
        self.temp.cleanup()

    def assert_the_fake_store_did_the_work(self):
        """The positive control: a green result must mean the fake answered, not a real backend."""
        self.assertTrue(self.store.records["continuum_text"],
                        "nothing reached the fake store, so a real vector store answered instead")

    async def test_resources_list_exposes_workspace_knowledge_and_aps(self):
        self.assertIn("continuum://workspace/{path}", self.app.resources)
        self.assertIn("continuum://knowledge/{source_id}", self.app.resources)
        self.assertIn("continuum://aps/status", self.app.resources)
        self.assertTrue(all(v[1].get("description") for v in self.app.resources.values()))

    async def test_resource_read_workspace_file_returns_text_and_mime(self):
        (self.root / "drawing.txt").write_text("local drawing notes", encoding="utf-8")
        fn, meta = self.app.resources["continuum://workspace/{path}"]
        self.assertEqual(fn("drawing.txt"), "local drawing notes")
        self.assertEqual(meta.get("mime_type"), "application/octet-stream")

    async def test_resource_read_outside_root_is_rejected(self):
        fn, _ = self.app.resources["continuum://workspace/{path}"]
        with self.assertRaises(Exception): fn("../outside.txt")

    async def test_resource_read_never_touches_network(self):
        (self.root / "offline.txt").write_text("offline", encoding="utf-8")
        fn, _ = self.app.resources["continuum://workspace/{path}"]
        with patch("socket.getaddrinfo", side_effect=AssertionError("network/DNS access")):
            self.assertEqual(fn("offline.txt"), "offline")

    async def test_prompts_list_exposes_three_templates_with_arguments(self):
        self.assertEqual(set(self.app.prompts), {"ask-knowledge", "review-drawing", "safe-web-brief"})
        self.assertTrue(all(v[1].get("description") for v in self.app.prompts.values()))
        self.assertEqual(list(self.app.prompts["ask-knowledge"][0].__annotations__), ["question", "top_k", "return"])

    async def test_prompt_get_returns_messages_without_side_effects(self):
        before = (self.root / "prompt-side-effect.txt").exists()
        fn, _ = self.app.prompts["ask-knowledge"]
        # FastMCP wraps a returned str into one user message; returning mcp.types.PromptMessage
        # made the SDK deliver a JSON envelope instead of the instruction text.
        text = fn("What is indexed?", 3)
        self.assertIsInstance(text, str)
        self.assertIn("local knowledge", text)
        self.assertEqual((self.root / "prompt-side-effect.txt").exists(), before)

    async def test_discover_returns_category_per_tool(self):
        response = MCPServer()._discover({"include_categories": True})
        payload = json.loads(response["content"][0]["text"])
        self.assertEqual(payload["tool_categories"], [
            {"name": "ping", "category": "core"},
            {"name": "discover", "category": "core"},
            {"name": "aps_auth_status", "category": "aps"},
        ])
        self.assertTrue(all("category" in tool for tool in payload["tools"]))

    async def test_progress_notifications_emitted_during_ingest(self):
        (self.root / "notes.txt").write_text("one local source with enough words to chunk", encoding="utf-8")
        ctx = FakeContext()
        result = await self.app.tools["knowledge_ingest"]("notes.txt", ctx)
        self.assertGreaterEqual(len(ctx.progress), 3)
        self.assertGreater(result["chunks_indexed"], 0)
        self.assert_the_fake_store_did_the_work()

    async def test_cancellation_stops_ingest_without_partial_chunks(self):
        store = FakeStore()
        service = KnowledgeService(store, FakeEmbedder(), data_dir=self.data)
        source = self.root / "cancel.txt"
        source.write_text("cancel this source", encoding="utf-8")
        checks = {"count": 0}
        def cancel_after_embedding():
            checks["count"] += 1
            return checks["count"] >= 4
        with self.assertRaises(InterruptedError):
            service.ingest_file(source, cancelled=cancel_after_embedding)
        self.assertEqual(store.records["continuum_text"], [])

    async def test_resource_change_notification_sent_after_ingest(self):
        (self.root / "changed.txt").write_text("new local content", encoding="utf-8")
        ctx = FakeContext()
        await self.app.tools["knowledge_ingest"]("changed.txt", ctx)
        self.assertEqual(ctx.session.changed, 1)
        self.assert_the_fake_store_did_the_work()

    async def test_legacy_stdio_still_serves_three_tools_unchanged(self):
        app = MCPServer()
        names = [entry[0]["name"] for entry in app._tools.values()]
        self.assertEqual(names, ["ping", "discover", "aps_auth_status"])

    @pytest.mark.skipif(
        os.environ.get("CONTINUUM_FULL") != "1",
        reason="a local gate before a merge, not a test: it runs the whole suite "
               "again as a subprocess, and CI already runs that suite. Set "
               "CONTINUUM_FULL=1 to run it by hand.",
    )
    async def test_full_suite_no_regressions(self):
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run([sys.executable, "-m", "pytest", "-q", "--ignore=tests/test_phase4_contracts.py",
                                 "--ignore=tests/test_phase4_fetch_security.py"], cwd=root,
                                capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(result.stdout, r"\b\d+ passed\b")
        self.assertNotIn("failed", result.stdout)
