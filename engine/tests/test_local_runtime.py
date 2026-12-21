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
import time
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
        self.models_dir = Path(tempfile.mkdtemp()) / "models"
        self.spec = {"display": "Qwen3 0.6B", "params": "0.6B", "bytes": 396705472,
                     "file": "Qwen3-0.6B-Q4_K_M.gguf", "url": "https://example.invalid/w.gguf"}
        self.weights_path = self.models_dir / self.spec["file"]

    def available(self):
        return [{"id": self.model_id, "tier": "amateur", "tier_ar": "مبتدئ", "tier_en": "Amateur",
                 "display": self.spec["display"], "params": self.spec["params"], "quant": "Q4_K_M",
                 "bytes": self.spec["bytes"], "mib": 378, "downloaded": self.artifacts,
                 "selected": True, "measured": {}, "note": ""}]

    def select(self, model_id):
        self.model_id = model_id
        return self.status()

    def cancel(self):
        self.state = "absent"
        return self.status()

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

    def test_a_chat_with_no_model_named_takes_a_keyless_provider_before_the_local_model(self):
        """The order, in the direction that changed: stored key, then keyless, then local.

        The order was decided on 2026-12-20 (Amr: "شوف أي أذكى حل وطبقه لكل القرارات"). A
        keyless provider that can answer is tried before the local model, because it answers
        better and costs nothing; the local model is what is left when nothing else can. This
        test holds the first half, and the one below holds the second.
        """
        code, events, raw = self.chat({"messages": [{"role": "user", "content": "إيه هي الخرسانة المسلحة؟"}]})
        self.assertEqual(code, 200, raw)
        seen = self.caller.seen[0]
        self.assertNotEqual(seen["provider"], LOCAL_PROVIDER_ID, seen)
        self.assertTrue(seen["keyless"], seen)
        self.assertIsNone(seen["api_key"], seen)
        # Nothing the person named is swapped and no stored key is spent on the way there.
        self.assertFalse([s for s in self.caller.seen if s["api_key"]], self.caller.seen)

    def test_a_chat_with_no_model_named_answers_locally_when_no_provider_can(self):
        """The other direction: every provider refuses, and the local model is the answer.

        Without this half, the order above could silently become "no local model at all" and
        both tests would still pass.
        """
        from continuum_mcp.http_api import ModelCallError

        caller = self.caller

        class OnlyLocal(FakeCaller):
            def call(self, *, provider, base_url, model, messages, purpose="", keyless=False,
                     api_key=None):
                if provider != LOCAL_PROVIDER_ID:
                    raise ModelCallError(f"{provider}/{model} refused")
                return FakeCaller.call(self, provider=provider, base_url=base_url, model=model,
                                       messages=messages, purpose=purpose, keyless=keyless,
                                       api_key=api_key)

        local = OnlyLocal()
        self.app.model_caller = local
        self.app.panel.caller = local
        code, events, raw = self.chat({"messages": [{"role": "user", "content": "إيه هي الخرسانة المسلحة؟"}]})
        self.assertEqual(code, 200, raw)
        self.assertIn("إجابة محلية", raw)
        seen = local.seen[-1]
        self.assertEqual(seen["provider"], LOCAL_PROVIDER_ID)
        self.assertEqual(seen["base_url"], "http://127.0.0.1:9/v1")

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


