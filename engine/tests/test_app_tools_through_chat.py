"""The application's own tools, reached by a model through the real chat route.

The claim these tests make is narrow and the only one worth making: a model - not a script, not
curl - is offered the app's own tools on a chat request, calls one, and what the program found
comes back to it and to the person. The provider here is a local server that answers with what a
provider answers with, so the route, the surface choice, the tool loop and the stream are all the
shipped ones.

Both shapes are covered, because the program decides between them per model: a small model gets
the fixed list and calls a tool by name, and a large model gets two tools and calls the same tool
from inside a program it writes.
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PROVIDER = "groq"


class Provider:
    """A provider-shaped server that answers each request with the next body it was given."""

    def __init__(self, bodies):
        self.bodies = list(bodies)
        self.seen = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                outer.seen.append(json.loads(self.rfile.read(length) or b"{}"))
                body = outer.bodies[min(len(outer.seen), len(outer.bodies)) - 1]
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def tool_call(name, arguments, call_id="call_1"):
    return json.dumps({"choices": [{"message": {"content": None, "tool_calls": [
        {"id": call_id, "type": "function",
         "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)}}]}}],
        "usage": {"total_tokens": 5}}).encode()


def answer(text):
    return json.dumps({"choices": [{"message": {"content": text}}],
                       "usage": {"total_tokens": 4}}).encode()


def events(raw):
    out = []
    for line in raw.splitlines():
        line = line.strip()
        if line.startswith("data: "):
            try:
                out.append(json.loads(line[len("data: "):]))
            except ValueError:
                continue
    return out


def done_text(raw):
    for event in reversed(events(raw)):
        if event.get("event") == "done":
            return event.get("text") or ""
    return ""


class EngineHarness:
    """The fixture half: a real engine on a port, and a provider that answers with what it is told."""

    @pytest.fixture(autouse=True)
    def engine(self, tmp_path, monkeypatch):
        from continuum_mcp.config import settings
        data = tmp_path / "data"
        for name in ("data_dir", "key_store_dir", "run_log_dir", "runs_dir"):
            monkeypatch.setattr(settings, name, data / name)
            Path(getattr(settings, name)).mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(settings, "grants_path", data / "grants.json")
        monkeypatch.setattr(settings, "api_session_path", data / "session.json")
        monkeypatch.setattr(settings, "providers_path", data / "providers.json")
        monkeypatch.setattr(settings, "allow_plaintext_keys", True)
        monkeypatch.setattr(settings, "local_models_dir", data / "models")
        monkeypatch.setenv("CONTINUUM_SETTINGS_FILE", str(data / "settings.json"))
        self.data = data

        from continuum_mcp.server import build_api_server
        self.server = build_api_server()
        info = self.server.start()
        self.base, self.token = info["endpoint"], info["token"]
        self.call("POST", f"/v1/providers/{PROVIDER}/key", {"key": "fixture_key_not_issued"})
        yield
        try:
            self.server.stop()
        except Exception:
            pass

    def call(self, method, path, body=None):
        import urllib.error
        import urllib.request
        headers = {"Authorization": "Bearer " + self.token}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode()

    def chat(self, provider, model, message="ليه مفيش حاجة شغالة؟", ticket=""):
        body = {"model": {"provider": PROVIDER, "base_url": provider.base_url, "model": model},
                "message": message}
        if ticket:
            body["ticket"] = ticket
        return self.call("POST", "/v1/chat", body)

    def seed_a_report(self):
        folder = self.data / "reports"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "turn-1.json").write_text(json.dumps({
            "title": "تقرير الساحة", "ts": "2026-12-20T10:00:00", "question": "أي موديل أحسن",
            "answer": "الموديل الأول"}, ensure_ascii=False), encoding="utf-8")


class TestFixedSurface(EngineHarness):
    """A small model: the fixed list, a tool called by name."""

    def test_the_model_is_offered_the_apps_own_diagnosis_and_its_answer_reaches_the_person(self):
        provider = Provider([
            tool_call("diag.selfcheck", {}),
            answer("المحرّك شغّال، بس مفيش موديل جاهز."),
        ])
        try:
            status, raw = self.chat(provider, "qwen3-0.6b")
        finally:
            provider.close()
        assert status == 200, raw

        offered = [spec["function"]["name"] for spec in provider.seen[0]["tools"]]
        assert "diag.selfcheck" in offered, f"the model was offered {offered}"

        # A tool call is announced as it happens: the stream event carries the tool's own name.
        tool_events = [event for event in events(raw) if event.get("event") == "tool_call"
                       and event.get("tool") == "diag.selfcheck"]
        assert tool_events, "the tool ran but nothing in the stream said so"
        assert tool_events[0]["ok"] is True

        # The result went back to the model as a tool message, which is what makes this a model
        # calling a tool rather than a script calling one.
        follow_up = provider.seen[1]["messages"]
        carried = [message for message in follow_up if message.get("role") == "tool"]
        assert carried and "checks" in carried[-1]["content"]
        assert done_text(raw).startswith("المحرّك شغّال")

    def test_a_model_that_says_nothing_after_a_tool_leaves_the_tools_own_sentence(self):
        """The person gets one plain Arabic sentence, not an empty bubble and not JSON."""
        provider = Provider([tool_call("diag.selfcheck", {}), answer("")])
        try:
            _status, raw = self.chat(provider, "qwen3-0.6b")
        finally:
            provider.close()
        text = done_text(raw)
        assert text.strip(), "the turn ended with an empty answer"
        assert not text.strip().startswith("{"), "the person was shown raw JSON"
        assert any("ا" <= character <= "ي" for character in text), text
        # And the transcript says where the sentence came from: a tool turn that answered by
        # itself is a fact the log carries, not something a reader has to infer from the text.
        assert any(event.get("event") == "answer_from_tool"
                   and event.get("tool") == "diag.selfcheck" for event in events(raw))

class TestCodeMode(EngineHarness):
    """A large model: two tools, and the same surface reached from inside a program."""

    def test_the_model_reaches_the_apps_own_diagnosis_from_a_program_it_writes(self):
        program = "found = search('diagnosis of the app')\nresult = call('diag.selfcheck')"
        provider = Provider([
            tool_call("tools.run", {"code": program}),
            answer("كل حاجة تمام."),
        ])
        try:
            _status, raw = self.chat(provider, "some-large-model")
        finally:
            provider.close()

        offered = [spec["function"]["name"] for spec in provider.seen[0]["tools"]]
        assert sorted(offered) == ["tools.run", "tools.search"], f"offered {offered}"

        carried = [message for message in provider.seen[1]["messages"] if message.get("role") == "tool"]
        assert carried, "the program's result never went back to the model"
        payload = json.loads(carried[-1]["content"])
        assert payload.get("ok") is True, payload
        assert "checks" in json.dumps(payload, ensure_ascii=False)

    def test_a_settings_write_without_the_persons_automation_changes_nothing(self):
        """The gate, on the path a large model actually uses: a program it wrote."""
        target = self.data / "settings.json"
        program = "result = call('settings.set', key='code_mode_memory_mb', value=512)"
        provider = Provider([tool_call("tools.run", {"code": program}),
                             answer("محتاج إذن التشغيل الآلي قبل ما أغيّر الإعداد.")])
        try:
            _status, _raw = self.chat(provider, "some-large-model", message="خلّي الذاكرة 512")
        finally:
            provider.close()
        carried = [message for message in provider.seen[1]["messages"] if message.get("role") == "tool"]
        payload = json.loads(carried[-1]["content"])
        assert payload.get("ok") is False, payload
        # The program's own error, in Arabic, asking for the person's approval for this call and
        # carrying the ticket it would take.
        refused = json.dumps(payload, ensure_ascii=False)
        assert "موافقتك" in refused and "tk-" in refused, payload
        assert not target.exists(), "a setting was written with no approval anywhere"

    def test_the_same_write_lands_once_the_person_approves_that_call(self):
        """The positive control: the gate is a gate, not a wall.

        Two approvals, and both are the product's own rules: the standing automation grant (what
        every changing tool on this path needs) and a ticket for this exact call (what a setting
        change needs on top, because it outlives the process). The second request carries the
        ticket the first one asked for, exactly as a person's approval would.
        """
        import re

        from continuum_mcp.security.permission import PermissionGate
        from continuum_mcp.config import settings
        from continuum_mcp.agent import tickets
        PermissionGate(Path(settings.grants_path)).set_automation(automatic=True, surface="settings")
        program = "result = call('settings.set', key='code_mode_memory_mb', value=512)"
        provider = Provider([tool_call("tools.run", {"code": program}), answer("محتاج موافقتك.")])
        try:
            _status, _raw = self.chat(provider, "some-large-model", message="خلّي الذاكرة 512")
        finally:
            provider.close()
        asked = json.loads([message for message in provider.seen[1]["messages"]
                            if message.get("role") == "tool"][-1]["content"])
        found = re.search(r"tk-[0-9a-f]+", json.dumps(asked, ensure_ascii=False))
        assert found, f"no ticket was asked for: {asked}"
        assert not (self.data / "settings.json").exists(), "it ran before the person approved"

        issued = tickets.issue(found.group(0), by="card")
        assert issued["ok"] is True, issued

        provider = Provider([tool_call("tools.run", {"code": program}), answer("اتغيّر.")])
        try:
            self.chat(provider, "some-large-model", message="خلّي الذاكرة 512",
                      ticket=found.group(0))
        finally:
            provider.close()
        target = self.data / "settings.json"
        assert target.is_file(), "the approved write did not land"
        assert json.loads(target.read_text(encoding="utf-8"))["code_mode_memory_mb"] == 512

    def test_the_fixed_surface_does_not_offer_a_settings_write_at_all(self):
        """A 0.6B does not change a machine's configuration; it is offered the reads only."""
        provider = Provider([answer("تمام.")])
        try:
            self.chat(provider, "qwen3-0.6b")
        finally:
            provider.close()
        offered = [spec["function"]["name"] for spec in provider.seen[0]["tools"]]
        for name in ("settings.set", "settings.get", "reports.list", "reports.read", "log.search"):
            assert name not in offered, f"a 0.6B was offered {name}"
        assert "diag.selfcheck" in offered

    def test_the_program_reads_the_reports_the_app_wrote(self):
        self.seed_a_report()
        program = "result = call('reports.list', limit=5)"
        provider = Provider([tool_call("tools.run", {"code": program}),
                             answer("فيه تقرير واحد اسمه تقرير الساحة.")])
        try:
            _status, raw = self.chat(provider, "some-large-model", message="إيه آخر تقرير؟")
        finally:
            provider.close()
        carried = [message for message in provider.seen[1]["messages"] if message.get("role") == "tool"]
        assert carried and "تقرير الساحة" in carried[-1]["content"]
        assert "تقرير الساحة" in done_text(raw)
        assert any(event.get("event") == "tool_call" and event.get("tool") == "tools.run"
                   for event in events(raw))

    def test_the_program_can_read_the_settings_without_seeing_a_secret(self, monkeypatch):
        from pydantic import SecretStr
        from continuum_mcp.config import settings
        monkeypatch.setattr(settings, "aps_client_secret", SecretStr("super-secret-value"))
        program = "result = call('settings.get')"
        provider = Provider([tool_call("tools.run", {"code": program}), answer("تمام.")])
        try:
            _status, _raw = self.chat(provider, "some-large-model")
        finally:
            provider.close()
        carried = [message for message in provider.seen[1]["messages"] if message.get("role") == "tool"]
        payload = json.loads(carried[-1]["content"])
        text = json.dumps(payload, ensure_ascii=False)
        assert payload.get("ok") is True
        assert "protected" in text and "editable" in text
        assert "super-secret-value" not in text, "a secret value travelled to the model"
