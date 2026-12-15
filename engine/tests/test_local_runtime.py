"""The local model's contract: pinned artefacts, no key, one server, and honest states.

What these tests hold, and why each one exists:

* A download whose bytes do not hash to the pin is refused, and leaves nothing behind that a
  later run could mistake for the real file.
* A resumed download continues from the `.part` it left and asks the server for the rest.
* An archive member that would write outside the target directory is refused before anything
  is written.
* The local provider is the one row with `keyless` true and no key, and it is `configured`
  only when the model can actually answer - never because something was stored.
* A chat that names no model uses the local one only when the model is already on the machine,
  and a chat that names the local provider is sent to the engine's own address, not to an
  address a shell remembered.
* A model still being prepared says so, in a refusal the person can read, instead of holding
  the request open until the shell gives up.
"""
import http.client
import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from continuum_mcp.http_api import ApiApp, ApiServer
from continuum_mcp.local_runtime import DEFAULT_MODEL, LOCAL_PROVIDER_ID, LocalRuntime
from continuum_mcp.local_runtime.fetch import ArtefactError, download, extract
from continuum_mcp.orchestration import Panel
from continuum_mcp.security import RunLog, PermissionGate
from continuum_mcp.security.keystore import ProviderKeyStore

PROVIDERS = Path(__file__).resolve().parents[1] / "continuum_mcp" / "data" / "providers.json"
PAYLOAD = b"model-bytes-" * 4096


def test_the_weights_path_is_absolute_because_the_child_runs_elsewhere():
    """llama-server is started with its cwd set to its own directory (its DLLs are there).

    A weights path relative to the engine's directory then points at nothing, and the
    server answers "failed to load model from data\\models\\Qwen3-0.6B-Q4_K_M.gguf" about a
    file that is present and matches its pinned sha256. Measured on windows-latest.
    """
    from continuum_mcp.local_runtime.server import server_argv

    argv = server_argv("data/llama/b13269/llama-server.exe", "data/models/Qwen3-0.6B-Q4_K_M.gguf",
                       "qwen3-0.6b-q4_k_m", 8080, 2048, 4, 0, {"enable_thinking": False})
    model = argv[argv.index("-m") + 1]
    assert os.path.isabs(model), model
    assert model.endswith("Qwen3-0.6B-Q4_K_M.gguf")
    assert argv[0].endswith("llama-server.exe")
    assert "--chat-template-kwargs" in argv
    # Without --jinja the server lays the messages out itself and a small model continues
    # the system line instead of answering.
    assert "--jinja" in argv


class RangeServer:
    """A tiny HTTP server that honours Range, so the resume path is exercised for real."""

    def __init__(self, body: bytes):
        self.body = body
        self.ranges = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_a):
                pass

            def do_GET(self):
                start = 0
                header = self.headers.get("Range") or ""
                outer.ranges.append(header)
                if header.startswith("bytes="):
                    start = int(header.split("=")[1].split("-")[0] or 0)
                chunk = outer.body[start:]
                self.send_response(206 if start else 200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk)

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/artefact"

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class FakeRuntime:
    """The engine's view of the local model, without a 378 MiB file or a child process."""

    model_id = DEFAULT_MODEL

    def __init__(self, state="ready", artifacts=True, base_url="http://127.0.0.1:9/v1"):
        self.state = state
        self.artifacts = artifacts
        self.base_url_value = base_url
        self.touched = 0
        self.prepared = 0
        self.ensure_calls = 0
        self.progress = {"received": 40 << 20, "total": 396705472}

    def status(self):
        return {"state": self.state, "model": self.model_id, "base_url": self.base_url_value,
                "progress": dict(self.progress), "error": "", "note": "", "weights_bytes": 396705472}

    def artifacts_ready(self):
        return self.artifacts

    def ensure(self):
        self.ensure_calls += 1
        return self.status()

    def prepare(self, wait=False):
        self.prepared += 1
        return self.status()

    def touch(self):
        self.touched += 1

    def stop(self):
        pass