def test_the_local_system_prompt_says_what_the_application_is_and_fits_its_cap():
    """The block's properties, not its text.

    Comparing the sentence word for word made this test fail every time the block grew, and
    the failure said nothing about whether the block still worked. What is held here is what
    a small model needs from it: it is short enough to fit the cap, it is not empty, it names
    the tabs and the tools that exist, and it ends on the language rule. A tenth tab or a
    shorter sentence is a change this test allows; a block that names a tool nobody ships, or
    one that grew past the cap, is a change it catches.

    One open question stays on the record rather than in an assertion: the line measured on
    windows-latest (runs 49438242121 and 49440192471) was "أجب بالعربية." with "باختصار"
    measured out, and the shipped block ends "أجب بالعربية وباختصار." - whether the brevity
    word helps or hurts at 0.6B has not been re-measured since. The tail rule is asserted;
    the word itself is a question for a measurement, not for a test to settle.
    """
    import re

    from continuum_mcp.local_runtime.manifest import LOCAL_SYSTEM_PROMPT, SYSTEM_BLOCK_MAX_CHARS

    block = LOCAL_SYSTEM_PROMPT

    # Short enough for a small model's context, and long enough to have said something.
    assert 150 <= len(block) <= SYSTEM_BLOCK_MAX_CHARS, len(block)

    # Every tab the application has, by the name the rail shows.
    for tab in ("المحادثة", "مساحة العمل", "النواة", "التقارير", "المفاتيح", "الساحة",
                "السجل", "الإعدادات", "حول"):
        assert tab in block, tab

    # The three drawing tools, and no tool name that is not one of them.
    for tool in ("geometry_to_model", "model_to_dxf", "model_verify"):
        assert tool in block, tool
    named = set(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", block))
    assert named <= {"geometry_to_model", "model_to_dxf", "model_verify"}, named

    # The last line is the language rule, in the language the person reads.
    tail = block.rstrip().splitlines()[-1]
    assert "أجب بالعربية" in tail, tail


class TierChoiceTests(unittest.TestCase):
    """The picker is the manifest's own list, not a copy of it kept in a screen.

    What these hold: every pinned tier appears with its real size and its measured numbers,
    a choice survives a restart, and choosing a tier moves the runtime onto that tier's own
    weights - it never keeps answering from the file that was there before.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_picker_lists_every_pinned_tier_with_its_cost_and_what_is_on_disk(self):
        from continuum_mcp.local_runtime.manifest import model_rows

        models = self.root / "models"
        models.mkdir()
        with open(models / "Qwen3-0.6B-Q4_K_M.gguf", "wb") as handle:
            handle.truncate(396705472)          # the pinned size, without writing 378 MiB
        rows = model_rows(models, DEFAULT_MODEL)
        self.assertEqual([row["id"] for row in rows], ["qwen3-0.6b-q4_k_m", "qwen3-1.7b-q4_k_m"])
        amateur, professional = rows
        self.assertEqual((amateur["tier"], amateur["tier_ar"], amateur["tier_en"]),
                         ("amateur", "مبتدئ", "Amateur"))
        self.assertEqual((professional["tier"], professional["tier_en"]),
                         ("professional", "Professional"))
        self.assertEqual((amateur["mib"], professional["mib"]), (378, 1056))
        self.assertTrue(amateur["downloaded"])
        self.assertFalse(professional["downloaded"])
        self.assertTrue(amateur["selected"])
        self.assertFalse(professional["selected"])
        # The numbers a person decides with travel with the row, and they are the measured
        # ones from the manifest - the bigger model is slower and better at Arabic.
        # The number a person decides with is the session's, not a short request's: 2062 MiB
        # measured inside a real session, with the 1798 short-request figure kept beside it and
        # named, so neither can be read as the other.
        self.assertEqual(professional["measured"]["peak_rss_mib"], 2062)
        self.assertEqual(professional["measured"]["peak_rss_short_request_mib"], 1798)
        self.assertGreater(professional["measured"]["arabic_quality_5"],
                           amateur["measured"]["arabic_quality_5"])

    def test_the_chosen_tier_is_remembered_and_a_bad_choice_falls_back_to_the_default(self):
        from continuum_mcp.local_runtime.server import choice_path, read_choice, write_choice

        models = self.root / "models"
        self.assertEqual(read_choice(models), DEFAULT_MODEL)      # nothing chosen yet
        write_choice(models, "qwen3-1.7b-q4_k_m")
        self.assertEqual(read_choice(models), "qwen3-1.7b-q4_k_m")
        choice_path(models).write_text('{"model": "not-a-pinned-model"}', encoding="utf-8")
        self.assertEqual(read_choice(models), DEFAULT_MODEL)
        choice_path(models).write_text("{not json", encoding="utf-8")
        self.assertEqual(read_choice(models), DEFAULT_MODEL)

    def test_selecting_a_tier_moves_the_runtime_to_that_tiers_own_weights(self):
        runtime = LocalRuntime(models_dir=self.root / "models", llama_dir=self.root / "llama",
                               allow_download=False)
        runtime.models_dir.mkdir(parents=True, exist_ok=True)
        with open(runtime.models_dir / "Qwen3-1.7B-Q4_K_M.gguf", "wb") as handle:
            handle.truncate(1107409472)
        runtime._state, runtime._base_url = "ready", "http://127.0.0.1:9/v1"
        status = runtime.select("qwen3-1.7b-q4_k_m")
        self.assertEqual(status["model"], "qwen3-1.7b-q4_k_m")
        self.assertEqual(status["weights_bytes"], 1107409472)
        self.assertTrue(status["weights_path"].endswith("Qwen3-1.7B-Q4_K_M.gguf"))
        self.assertEqual(status["base_url"], "")        # no server is answering for the new tier
        self.assertEqual(status["state"], "stopped")    # on disk, not running
        selected = [row["id"] for row in status["models"] if row["selected"]]
        self.assertEqual(selected, ["qwen3-1.7b-q4_k_m"])

    def test_a_tier_that_is_not_on_the_machine_is_absent_and_says_it_downloads_when_chosen(self):
        runtime = LocalRuntime(models_dir=self.root / "models", llama_dir=self.root / "llama",
                               allow_download=False)
        status = runtime.select("qwen3-1.7b-q4_k_m")
        self.assertEqual(status["state"], "absent")
        self.assertFalse(status["weights_present"])
        self.assertIn("بيتحمّل لما تختاره", status["note"])   # the card prints this line as it is

    def test_a_download_in_flight_is_not_abandoned_by_a_selection(self):
        runtime = LocalRuntime(models_dir=self.root / "models", llama_dir=self.root / "llama",
                               allow_download=False)
        runtime._state = "preparing"
        with self.assertRaises(RuntimeError):
            runtime.select("qwen3-1.7b-q4_k_m")
        self.assertEqual(runtime.model_id, DEFAULT_MODEL)


class LocalSelectionApiTests(unittest.TestCase):
    """`POST /v1/local/select` is the one call the picker makes.

    It must change the model, write the choice down, and refuse what it cannot do with a
    sentence and a code - never a 500 and never a silent switch.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.log = RunLog(self.root / "runlog")
        self.gate = PermissionGate(self.root / "grants.json", runlog=self.log)
        self.keys = ProviderKeyStore(self.root / "keys", allow_plaintext=True)
        self.caller = FakeCaller()
        self.runtime = LocalRuntime(models_dir=self.root / "models", llama_dir=self.root / "llama",
                                    allow_download=False)
        self.app = ApiApp(providers_path=PROVIDERS, key_store=self.keys, run_log=self.log,
                          permissions=self.gate,
                          panel=Panel(self.caller, self.log, self.root / "runs", self.gate),
                          model_caller=self.caller, local_runtime=self.runtime)
        self.server = ApiServer(self.app, session_path=self.root / "session.json")
        self.info = self.server.start()

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def post(self, path, body):
        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=10)
        conn.request("POST", path, body=json.dumps(body),
                     headers={"Authorization": f"Bearer {self.info['token']}",
                              "Content-Type": "application/json"})
        response = conn.getresponse()
        raw = response.read().decode()
        conn.close()
        return response.status, json.loads(raw)

    def get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.info["port"], timeout=10)
        conn.request("GET", path, headers={"Authorization": f"Bearer {self.info['token']}"})
        response = conn.getresponse()
        raw = response.read().decode()
        conn.close()
        return response.status, json.loads(raw)

    def test_the_picker_can_choose_a_tier_and_the_choice_is_written_down(self):
        from continuum_mcp.local_runtime.server import read_choice

        code, payload = self.post("/v1/local/select", {"model": "qwen3-1.7b-q4_k_m"})
        self.assertEqual(code, 200, payload)
        self.assertEqual(payload["local"]["model"], "qwen3-1.7b-q4_k_m")
        self.assertEqual(read_choice(self.runtime.models_dir), "qwen3-1.7b-q4_k_m")
        code, listing = self.get("/v1/local")
        self.assertEqual(code, 200)
        self.assertEqual([row["id"] for row in listing["local"]["models"] if row["selected"]],
                         ["qwen3-1.7b-q4_k_m"])

    def test_a_model_that_is_not_pinned_is_refused_with_the_ones_that_are(self):
        code, payload = self.post("/v1/local/select", {"model": "llama-4-400b"})
        self.assertEqual(code, 400)
        self.assertEqual(payload["error"]["code"], "unknown_local_model")
        self.assertIn("qwen3-0.6b-q4_k_m", payload["error"]["message"])
        self.assertEqual(self.runtime.model_id, DEFAULT_MODEL)

    def test_selecting_while_a_download_runs_says_so_instead_of_a_500(self):
        self.runtime._state = "preparing"
        code, payload = self.post("/v1/local/select", {"model": "qwen3-1.7b-q4_k_m"})
        self.assertEqual(code, 409)
        self.assertEqual(payload["error"]["code"], "local_model_busy")

    def test_the_row_can_stop_what_it_started(self):
        code, payload = self.post("/v1/local/cancel", {})
        self.assertEqual(code, 200, payload)
        self.assertEqual(payload["local"]["state"], "absent")

    def test_the_local_model_link_reports_the_pinned_size_and_not_4b(self):
        code, payload = self.get("/v1/local-model")
        self.assertEqual(code, 200)
        self.assertEqual(payload["params"], "0.6B")
        self.assertEqual(payload["model"], DEFAULT_MODEL)
        self.assertEqual(payload["state"], "not_downloaded")
        self.assertEqual([row["id"] for row in payload["models"]],
                         ["qwen3-0.6b-q4_k_m", "qwen3-1.7b-q4_k_m"])


