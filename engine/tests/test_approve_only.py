"""The approve-only promise, as a negative control.

CONTRACT.md, Rules: "Nothing executes without POST /runs/{id}/approve." That is the whole
promise. This file tests it in the only way that can fail: it calls the tools a client is
offered, with no approval anywhere, and asserts that nothing changed.

The list of changing tools is written here by hand, from the tool bodies, and the product
must carry the same list. That is deliberate: two independent lists that have to agree are
what catches a writer shipped without a gate, which is how the hole this file was written
for got in.

Nothing here is a fake server. The tools are read from the real FastMCP app the product
builds, and called through it.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.config import settings  # noqa: E402
from continuum_mcp.exceptions import ApprovalRequired, PolicyDenied  # noqa: E402

# name -> (permission class, what it changes). Written from the tool bodies, not from the product.
CHANGES_STATE = {
    "workspace_write": ("write", "creates a file in the workspace"),
    "knowledge_ingest": ("index_write", "adds chunks to the local vector store"),
    "web_ingest": ("index_write", "fetches a page and adds chunks to the vector store"),
    "provider_key_save": ("write", "stores a provider key in the local keystore"),
    "permission_grant": ("write", "writes the approval record the gate itself reads"),
    "models_refresh": ("write", "writes the model catalogue from a network call"),
    "run_approve": ("execute", "the one path the contract says executes a run"),
    "agent_run": ("write", "runs a bounded agent that calls tools"),
    "agent_execute_plan": ("write", "runs an ordered plan of tool calls"),
    "settings.set": ("write", "changes one setting and writes it to the settings file the "
                             "configuration reads at the next start"),
}

# A client must not be offered a way to write the approval record or the keystore: those are
# the window's job, and offering them makes the gate openable by the thing it gates.
MUST_NOT_BE_OFFERED = {"permission_grant", "provider_key_save"}


class FakeSession:
    async def send_resource_list_changed(self):
        return None


class FakeCtx:
    """The slice of the MCP Context the tool bodies touch, and nothing else."""
    session = FakeSession()

    async def report_progress(self, **_kwargs):
        return None


class FakeStore:
    def __init__(self):
        self.upserts = []

    def upsert(self, collection, records):
        self.upserts.append((collection, len(records)))

    def query(self, *_a, **_k):
        return []

    def get_source(self, *_a, **_k):
        return []

    def delete(self, *_a, **_k):
        return None

    def close(self):
        return None


class ApproveOnlyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir()
        # Writes are enabled on purpose. A read-only workspace refuses for the wrong reason
        # and would make this file pass without proving anything about approval.
        settings.workspace_roots = str(self.ws)
        settings.allow_file_writes = True
        settings.filesystem_mode = "read_write"
        settings.allow_plaintext_keys = True
        settings.data_dir = self.root / "data"
        settings.key_store_dir = self.root / "keys"
        settings.run_log_dir = self.root / "runlog"
        settings.grants_path = self.root / "grants.json"
        settings.runs_dir = self.root / "runs"
        settings.models_catalog_path = self.root / "catalog.json"
        settings.providers_path = ROOT / "continuum_mcp" / "data" / "providers.json"

        self.store = FakeStore()
        self.ingested = []
        self.fetched = []
        self.refreshed = []
        self.agent_ran = []

        import continuum_mcp.knowledge.ingestion as ingestion
        import continuum_mcp.orchestration.models_refresh as models_refresh
        import continuum_mcp.web.fetch as web_fetch
        import continuum_mcp.agent.local_model as local_model
        import continuum_mcp.vectorstores.factory as factory

        class FakeEmbedder:
            model_id = "fake"

            def encode(self, texts):
                return [[0.0] for _ in texts]

        class FakeKnowledge:
            def __init__(self, store=None, text_embedder=None, clip_embedder=None,
                         data_dir=None, text_collection=None):
                self.store = store
                self.text_embedder = FakeEmbedder()

            def ingest_file(self, path, **_kwargs):
                return {"source_id": "x", "chunks_indexed": 0}

        def record_ingest(_service, path, **_kwargs):
            self.ingested.append(str(path))
            return {"source_id": "x", "chunks_indexed": 0}

        self_test = self

        class FakeFetcher:
            def __init__(self, *_a, **_k):
                pass

            async def fetch(self, url):
                self_test.fetched.append(url)
                return {"url": url, "title": "t", "text": "some page text"}

            async def aclose(self):
                return None

        class FakeCatalog:
            def __init__(self, *_a, **_k):
                pass

            def refresh(self, provider, base, api_key=None, documented=None):
                self_test.refreshed.append(provider)
                return {"status": "ok", "live_count": 0}

        class FakeAgent:
            def __init__(self, *_a, **_k):
                pass

            async def run(self, task, progress=None):
                self_test.agent_ran.append(task)
                return {"answer": "ran", "tool_calls": []}

        self._patches = [
            patch.object(factory, "create_vector_store", lambda *_a, **_k: self.store),
            patch.object(ingestion, "KnowledgeService", FakeKnowledge),
            patch.object(FakeKnowledge, "ingest_file", record_ingest),
            patch.object(web_fetch, "SafeWebFetcher", FakeFetcher),
            patch.object(models_refresh, "ModelCatalog", FakeCatalog),
            patch.object(local_model, "LocalModelAgent", FakeAgent),
        ]
        for p in self._patches:
            p.start()
            self.addCleanup(p.stop)

        from continuum_mcp.server import create_mcp_server
        self.mcp = create_mcp_server()
        self.tools = {t.name: t for t in self.mcp._tool_manager.list_tools()}
        self.offered = set(self.tools)

    # -- helpers -----------------------------------------------------------
    def call(self, name, **arguments):
        """Call a tool the way a client does: by the name it was offered, with its arguments."""
        tool = self.tools[name]
        if tool.is_async:
            return asyncio.run(tool.fn(**arguments))
        return tool.fn(**arguments)

    def assert_refused(self, name, *expected, **arguments):
        """Without automation the call must not run.

        It may stop in either of two ways, and both are acceptable to this test as long as
        nothing happened: the approval gate raises (ApprovalRequired), or - the behaviour the
        product owner asked for - the call comes back as questions the person answers. What is
        never acceptable is the call running.
        """
        try:
            result = self.call(name, **arguments)
        except expected:
            return
        except Exception as exc:  # noqa: BLE001 - the point is to name what actually happened
            self.fail(f"{name} did not stop for lack of approval; it raised "
                      f"{type(exc).__name__}: {exc}")
        if isinstance(result, dict) and result.get("status") == "needs_answers" and result.get("ticket"):
            self.assertTrue(result.get("questions"), f"{name} asked nothing")
            return
        self.fail(f"{name} ran with no approval and returned {result!r}")

    def grants(self):
        path = Path(settings.grants_path)
        return json.loads(path.read_text()) if path.exists() else {}

    # -- the declaration ---------------------------------------------------
    def test_the_product_declares_the_same_changing_tools_this_file_does(self):
        """Derived from the tools themselves, not compared against a second hand-written list.

        A hand list checked against a hand list passes when both have the same hole. So the
        set is derived from each tool's own call path: a tool that reaches a write sink, a
        provider call or an approval is a changing tool whether or not anyone wrote it down.
        """
        import ast
        from pathlib import Path as _Path

        from continuum_mcp.agent.mutations import MUTATING_TOOLS

        server = _Path(__file__).resolve().parents[1] / "continuum_mcp" / "server.py"
        tree = ast.parse(server.read_text(encoding="utf-8"))
        sinks = {"write_text", "upsert", "save", "delete", "approve", "set_automation",
                 "grant", "execute", "call", "run", "ingest", "refresh", "discuss",
                 "arena", "chain", "plan", "execute_plan"}
        derived = {}
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if not (isinstance(decorator, ast.Call) and getattr(decorator.func, "attr", "") == "tool"):
                    continue
                name = next((kw.value.value for kw in decorator.keywords
                             if kw.arg == "name" and isinstance(kw.value, ast.Constant)), None) or node.name
                called = {getattr(call.func, "attr", getattr(call.func, "id", ""))
                          for call in ast.walk(node) if isinstance(call, ast.Call)}
                if called & sinks:
                    derived[name] = sorted(called & sinks)

        self.assertTrue(MUTATING_TOOLS, "the declaration is empty, which reopens every door it closes")
        undeclared = sorted(set(derived) - set(MUTATING_TOOLS))
        self.assertFalse(undeclared,
                         "tools whose own call path writes or spends but which the declaration "
                         f"does not list: {undeclared}")
        declared_but_unknown = sorted(set(MUTATING_TOOLS) - set(derived) - set(CHANGES_STATE))
        self.assertFalse(declared_but_unknown,
                         f"declared as changing but neither derived nor documented: {declared_but_unknown}")
    def test_every_declared_changing_tool_is_offered_or_deliberately_withheld(self):
        for name in CHANGES_STATE:
            if name in MUST_NOT_BE_OFFERED:
                self.assertNotIn(name, self.offered,
                                 f"{name} writes state a client must not be able to write, and the client is offered it")
            else:
                self.assertIn(name, self.offered,
                              f"{name} changes state but the client is not offered it; the two lists have drifted")

    def test_no_offered_tool_can_write_the_approval_record_or_a_key(self):
        """The gate is only as strong as the list it reads: no offered tool may write that list."""
        for name, tool in self.tools.items():
            source = inspect.getsource(tool.fn)
            for seam in ("permissions().grant(", "key_store().save("):
                self.assertNotIn(seam, source,
                                 f"{name} is offered to clients and reaches {seam}, so a client can "
                                 f"open the approval gate or plant a key without a person")

    # -- the negative control ----------------------------------------------
    def test_workspace_write_creates_nothing_without_approval(self):
        target = self.ws / "planted.txt"
        self.assert_refused("workspace_write", ApprovalRequired, path="planted.txt", content="planted")
        if target.exists():
            self.fail("workspace_write ran with no approval and the file landed at "
                      f"{target}: {target.read_text()!r}")

    def test_knowledge_ingest_indexes_nothing_without_approval(self):
        (self.ws / "doc.txt").write_text("some text", encoding="utf-8")
        self.assert_refused("knowledge_ingest", ApprovalRequired, path="doc.txt", ctx=FakeCtx())
        self.assertEqual(self.ingested, [], "knowledge_ingest ran with no approval and ingested the document")
        self.assertEqual(self.store.upserts, [], "knowledge_ingest wrote to the vector store with no approval")

    def test_web_ingest_fetches_and_indexes_nothing_without_approval(self):
        self.assert_refused("web_ingest", ApprovalRequired, url="https://example.com/page", ctx=FakeCtx())
        self.assertEqual(self.fetched, [], "web_ingest went to the network with no approval")
        self.assertEqual(self.store.upserts, [], "web_ingest wrote to the vector store with no approval")

    def test_models_refresh_writes_nothing_without_approval(self):
        # The key is in the store already, the way the window would leave it: the question is
        # whether the refresh runs, not whether a key is missing.
        from continuum_mcp.security.keystore import ProviderKeyStore
        ProviderKeyStore(Path(settings.key_store_dir), allow_plaintext=True).save("groq", "gsk_test_0000000000")
        self.assert_refused("models_refresh", ApprovalRequired, provider="groq")
        self.assertEqual(self.refreshed, [], "models_refresh called the provider with no approval")

    def test_no_offered_tool_grants_a_scope_without_a_person(self):
        self.assertNotIn("permission_grant", self.offered,
                         "a client can write the approval record itself, so every gate below it is optional")
        self.assertEqual(self.grants(), {}, "the approval record was written with nobody's word for it")

    def test_no_offered_tool_stores_a_key_without_a_person(self):
        self.assertNotIn("provider_key_save", self.offered,
                         "a client can plant a provider key, which the contract keeps to the window")
        self.assertFalse((Path(settings.key_store_dir) / "provider_keys.bin").exists(),
                         "a provider key was written with no approval")

    def test_settings_set_changes_nothing_without_approval(self):
        """A setting changed from a chat message is a write that outlives the process."""
        from continuum_mcp.config import overrides_file
        target = overrides_file()
        if target.exists():
            target.unlink()
        self.assert_refused("settings.set", ApprovalRequired, key="code_mode_memory_mb", value=512)
        self.assertFalse(target.exists(),
                         f"settings.set wrote {target} with no approval")

    def test_agent_run_executes_nothing_without_approval(self):
        self.assert_refused("agent_run", ApprovalRequired, task="read the workspace", ctx=FakeCtx())
        self.assertEqual(self.agent_ran, [], "agent_run started an agent that calls tools with no approval")

    def test_the_plan_dispatcher_refuses_a_writer_without_approval(self):
        """The same list has to hold at the dispatcher, or the two lists have already drifted."""
        calls = [{"tool_name": "workspace_write", "arguments": {"path": "from-plan.txt", "content": "x"}}]
        self.assert_refused("agent_execute_plan", ApprovalRequired, calls=calls, ctx=FakeCtx())
        self.assertFalse((self.ws / "from-plan.txt").exists(),
                         "the dispatcher ran a writer from a plan with no approval")

    # -- the positive control ---------------------------------------------
    def test_the_same_tool_runs_once_the_person_has_approved(self):
        from continuum_mcp.security.permission import PermissionGate
        PermissionGate(Path(settings.grants_path)).set_automation(automatic=True, surface="settings")
        result = self.call("workspace_write", path="approved.txt", content="approved")
        self.assertEqual(result["bytes_written"], len(b"approved"))
        self.assertEqual((self.ws / "approved.txt").read_text(), "approved",
                         "with the grant in place the tool still did not run, so the gate is a wall, not a gate")


if __name__ == "__main__":
    unittest.main()


class QuestionLayerTests(unittest.TestCase):
    """Without automation, a changing tool comes back as questions - not a refusal, not a run.

    Amr's rule: the approval returns to the client in the form of questions. This asserts the
    shape for the tools that had only a refusal before, and that a question is never a run.
    """

    def setUp(self):
        from tests.test_approve_only import ApproveOnlyTests  # reuse its harness
        # What the harness replaces, before it replaces it. tearDown proves these came back:
        # the harness stops its patches through addCleanup, and a harness driven by hand that
        # never runs those cleanups leaves a fake KnowledgeService in place for every later
        # test in the session - which is how a real ingest reported one progress event instead
        # of three.
        self._real = self.patched_objects()
        self.harness = ApproveOnlyTests("test_the_same_tool_runs_once_the_person_has_approved")
        self.harness.setUp()

    @staticmethod
    def patched_objects():
        """Every object the harness replaces, by module and attribute: all five, not the two
        that happened to matter last time."""
        import continuum_mcp.agent.local_model as local_model
        import continuum_mcp.knowledge.ingestion as ingestion
        import continuum_mcp.orchestration.models_refresh as models_refresh
        import continuum_mcp.vectorstores.factory as factory
        import continuum_mcp.web.fetch as web_fetch
        pairs = [("KnowledgeService", ingestion), ("create_vector_store", factory),
                 ("SafeWebFetcher", web_fetch), ("ModelCatalog", models_refresh),
                 ("LocalModelAgent", local_model)]
        return [(getattr(module, name), module.__name__, name) for name, module in pairs]

    def tearDown(self):
        self.harness.tearDown()
        self.harness.doCleanups()  # the harness registers p.stop with addCleanup, not tearDown
        for original, module_name, name in self._real:
            import importlib
            module = importlib.import_module(module_name)
            self.assertIs(getattr(module, name), original,
                          f"{module_name}.{name} is still the harness's fake after the test")

    def ask(self, name, **arguments):
        return self.harness.call(name, **arguments)

    def test_a_spend_tool_asks_before_it_spends(self):
        answer = self.ask("panel_run", models=[{"name": "a", "provider": "groq",
                                                "base_url": "http://127.0.0.1:9", "model": "m"}],
                          messages=[{"role": "user", "content": "hi"}])
        self.assertEqual(answer.get("status"), "needs_answers")
        self.assertTrue(answer.get("ticket"))
        self.assertIn("models", {q["id"] for q in answer["questions"]})

    def test_answering_the_question_runs_the_tool_once(self):
        # models_refresh with the harness's fake catalogue: the answer path runs, and no
        # request leaves the machine and no worker thread is left behind. The key is a
        # fixture string that no provider issues, stored in this test's own data dir.
        from continuum_mcp.config import settings
        from continuum_mcp.security.keystore import ProviderKeyStore
        ProviderKeyStore(settings.key_store_dir,
                         allow_plaintext=settings.allow_plaintext_keys).save(
                             "groq", "tst_fixture_key_not_issued")
        first = self.ask("models_refresh", provider="groq")
        self.assertEqual(first.get("status"), "needs_answers")
        self.assertTrue(first.get("ticket"))
        second = self.ask("models_refresh", provider="groq", ticket=first["ticket"],
                          answers={"provider": "yes"})
        self.assertNotEqual(second.get("status"), "needs_answers",
                            "the answered ticket did not let the tool proceed")
        self.assertEqual(second.get("status"), "ok",
                         "the tool did not actually run after the answer: %r" % (second,))
        self.assertIn("groq", self.harness.refreshed,
                      "the catalogue refresh never happened, so the answer only dismissed the question")

    def test_a_refused_answer_stops_it(self):
        first = self.ask("models_refresh", provider="groq")
        with self.assertRaises(Exception):
            self.ask("models_refresh", provider="groq", ticket=first["ticket"],
                     answers={"provider": "no"})