class FakeCaller:
    def __init__(self, text="إجابة محلية من غير مفتاح"):
        self.seen = []
        self.text = text

    def call(self, *, provider, base_url, model, messages, purpose="", keyless=False, api_key=None):
        self.seen.append({"provider": provider, "base_url": base_url, "model": model,
                          "keyless": keyless, "api_key": api_key, "messages": messages})
        return {"provider": provider, "model": model, "status": 200, "text": self.text,
                "usage": {"total_tokens": 12}}


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_download_that_does_not_match_the_pin_is_refused_and_leaves_nothing(self):
        server = RangeServer(PAYLOAD)
        try:
            dest = self.root / "weights.gguf"
            with self.assertRaises(ArtefactError):
                download(server.url, dest, expected_bytes=len(PAYLOAD),
                         expected_sha256="0" * 64, timeout=10)
        finally:
            server.stop()
        self.assertFalse(dest.exists())
        self.assertFalse(dest.with_suffix(dest.suffix + ".part").exists())

    def test_a_resumed_download_asks_for_the_rest_and_ends_with_the_pinned_hash(self):
        import hashlib
        server = RangeServer(PAYLOAD)
        try:
            dest = self.root / "weights.gguf"
            part = dest.with_suffix(dest.suffix + ".part")
            part.write_bytes(PAYLOAD[:1000])
            download(server.url, dest, expected_bytes=len(PAYLOAD),
                     expected_sha256=hashlib.sha256(PAYLOAD).hexdigest(), timeout=10)
        finally:
            server.stop()
        self.assertEqual(dest.read_bytes(), PAYLOAD)
        self.assertIn("bytes=1000-", server.ranges[0])

    def test_an_archive_member_that_escapes_the_target_is_refused(self):
        archive = self.root / "evil.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("../escape.txt", "x")
        with self.assertRaises(ArtefactError):
            extract(archive, self.root / "out", binary_name="llama-server.exe")
        self.assertFalse((self.root / "escape.txt").exists())


class ProviderRowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.log = RunLog(self.root / "runlog")
        self.gate = PermissionGate(self.root / "grants.json", runlog=self.log)
        self.keys = ProviderKeyStore(self.root / "keys", allow_plaintext=True)
        self.caller = FakeCaller()
        self.runtime = FakeRuntime()

    def tearDown(self):
        self.tmp.cleanup()

    def app(self, runtime=None):
        return ApiApp(providers_path=PROVIDERS, key_store=self.keys, run_log=self.log,
                      permissions=self.gate, panel=Panel(self.caller, self.log, self.root / "runs", self.gate),
                      model_caller=self.caller, local_runtime=runtime)

    def test_the_local_row_is_keyless_and_never_needs_a_stored_key(self):
        rows = self.app(self.runtime).provider_rows()
        local = next(row for row in rows if row["id"] == LOCAL_PROVIDER_ID)
        self.assertTrue(local["keyless"])
        self.assertFalse(local["has_key"])
        self.assertTrue(local["configured"])          # it can answer: the server is up
        self.assertFalse(local["callable"])           # nobody has asked it anything yet
        self.assertEqual(local["default_model"], DEFAULT_MODEL)
        self.assertEqual(local["api_base"], "http://127.0.0.1:9/v1")

    def test_a_local_model_that_is_not_running_is_not_advertised_as_configured(self):
        runtime = FakeRuntime(state="stopped", base_url="")
        local = next(row for row in self.app(runtime).provider_rows() if row["id"] == LOCAL_PROVIDER_ID)
        self.assertFalse(local["configured"])
        self.assertFalse(local["callable"])

    def test_without_a_runtime_the_catalogue_is_exactly_what_it_was(self):
        rows = self.app(None).provider_rows()
        self.assertEqual(len(rows), 446)
        self.assertNotIn(LOCAL_PROVIDER_ID, {row["id"] for row in rows})


class ChatRoutingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.log = RunLog(self.root / "runlog")
        self.gate = PermissionGate(self.root / "grants.json", runlog=self.log)
        self.keys = ProviderKeyStore(self.root / "keys", allow_plaintext=True)
        self.caller = FakeCaller()
        self.runtime = FakeRuntime()
        self.app = ApiApp(providers_path=PROVIDERS, key_store=self.keys, run_log=self.log,
                          permissions=self.gate,
                          panel=Panel(self.caller, self.log, self.root / "runs", self.gate),
                          model_caller=self.caller, local_runtime=self.runtime)
        self.server = ApiServer(self.app, session_path=self.root / "session.json")
        self.info = self.server.start()

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def chat(self, body):
        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=30)
        conn.request("POST", "/v1/chat", body=json.dumps(body),
                     headers={"Authorization": f"Bearer {self.info['token']}",
                              "Content-Type": "application/json"})
        response = conn.getresponse()
        raw = response.read().decode()
        conn.close()
        events = []
        for line in raw.splitlines():
            if line.startswith("data:"):
                try:
                    events.append(json.loads(line[5:].strip()))
                except ValueError:
                    pass
        return response.status, events, raw

    def test_a_chat_with_no_model_named_is_answered_locally_when_the_model_is_here(self):
        code, events, raw = self.chat({"messages": [{"role": "user", "content": "إيه هي الخرسانة المسلحة؟"}]})
        self.assertEqual(code, 200)
        self.assertIn("إجابة محلية", raw)
        seen = self.caller.seen[-1]
        self.assertEqual(seen["provider"], LOCAL_PROVIDER_ID)
        self.assertTrue(seen["keyless"])
        self.assertIsNone(seen["api_key"])
        self.assertEqual(seen["base_url"], "http://127.0.0.1:9/v1")
        self.assertGreaterEqual(self.runtime.touched, 1)

    def test_a_chat_with_no_model_named_falls_to_the_keyless_chain_when_the_model_is_not_here(self):
        # The order was decided on 2026-12-14, after this patch was written: the local model
        # first, then the keyless chain that Amr asked for ("adopt every free provider that
        # needs no key"), and only then a refusal. So a machine with no local model is
        # answered by a keyless provider, not refused with 400 model_required. What still
        # holds is that nothing the person named is swapped and no stored key is spent.
        self.runtime.artifacts = False
        code, events, raw = self.chat({"messages": [{"role": "user", "content": "hello"}]})
        self.assertEqual(code, 200, raw)
        status = [e for e in events if e.get("event") == "status"]
        self.assertTrue(status, "the engine never said which provider answered")
        self.assertTrue(status[0].get("keyless"), "a keyless provider answers when the local one is not here")

    def test_the_local_address_is_the_engines_and_not_one_the_shell_remembered(self):
        code, _events, _raw = self.chat({
            "model": {"provider": LOCAL_PROVIDER_ID, "model": DEFAULT_MODEL,
                      "base_url": "http://127.0.0.1:65000/v1", "keyless": False},
            "messages": [{"role": "user", "content": "مرحبا"}]})
        self.assertEqual(code, 200)
        seen = self.caller.seen[-1]
        self.assertEqual(seen["base_url"], "http://127.0.0.1:9/v1")
        self.assertTrue(seen["keyless"])

    def test_a_model_that_is_still_being_prepared_says_so_instead_of_hanging(self):
        self.runtime.state = "preparing"
        self.runtime.artifacts = False
        code, _events, raw = self.chat({
            "model": {"provider": LOCAL_PROVIDER_ID, "model": DEFAULT_MODEL},
            "messages": [{"role": "user", "content": "مرحبا"}]})
        self.assertEqual(code, 503)
        payload = json.loads(raw)
        self.assertEqual(payload["error"]["code"], "local_model_preparing")
        self.assertIn("40 of 378 MiB", payload["error"]["message"])
        self.assertEqual(self.caller.seen, [])

    def test_a_named_provider_is_never_replaced_by_the_local_one(self):
        self.chat({"model": {"provider": "groq", "model": "llama-3.1-8b-instant", "keyless": True},
                   "messages": [{"role": "user", "content": "hello"}]})
        self.assertEqual(self.caller.seen[-1]["provider"], "groq")

    def test_the_local_state_is_readable_and_preparation_can_be_asked_for(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=10)
        conn.request("GET", "/v1/local", headers={"Authorization": f"Bearer {self.info['token']}"})
        payload = json.loads(conn.getresponse().read().decode())
        conn.close()
        self.assertEqual(payload["local"]["state"], "ready")
        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=10)
        conn.request("POST", "/v1/local/prepare", body="{}",
                     headers={"Authorization": f"Bearer {self.info['token']}",
                              "Content-Type": "application/json"})
        self.assertEqual(conn.getresponse().status, 200)
        conn.close()
        self.assertGreaterEqual(self.runtime.prepared, 1)