class CancelTests(unittest.TestCase):
    """Stopping a download is a control, not a hope.

    The row must be able to stop what it started, and leave nothing half-written behind that
    a later run could mistake for the pinned file.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _runtime_with_a_slow_download(self):
        from continuum_mcp.local_runtime import server as runtime_module

        binary = self.root / "llama" / "llama-server"
        binary.parent.mkdir(parents=True, exist_ok=True)
        binary.write_bytes(b"")
        runtime = LocalRuntime(models_dir=self.root / "models", llama_dir=self.root / "llama",
                               binary=str(binary), allow_download=True)
        started = threading.Event()
        original = runtime_module.download

        def slow_download(url, dest, *, expected_bytes, expected_sha256, progress=None, timeout=60.0):
            dest = Path(dest)
            dest.parent.mkdir(parents=True, exist_ok=True)
            part = dest.with_suffix(dest.suffix + ".part")
            with open(part, "wb") as handle:
                handle.write(b"0" * 4096)
            started.set()
            for step in range(1, 600):
                if progress is not None:
                    progress(step * 4096, expected_bytes)   # raises once the person cancels
                time.sleep(0.01)
            return dest

        runtime_module.download = slow_download
        return runtime, started, original

    def test_a_download_the_person_cancels_leaves_no_partial_file_and_no_chosen_state(self):
        from continuum_mcp.local_runtime import server as runtime_module

        runtime, started, original = self._runtime_with_a_slow_download()
        try:
            runtime.prepare(wait=False)
            self.assertTrue(started.wait(5), "the download never started")
            status = runtime.cancel()
        finally:
            runtime_module.download = original
            if runtime._prepare_thread is not None:
                runtime._prepare_thread.join(20)
        self.assertEqual(status["state"], "absent")
        self.assertEqual(status["progress"], {"received": 0, "total": 0})
        self.assertIn("اتلغى", status["note"])
        self.assertFalse(runtime.weights_path.exists())
        self.assertFalse(runtime.weights_path.with_suffix(".gguf.part").exists())

    def test_cancelling_when_nothing_is_downloading_is_a_no_op_not_an_error(self):
        runtime = LocalRuntime(models_dir=self.root / "models", llama_dir=self.root / "llama",
                               allow_download=False)
        status = runtime.cancel()
        self.assertEqual(status["state"], "absent")
        self.assertEqual(status["error"], "")


class DeleteTests(unittest.TestCase):
    """Removing the local engine: narrow, measured, and safe to press twice.

    The number the screen prints is the number this answers with, so the answer has to be
    what came off the disk and not what the manifest advertises. And the method may only
    unlink inside the folders it owns, because a delete that follows a path out of its own
    store is a delete of somebody else's file.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _runtime(self):
        return LocalRuntime(models_dir=self.root / "models", llama_dir=self.root / "llama",
                            allow_download=False)

    def _downloaded(self, runtime, weights_bytes=8192):
        runtime.weights_path.parent.mkdir(parents=True, exist_ok=True)
        runtime.weights_path.write_bytes(b"w" * weights_bytes)
        binary = runtime.llama_dir / "build" / "llama-server"
        binary.parent.mkdir(parents=True, exist_ok=True)
        binary.write_bytes(b"b" * 2048)
        runtime.runtime_dir.mkdir(parents=True, exist_ok=True)
        (runtime.runtime_dir / "choice.json").write_text('{"model": "qwen3-0.6b-q4_k_m"}', encoding="utf-8")
        (runtime.runtime_dir / "server.log").write_text("line\n", encoding="utf-8")
        # Measured from the files themselves: a byte count written by hand in a test is a
        # number that goes wrong the moment a fixture string changes by one character.
        return sum(p.stat().st_size for p in (runtime.weights_path, binary,
                                              runtime.runtime_dir / "choice.json",
                                              runtime.runtime_dir / "server.log"))

    def test_deleting_answers_the_bytes_that_left_the_disk_and_leaves_no_files(self):
        runtime = self._runtime()
        expected = self._downloaded(runtime)
        status = runtime.delete()
        self.assertEqual(status["deleted_bytes"], expected)
        self.assertFalse(runtime.weights_path.exists())
        self.assertFalse(runtime.llama_dir.exists())
        self.assertFalse((runtime.runtime_dir / "choice.json").exists())
        self.assertFalse((runtime.runtime_dir / "server.log").exists())
        self.assertEqual(status["state"], "absent")
        self.assertEqual(status["progress"], {"received": 0, "total": 0})
        self.assertIn("اتمسح", status["note"])

    def test_deleting_twice_answers_zero_instead_of_raising(self):
        runtime = self._runtime()
        self._downloaded(runtime)
        runtime.delete()
        again = runtime.delete()
        self.assertEqual(again["deleted_bytes"], 0)
        self.assertEqual(again["state"], "absent")

    def test_a_delete_cannot_reach_outside_the_folders_it_owns(self):
        runtime = self._runtime()
        outside = self.root / "somebody-elses-file"
        outside.write_bytes(b"keep me")
        freed, refused = runtime._sweep(outside, runtime._owned_roots())
        self.assertEqual(freed, 0)
        self.assertEqual(len(refused), 1)
        self.assertTrue(outside.exists())

    def test_a_symlinked_file_counts_as_nothing_and_the_target_survives(self):
        """The number on the screen is the point of the feature, so a link may not report
        its target's size: stat follows the link and unlink removes only the link."""
        runtime = self._runtime()
        runtime.weights_path.parent.mkdir(parents=True, exist_ok=True)
        target = self.root / "outside-the-store.bin"
        target.write_bytes(b"x" * 1000)
        link = runtime.weights_path
        link.symlink_to(target)
        freed, refused = runtime._sweep(link, runtime._owned_roots())
        self.assertEqual(freed, 0)
        self.assertFalse(link.exists() and not link.is_symlink())
        self.assertTrue(target.exists(), "the file the link pointed at was deleted")
        self.assertEqual(target.stat().st_size, 1000)

    def test_a_symlinked_directory_outside_the_roots_is_unlinked_never_walked(self):
        runtime = self._runtime()
        outside_dir = self.root / "somebody-elses-folder"
        outside_dir.mkdir()
        (outside_dir / "their-file").write_bytes(b"keep me too")
        link = runtime.llama_dir
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(outside_dir, target_is_directory=True)
        freed, refused = runtime._sweep(link, runtime._owned_roots())
        self.assertEqual(freed, 0)
        self.assertTrue((outside_dir / "their-file").exists())

    def test_a_directory_link_inside_the_runtime_folder_is_skipped_not_walked(self):
        runtime = self._runtime()
        runtime.runtime_dir.mkdir(parents=True, exist_ok=True)
        outside_dir = self.root / "elsewhere"
        outside_dir.mkdir()
        for i in range(20):
            (outside_dir / f"f{i}").write_bytes(b"y" * 10)
        (runtime.runtime_dir / "junction-like").symlink_to(outside_dir, target_is_directory=True)
        freed, refused = runtime._sweep(runtime.runtime_dir, runtime._owned_roots())
        self.assertTrue(all(str(outside_dir) not in r for r in refused),
                        "the link was walked instead of skipped")
        self.assertEqual(len(list(outside_dir.glob("f*"))), 20)

    def test_a_weights_path_through_a_symlinked_parent_is_judged_where_it_resolves(self):
        """The rule is resolved containment, not the shape of the path that got there.

        A store whose own root is a link resolves into the folder it points at, and that
        folder is then the store: deleting there removes what the store holds, which is the
        file the person asked to delete. What must never happen is a path that resolves
        outside every root, and that is what the other three cases hold.
        """
        runtime = self._runtime()
        real = self.root / "store-elsewhere"
        real.mkdir()
        (real / runtime.weights_path.name).write_bytes(b"z" * 512)
        runtime.models_dir.symlink_to(real, target_is_directory=True)
        freed, refused = runtime._sweep(runtime.weights_path, runtime._owned_roots())
        self.assertEqual(freed, 512)
        self.assertEqual(refused, [])
        self.assertFalse((real / runtime.weights_path.name).exists())

    def test_a_cancel_also_removes_the_llama_archives_own_partial(self):
        runtime = self._runtime()
        runtime.runtime_dir.mkdir(parents=True, exist_ok=True)
        archive_part = runtime.runtime_dir / "llama-b13269-bin-ubuntu-x64.zip.part"
        archive_part.write_bytes(b"p" * 4096)
        weights_part = runtime.weights_path.with_suffix(runtime.weights_path.suffix + ".part")
        weights_part.parent.mkdir(parents=True, exist_ok=True)
        weights_part.write_bytes(b"p" * 1024)
        runtime._drop_partial()
        self.assertFalse(archive_part.exists())
        self.assertFalse(weights_part.exists())