class PrepareStateTests(unittest.TestCase):
    def test_preparing_again_does_not_make_a_running_model_look_stopped(self):
        """The app asks /v1/local/prepare while the model is answering; that must not flip the
        row to "stopped" and hide a server that is up."""
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name)
        try:
            runtime = LocalRuntime(models_dir=root / "models", llama_dir=root / "llama", allow_download=False)
            runtime.models_dir.mkdir(parents=True, exist_ok=True)
            with open(runtime.weights_path, "wb") as handle:      # sparse: the exact pinned size
                handle.truncate(int(runtime.spec["bytes"]))
            binary = runtime.llama_dir / "llama-b13269" / "llama-server"
            binary.parent.mkdir(parents=True, exist_ok=True)
            binary.write_bytes(b"")
            runtime._state, runtime._base_url = "ready", "http://127.0.0.1:9/v1"
            status = runtime.prepare(wait=False)
            self.assertEqual(status["state"], "ready")
            self.assertTrue(runtime.ready())
        finally:
            tmp.cleanup()


class ReclaimTests(unittest.TestCase):
    """A server an earlier engine left running is adopted, not started a second time."""

    def test_a_live_server_from_a_previous_run_is_adopted_without_spawning_another(self):
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name)
        health = RangeServer(b"{}")   # answers any GET with 200, which is all /health needs
        try:
            runtime = LocalRuntime(models_dir=root / "models", llama_dir=root / "llama", allow_download=False)
            runtime.runtime_dir.mkdir(parents=True, exist_ok=True)
            runtime.state_path.write_text(json.dumps({"pid": os.getpid(), "port": health.port,
                                                      "base_url": f"http://127.0.0.1:{health.port}/v1",
                                                      "model": DEFAULT_MODEL}), encoding="utf-8")
            adopted = runtime._reclaim()
            self.assertTrue(adopted)
            self.assertEqual(runtime.base_url, f"http://127.0.0.1:{health.port}/v1")
            self.assertTrue(runtime.ready())
            self.assertIsNone(runtime._proc)     # nothing was spawned
        finally:
            health.stop()
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()


def test_the_local_system_prompt_does_not_ask_for_a_brief_answer():
    """A small model answers the last thing it was told, and "باختصار" was the last thing.

    Measured on windows-latest, run 49438242121: asked for a concrete quantity table under
    "أنت مساعد هندسي. أجب بالعربية وباختصار." the 0.6B copied the tail of that line back -
    "بالعربية وباختصار." in 9 tokens - and under five requests that differed only in
    max_tokens, stream and thinking it never once answered. The same question with the same
    sampling and a line that does not ask for brevity came back as a table with rows in it.
    The word goes, and this test keeps it gone: a prompt is not a style preference when the
    model reads it as the shape of its reply.
    """
    from continuum_mcp.local_runtime.manifest import LOCAL_SYSTEM_PROMPT

    assert "باختصار" not in LOCAL_SYSTEM_PROMPT, LOCAL_SYSTEM_PROMPT
    assert "بالعربية" in LOCAL_SYSTEM_PROMPT, LOCAL_SYSTEM_PROMPT
    # One clause, not two: "أنت مساعد هندسي. أجب بالعربية." also came back copied, in 15
    # tokens, in run 49440192471 - the role sentence is what a 0.6B copies. A second
    # sentence in this line is the defect, whatever it says.
    assert LOCAL_SYSTEM_PROMPT.count(".") == 1, LOCAL_SYSTEM_PROMPT