class PersonaTests(unittest.TestCase):
    """The model speaks as part of the application, and greets once.

    Amr asked by voice: every model, local or cloud, must talk as if it lives inside the app
    rather than describing itself as a service. Three things keep that from becoming noise,
    and each is asserted here: the greeting is for the first turn only, it offers only what
    the app really does, and the block stays short.
    """

    def test_the_remote_block_carries_the_persona_and_limits_the_greeting(self):
        from continuum_mcp.instructions import MAX_CHARS, build_instructions

        block = build_instructions(["dwg_inspect", "solid_extrude", "discover"])
        assert "You work inside this application, as part of it" in block
        # The owner's decision of 21 December: the program prints the opening line itself, so
        # the model is told not to greet rather than told to greet on the first turn. This
        # assertion used to hold the opposite rule; the rule changed, so the test does.
        assert "That line is not yours to write" in block
        assert "Never greet, never introduce yourself" in block
        assert "greet the person in one short sentence" not in block
        assert "Never describe yourself as a cloud model, a provider, or an external service" in block
        assert len(block) <= MAX_CHARS, len(block)

    def test_the_local_block_keeps_what_the_persona_line_was_for(self):
        """The persona line's job, not its words.

        The block used to carry four sentences word for word, and this test held those words.
        The block is capped at SYSTEM_BLOCK_MAX_CHARS now and was rewritten to fit: it says the
        application is local and runs on the person's own machine, that it knows its own tabs,
        and that it works through tools. Those are the properties the four sentences were there
        to produce, so they are what is held here.

        Two behaviours left the text on purpose and live outside it: "first message only" is
        where the runtime puts the block, not what the block says, and "not an outside model" is
        now the first clause of the block itself.
        """
        from continuum_mcp.local_runtime.manifest import LOCAL_SYSTEM_PROMPT, SYSTEM_BLOCK_MAX_CHARS

        assert "جهاز الشخص" in LOCAL_SYSTEM_PROMPT          # local, on the person's machine
        assert "النواة (Core)" in LOCAL_SYSTEM_PROMPT        # it knows its own tabs
        assert "بأداة" in LOCAL_SYSTEM_PROMPT                # it works through tools
        assert LOCAL_SYSTEM_PROMPT.rstrip().endswith("أجب بالعربية.")
        assert len(LOCAL_SYSTEM_PROMPT) <= SYSTEM_BLOCK_MAX_CHARS
